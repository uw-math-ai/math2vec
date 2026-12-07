#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Multi-source Cached MNRL fine-tuning.

Same base recipe as train_qwen_mnrl_v2.py (FrenzyMath mathlib_informal pairs,
CachedMultipleNegativesRankingLoss, module-grouped dev split, the same dev eval),
plus any number of extra training-only sources in the repo's different formats.

Batching
--------
Each source becomes its own dataset. Every batch (default 16) is drawn from ONE
source, and the order of batches interleaves sources (proportional to size by
default, or round-robin). Reasons:
  * in-batch negatives stay meaningful: an NL query never gets "negatives" that are
    trivially different formal<->formal pairs from another source;
  * sources with a hard negative column (triplets) can coexist with pair sources;
  * NO_DUPLICATES batching drops repeated texts within a batch, which matters for
    iff data where the same side appears in many pairs (false negatives otherwise).

Note: the legacy model.fit() used by the other scripts converts loaders into
datasets, ignores custom batch samplers and uses ROUND_ROBIN across objectives
(which stops at the smallest source), so this script drives
SentenceTransformerTrainer directly.

Sources
-------
  --source NAME=PATH[@CAP]             local .jsonl / .json file
  --source NAME=hf:REPO[:CONFIG][@CAP]  Hugging Face dataset (CONFIG containing a '.' is
                                        taken as a data file, e.g. hf:m-a-p/FineLeanCorpus:FineLeanCorpus_v2.jsonl)
Format is auto-detected from the first row. For HF sources with a cap, 2*CAP rows are
sampled before conversion so the big corpora never sit fully in memory.

Detected formats:
  views      concept_id / views{nl_informal, lean_signature, lean_type} / hard_negatives
             (megen/formal_nobinders_train.jsonl, MathLibDocstrings_v4.19.0.jsonl)
  iff        formal{binders, side_a, side_b}, label (equivalent|implies)
             (merelypoolscrape/*.jsonl, megen/implies_pairs.jsonl)
  iff_flat   sideA / sideB / verified          (iff_scrape/verified_pairs.jsonl)
  iff_ab     A_text / B_text / binders          (iff_scrape/{direct,chained}_iffs.jsonl)
  docstring  docstring / statement_text         (formal_informal_pairs/iff_docstrings.jsonl)
  hardneg    JSON list of statement / lean_code / hard_negative{nl, lean}
             (medium_hard_negatives*.json, "11-20 training run.json") -> triplets
  herald     informal_statement / formal_statement        (hf:FrenzyMath/Herald_statements)
  flc        statement / lean_code / compile_result       (hf:m-a-p/FineLeanCorpus; defaults to
             the v1 parquet; rows with compile errors are dropped)
  slogan     slogan -> theorem body, built by joining the theorem_slogan and theorem configs
             (hf:uw-math-ai/theorem-search-dataset; the `paper` config holds no theorem text).
             Theorems from papers in its theorem-test benchmark are excluded.

Leakage guards against the FrenzyMath dev split: extra rows whose module is a dev module
are dropped; Herald (no module field) is matched on theorem name instead, i.e. a row is
dropped when its `<name>_extracted` equals the last name component of any dev theorem.

Run from finetune/ (imports helpers from train_qwen_mnrl_v2.py).
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

import torch

# The cuDNN SDPA backend fails on the cluster ("No valid execution plans built");
# fall back to the flash / memory-efficient kernels (as train_qwen_mnrl_mix_extra.py).
if torch.cuda.is_available():
    torch.backends.cuda.enable_cudnn_sdp(False)

from datasets import Dataset, DatasetDict, concatenate_datasets, load_dataset
from sentence_transformers import (
    SentenceTransformer,
    SentenceTransformerTrainer,
    SentenceTransformerTrainingArguments,
    losses,
)

try:  # sentence-transformers 3.x - 5.x
    from sentence_transformers.training_args import BatchSamplers, MultiDatasetBatchSamplers
except ImportError:  # 6.x
    from sentence_transformers.base.sampler import BatchSamplers, MultiDatasetBatchSamplers

from train_qwen_mnrl_v2 import (
    _HAVE_FAISS,
    build_pairs_from_hf_dataset,
    dedup_exact_pairs,
    eval_retrieval_full_corpus,
    group_split,
    set_seed,
    wrap_doc,
    wrap_query,
)

INSTR_EQUIV = "Retrieve a Lean statement that is logically equivalent to the given Lean statement."
INSTR_IMPLIES = "Retrieve a Lean statement that is implied by the given Lean statement."
INSTR_SLOGAN = "Retrieve the mathematical theorem described by the given summary."

THEOREM_SEARCH = "uw-math-ai/theorem-search-dataset"
# Repos whose default config mixes incompatible files: pin one.
HF_DEFAULT_FILES = {"m-a-p/FineLeanCorpus": "FineleanCorpus_v1.parquet"}
# Large columns never used here.
HF_DROP_COLUMNS = {"eval_reasons", "difficulty_rationale", "domain_summary",
                   "formal_proof", "formal_ground_truth", "rl_data"}

# Eval holdout (holdout.py), set in main() from --holdout. Matching rows are dropped from
# every training source, base included; a sample of hits is written for auditing.
HOLDOUT = None
HOLDOUT_HITS: List[dict] = []
# --cross_source_dedup: hashes of normalised queries already kept by an earlier source.
SEEN_QUERIES: Optional[Set[int]] = None
_HIT_COUNT: Counter = Counter()


def load_model(name_or_path: str, device: Optional[str], max_seq_len: int) -> SentenceTransformer:
    """Load exactly as train_qwen_mnrl_multiview_v3_tg.load_st_model does: the checkpoint's own
    dtype (bf16 for Qwen3-Embedding) and the fix_mistral_regex tokenizer flag. A plain
    SentenceTransformer(name) loads fp32, and full fine-tuning of the 8B model in fp32
    (weights + grads + AdamW ~128 GB) runs out of memory on a 140 GB H200 at step 2."""
    try:
        m = SentenceTransformer(name_or_path, device=device,
                                model_kwargs={"torch_dtype": "auto"},
                                tokenizer_kwargs={"fix_mistral_regex": True})
    except (TypeError, ValueError) as e:
        print(f"[load] fix_mistral_regex not applied ({type(e).__name__}: {e})")
        m = SentenceTransformer(name_or_path, device=device, model_kwargs={"torch_dtype": "auto"})
    m.max_seq_length = max_seq_len
    print(f"[load] {name_or_path}: dtype={next(m.parameters()).dtype}")
    return m


def _norm_query(text: str) -> str:
    from holdout import norm_text
    return norm_text(text)


def log_holdout_hit(source: str, hit: Tuple[str, str, str], anchor: str, positive: str, keep: int = 25) -> None:
    key = (source, hit[0], hit[2])
    _HIT_COUNT[key] += 1
    if _HIT_COUNT[key] <= keep:
        HOLDOUT_HITS.append({"source": source, "eval": hit[0], "eval_id": hit[1], "how": hit[2],
                             "anchor": anchor[:300], "positive": positive[:300]})


# --------------------------------------------------------------------------- rows

@dataclass
class Row:
    anchor: str
    positive: str
    kind: str                      # "forward" (NL->Lean) | "equiv" | "implies" | "slogan"
    module: Optional[str] = None
    negative: Optional[str] = None
    name: Optional[str] = None     # short theorem name, for sources without a module
    decl: Optional[str] = None     # full declaration name, for the eval holdout
    views: Optional[List[Tuple[str, str, str]]] = None  # (text, "nl"|"lean", field), --views_multiview


@dataclass
class SourceStats:
    read: int = 0
    kept: int = 0
    dropped: Counter = field(default_factory=Counter)


def _s(x) -> str:
    return x.strip() if isinstance(x, str) else ""


def clean_lean(code: str) -> str:
    """Drop comments, `import` / `open` / `set_option` header lines and a trailing `:= (by) sorry`."""
    code = re.sub(r"/-.*?-/", "", code, flags=re.S)  # doc / block comments (may restate the NL)
    lines = [l for l in code.splitlines()
             if not l.strip().startswith(("import ", "open ", "set_option "))]
    return re.sub(r"\s*:=\s*(?:by)?\s*(?:sorry)?\s*$", "", "\n".join(lines).strip()).strip()


def compiled_ok(cr) -> bool:
    """No severity=='error' message in a FineLeanCorpus compile_result."""
    if isinstance(cr, str):
        try:
            cr = json.loads(cr)
        except Exception:
            return False
    if not isinstance(cr, dict):
        return False
    return not any((m or {}).get("severity") == "error" for m in cr.get("messages") or [])


def herald_name(formal: str) -> Optional[str]:
    m = re.search(r"\b(?:theorem|lemma|def|abbrev|instance|structure|class)\s+([^\s:({\[]+)", formal)
    if not m:
        return None
    return re.sub(r"_extracted$", "", m.group(1)).split(".")[-1]


def norm_module(m) -> str:
    """FrenzyMath groups are joined with '/' (['Mathlib','Algebra',...]); extras use dots."""
    if isinstance(m, list):
        m = ".".join(str(x) for x in m)
    return m.replace("/", ".").strip() if isinstance(m, str) else ""


def with_binders(binders: str, side: str, use: bool) -> str:
    return f"{binders} : {side}" if use and binders else side


def read_records(path: str) -> List[dict]:
    with open(path, encoding="utf-8") as f:
        head = f.read(1)
        while head and head.isspace():
            head = f.read(1)
        f.seek(0)
        if head == "[":
            return json.load(f)
        return [json.loads(l) for l in f if l.strip()]


def detect_format(r: dict) -> str:
    if "views" in r:
        return "views"
    if isinstance(r.get("formal"), dict) and "side_a" in r["formal"]:
        return "iff"
    if "sideA" in r and "sideB" in r:
        return "iff_flat"
    if "A_text" in r and "B_text" in r:
        return "iff_ab"
    if "docstring" in r and "statement_text" in r:
        return "docstring"
    if "lean_code" in r and "hard_negative" in r:
        return "hardneg"
    if "informal_statement" in r and "formal_statement" in r:
        return "herald"
    if "statement" in r and "lean_code" in r and ("compile_ok" in r or "compile_result" in r):
        return "flc"
    if "slogan" in r and "body" in r:
        return "slogan"
    if "problem" in r and "formal_statement" in r:
        return "numina"
    raise ValueError(f"Unrecognised record format, keys={sorted(r)}")


def convert(r: dict, fmt: str, binders: bool, st: SourceStats) -> Optional[Row]:
    if fmt == "views":
        v = r.get("views", {})
        nl, sig, typ = _s(v.get("nl_informal")), _s(v.get("lean_signature")), _s(v.get("lean_type"))
        mod = (r.get("metadata") or {}).get("module_name")
        if (r.get("metadata") or {}).get("filter_label", "KEEP") != "KEEP":
            st.dropped["filter_label"] += 1
            return None
        hn = [_s(x) for x in (r.get("hard_negatives") or {}).get("lean", []) if _s(x)]
        cid = _s(r.get("concept_id"))
        decl = _s((r.get("metadata") or {}).get("mathlib_theorem")) or (cid if ":" not in cid else None)
        vl, seen_v = [], set()
        for t, mdl, f in ((nl, "nl", "nl_informal"), (_s(v.get("nl_informal_2")), "nl", "nl_informal_2"),
                          (sig, "lean", "lean_signature"), (typ, "lean", "lean_type")):
            if t and t not in seen_v:
                seen_v.add(t)
                vl.append((t, mdl, f))
        if nl and sig:
            return Row(nl, sig, "forward", mod, hn[0] if hn else None, decl=decl, views=vl)
        if sig and typ:
            return Row(sig, typ, "equiv", mod, decl=decl)
        st.dropped["no_usable_views"] += 1
        return None

    if fmt == "iff":
        fm = r.get("formal") or {}
        if fm.get("kernel_verified") is False:
            st.dropped["not_verified"] += 1
            return None
        a, b = _s(fm.get("side_a")), _s(fm.get("side_b"))
        if not a or not b:
            st.dropped["empty"] += 1
            return None
        kind = "implies" if r.get("label") == "implies" else "equiv"
        bd = _s(fm.get("binders"))
        return Row(with_binders(bd, a, binders), with_binders(bd, b, binders), kind,
                   (r.get("provenance") or {}).get("module"))

    if fmt == "iff_flat":
        if r.get("verified") is False or _s(r.get("error")):
            st.dropped["not_verified"] += 1
            return None
        a, b, bd = _s(r.get("sideA")), _s(r.get("sideB")), _s(r.get("binders"))
        if not a or not b:
            st.dropped["empty"] += 1
            return None
        return Row(with_binders(bd, a, binders), with_binders(bd, b, binders), "equiv")

    if fmt == "iff_ab":
        a, b, bd = _s(r.get("A_text")), _s(r.get("B_text")), _s(r.get("binders"))
        if not a or not b:
            st.dropped["empty"] += 1
            return None
        return Row(with_binders(bd, a, binders), with_binders(bd, b, binders), "equiv")

    if fmt == "docstring":
        doc, stmt = _s(r.get("docstring")), _s(r.get("statement_text"))
        if not doc or not stmt:
            st.dropped["empty"] += 1
            return None
        return Row(doc, stmt, "forward", r.get("module"))

    if fmt == "hardneg":
        hn = r.get("hard_negative") or {}
        nl, pos, neg = _s(r.get("statement")), clean_lean(_s(r.get("lean_code"))), clean_lean(_s(hn.get("lean")))
        if not nl or not pos or not neg or pos == neg:
            st.dropped["empty_or_identical"] += 1
            return None
        return Row(nl, pos, "forward", None, neg)

    if fmt == "herald":
        nl, raw = _s(r.get("informal_statement")), _s(r.get("formal_statement"))
        lean = clean_lean(raw)
        if not nl or not lean:
            st.dropped["empty"] += 1
            return None
        m = re.search(r"\b(?:theorem|lemma|def|abbrev|instance|structure|class)\s+([^\s:({\[]+)", raw)
        return Row(nl, lean, "forward", name=herald_name(raw),
                   decl=re.sub(r"_extracted$", "", m.group(1)) if m else None)

    if fmt == "flc":
        ok = r["compile_ok"] if "compile_ok" in r else compiled_ok(r.get("compile_result"))
        if not ok:
            st.dropped["compile_error"] += 1
            return None
        nl, lean = _s(r.get("statement")), clean_lean(_s(r.get("lean_code")))
        if not nl or not lean:
            st.dropped["empty"] += 1
            return None
        return Row(nl, lean, "forward")

    if fmt == "numina":
        nl, lean = _s(r.get("problem")), clean_lean(_s(r.get("formal_statement")))
        if not nl or not lean:
            st.dropped["empty"] += 1
            return None
        m = re.search(r"\b(?:theorem|lemma)\s+([^\s:({\[]+)", lean)
        return Row(nl, lean, "forward", decl=m.group(1) if m else None)

    if fmt == "slogan":
        if r.get("excluded"):
            st.dropped["test_paper"] += 1
            return None
        sl, body = _s(r.get("slogan")), _s(r.get("body"))
        if not sl or not body:
            st.dropped["empty"] += 1
            return None
        return Row(sl, body, "slogan")

    raise ValueError(fmt)


# --------------------------------------------------------------- HF source loading

def _strip_version(arxiv_id: str) -> str:
    return re.sub(r"v\d+$", "", arxiv_id.rstrip("/").split("/")[-1])


def load_theorem_search(limit: Optional[int], seed: int) -> Tuple[List[dict], int]:
    """slogan -> body pairs; theorems from the theorem-test papers are marked excluded."""
    sl = load_dataset(THEOREM_SEARCH, "theorem_slogan", split="train").select_columns(["theorem_id", "slogan"])
    total = len(sl)
    if limit and len(sl) > limit:
        sl = sl.shuffle(seed=seed).select(range(limit))
    th = load_dataset(THEOREM_SEARCH, "theorem", split="train").select_columns(["theorem_id", "paper_id", "body"])
    if limit:
        want = set(sl["theorem_id"])
        th = th.filter(lambda b: [t in want for t in b["theorem_id"]], batched=True, batch_size=20000)
    body = dict(zip(th["theorem_id"], th["body"]))
    paper = dict(zip(th["theorem_id"], th["paper_id"]))
    test = load_dataset(THEOREM_SEARCH, "theorem-test", split="train")
    test_papers = {_strip_version(l) for l in test["link to paper on arxiv"] if l}
    return [{"slogan": s, "body": body.get(t),
             "excluded": _strip_version(str(paper.get(t, ""))) in test_papers}
            for t, s in zip(sl["theorem_id"], sl["slogan"])], total


def load_hf_records(path: str, limit: Optional[int], seed: int) -> Tuple[List[dict], int]:
    """Returns (records, total rows in the source before sampling)."""
    repo, _, cfg = path[len("hf:"):].partition(":")
    if repo == THEOREM_SEARCH:
        return load_theorem_search(limit, seed)
    kw = {}
    if cfg and "." in cfg:
        kw["data_files"], cfg = cfg, ""
    elif not cfg and repo in HF_DEFAULT_FILES:
        kw["data_files"] = HF_DEFAULT_FILES[repo]
    if "data_files" in kw:
        # A single pinned file: fetch it through the Hub cache and read it directly.
        # load_dataset(data_files=...) fingerprints the config differently online and
        # offline, so a job running with HF_HUB_OFFLINE=1 could not find what the login
        # node had cached ("Couldn't find cache for ... config 'default-<hash>'").
        from huggingface_hub import hf_hub_download
        local = hf_hub_download(repo, kw["data_files"], repo_type="dataset")
        ds = Dataset.from_parquet(local) if local.endswith(".parquet") else Dataset.from_json(local)
    else:
        ds = load_dataset(repo, cfg or None, split="train", **kw)
    total = len(ds)
    drop = [c for c in ds.column_names if c in HF_DROP_COLUMNS]
    if drop:
        ds = ds.remove_columns(drop)
    if limit and len(ds) > limit:
        ds = ds.shuffle(seed=seed).select(range(limit))
    if "compile_result" in ds.column_names:
        # The nested compile_result (messages, tactic traces) is large; keep only pass/fail.
        ds = ds.map(lambda b: {"compile_ok": [compiled_ok(c) for c in b["compile_result"]]},
                    batched=True, remove_columns=["compile_result"])
    return ds.to_list(), total


# ------------------------------------------------------------------- source build

def parse_source(spec: str) -> Tuple[str, str, Optional[int]]:
    if "=" not in spec:
        raise ValueError(f"--source must look like NAME=PATH[@CAP], got {spec!r}")
    name, rest = spec.split("=", 1)
    cap = None
    m = re.match(r"^(.*)@(\d+)$", rest)
    if m:
        rest, cap = m.group(1), int(m.group(2))
    return name.strip(), rest.strip(), cap


def build_source(
    name: str, path: str, cap: Optional[int], args, dev_modules: Set[str], dev_docs: Set[str],
    dev_names: Set[str], rng: random.Random,
) -> Tuple[Optional[Dataset], dict]:
    cap = cap if cap is not None else args.max_per_source
    if path.startswith("hf:"):
        recs, total = load_hf_records(path, 2 * cap if cap else None, args.seed)
    else:
        recs = read_records(path)
        total = len(recs)
    if not recs:
        raise ValueError(f"{name}: {path} is empty")
    fmt = detect_format(recs[0])
    st = SourceStats(read=len(recs))
    kinds = Counter()
    seen: Set[Tuple[str, str]] = set()
    new_queries: Set[int] = set()   # added to SEEN_QUERIES only after the whole source is read
    rows: List[Row] = []

    for r in recs:
        row = convert(r, fmt, args.iff_binders, st)
        if row is None:
            continue
        if row.kind == "implies" and not args.allow_implies:
            st.dropped["implies_excluded"] += 1
            continue
        if row.module and norm_module(row.module) in dev_modules:
            st.dropped["dev_module"] += 1
            continue
        if row.name and row.name in dev_names:
            st.dropped["dev_name"] += 1
            continue
        if row.positive in dev_docs or row.anchor in dev_docs:
            st.dropped["dev_text"] += 1
            continue
        if HOLDOUT is not None:
            hit = HOLDOUT.match([row.anchor, row.positive, row.negative or ""] + [t for t, _, _ in (row.views or [])],
                                [row.decl] if row.decl else [])
            if hit:
                st.dropped[f"holdout:{hit[0]}"] += 1
                log_holdout_hit(name, hit, row.anchor, row.positive)
                continue
        # Equivalences are symmetric: randomise direction so neither side is always the query.
        if row.kind == "equiv" and rng.random() < 0.5:
            row.anchor, row.positive = row.positive, row.anchor
        sig = (row.anchor, row.positive)
        if sig in seen:
            st.dropped["duplicate"] += 1
            continue
        seen.add(sig)
        if SEEN_QUERIES is not None and row.kind == "forward":
            hq = hash(_norm_query(row.anchor))
            if hq in SEEN_QUERIES:
                st.dropped["cross_source_duplicate"] += 1
                continue
            new_queries.add(hq)
        rows.append(row)

    if SEEN_QUERIES is not None:
        SEEN_QUERIES.update(new_queries)
    rng.shuffle(rows)
    if cap is not None and len(rows) > cap:
        st.dropped["cap"] += len(rows) - cap
        rows = rows[:cap]
    st.kept = len(rows)

    # A dataset must have one column layout: keep triplets only if every row has a negative.
    use_neg = bool(rows) and all(r.negative for r in rows) and not args.no_hard_negatives
    cols: Dict[str, List[str]] = {"anchor": [], "positive": []}
    if use_neg:
        cols["negative"] = []
    instr = {"forward": args.instruction, "equiv": INSTR_EQUIV, "implies": INSTR_IMPLIES,
             "slogan": INSTR_SLOGAN}
    # --views_multiview: a views-format source is treated like the multiview base (v3's
    # MultiViewDataset): every epoch each concept gives one pair of two distinct views drawn at
    # random, instruction chosen by the anchor's modality. Epochs are materialised here.
    multiview = bool(args.views_multiview and fmt == "views" and rows and all(r.views for r in rows))
    dirs = Counter()
    if multiview:
        use_neg = False
        cols.pop("negative", None)
        for e in range(args.epochs):
            vr = random.Random(args.seed + 2000 + e)
            for r in rows:
                if len(r.views) < 2:
                    continue
                (a, am, af), (b, bm, bf) = vr.sample(r.views, 2)
                ins = args.instruction if am == "nl" else args.reverse_instruction
                kinds[f"{af}->{bf}"] += 1
                dirs[f"{am}->{bm}"] += 1
                cols["anchor"].append(wrap_query(a, ins) if args.wrap_query else a)
                cols["positive"].append(wrap_doc(b, args.doc_prefix) if args.wrap_doc else b)
    else:
        for r in rows:
            kinds[r.kind] += 1
            cols["anchor"].append(wrap_query(r.anchor, instr[r.kind]) if args.wrap_query else r.anchor)
            pos = wrap_doc(r.positive, args.doc_prefix) if args.wrap_doc else r.positive
            cols["positive"].append(pos)
            if use_neg:
                cols["negative"].append(wrap_doc(r.negative, args.doc_prefix) if args.wrap_doc else r.negative)

    info = {
        "path": path, "format": fmt, "source_rows": total, "read": st.read, "kept": st.kept,
        "dropped": dict(st.dropped), "kinds": dict(kinds),
        "columns": list(cols), "batches_per_epoch": len(cols["anchor"]) // args.batch_size,
        "module_known": sum(1 for r in rows if r.module),
    }
    if multiview:
        info.update(format="views-mv", epochs_materialised=args.epochs, concepts=st.kept,
                    directions=dict(dirs))
    if st.kept < args.batch_size:
        print(f"[warn] {name}: only {st.kept} rows (< batch size); skipping")
        return None, info
    return Dataset.from_dict(cols), info


# --------------------------------------------------------------------------- main

def main() -> None:
    ap = argparse.ArgumentParser()
    # Base dataset (also defines the dev set), same defaults as train_qwen_mnrl_v2.py
    ap.add_argument("--dataset_name", default="FrenzyMath/mathlib_informal_v4.19.0")
    ap.add_argument("--subset", default="default")
    ap.add_argument("--split", default="train")
    ap.add_argument("--max_rows", type=int, default=10000)
    ap.add_argument("--query_field", default="informal_description")
    ap.add_argument("--doc_field", default="signature")
    ap.add_argument("--key_field", default="index")
    ap.add_argument("--group_field", default="module_name")
    ap.add_argument("--no_base_train", action="store_true",
                    help="Use the base dataset only for dev eval, not training.")
    ap.add_argument("--multiview", action="store_true",
                    help="v3-style base training: each base concept has NL views (--nl_view_fields) and "
                         "Lean views (--lean_view_fields); every epoch, each concept gives ONE pair of two "
                         "distinct views drawn uniformly at random (NL->Lean, Lean->NL, NL<->NL, "
                         "Lean<->Lean). The query instruction follows the anchor's modality, as in v3.")
    ap.add_argument("--nl_view_fields", default="informal_description,informal_name")
    ap.add_argument("--lean_view_fields", default="signature,type")

    # Extra sources
    ap.add_argument("--source", action="append", default=[], metavar="NAME=PATH[@CAP]")
    ap.add_argument("--max_per_source", type=int, default=None)
    ap.add_argument("--iff_binders", action="store_true",
                    help="Prefix iff sides with their binders (default: sides only, as formal_nobinders).")
    ap.add_argument("--allow_implies", action="store_true",
                    help="Train on one-way implications as positives (off by default).")
    ap.add_argument("--no_hard_negatives", action="store_true")
    ap.add_argument("--views_multiview", action="store_true",
                    help="Views-format sources (e.g. MathLibDocstrings) sample a random pair of their views "
                         "per epoch, like the multiview base, instead of always NL->signature.")
    ap.add_argument("--mixing", choices=["proportional", "round_robin"], default="proportional",
                    help="How batches are interleaved across sources. round_robin stops at the smallest source.")

    # Model
    ap.add_argument("--model_name", default="Qwen/Qwen3-Embedding-8B")
    ap.add_argument("--output_dir", default="checkpoints/multisource")
    ap.add_argument("--checkpoint_dir", default="checkpoints/ckpt_multisource")
    ap.add_argument("--device", default=None)
    ap.add_argument("--instruction",
                    default="Retrieve the corresponding Lean theorem statement for the given informal math description.")
    ap.add_argument("--reverse_instruction",
                    default="Retrieve the informal math description for the given Lean theorem statement.")
    ap.add_argument("--wrap_query", action="store_true")
    ap.add_argument("--wrap_doc", action="store_true")
    ap.add_argument("--doc_prefix", default="Document")

    # Training (defaults mirror legacy model.fit used by v2)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--dev_frac", type=float, default=0.1)
    ap.add_argument("--epochs", type=int, default=1)
    ap.add_argument("--batch_size", type=int, default=16)
    ap.add_argument("--mini_batch_size", type=int, default=16,
                    help="CachedMNRL forward/backward chunk size (memory knob only).")
    ap.add_argument("--max_seq_len", type=int, default=128)
    ap.add_argument("--warmup_steps", type=int, default=200)
    ap.add_argument("--lr", type=float, default=2e-5)
    ap.add_argument("--lr_scheduler", default="linear",
                    choices=["linear", "constant_with_warmup", "cosine"],
                    help="constant_with_warmup = v3/MathLeap's warmupconstant.")
    ap.add_argument("--weight_decay", type=float, default=0.01)
    ap.add_argument("--bf16", action="store_true")
    ap.add_argument("--logging_steps", type=int, default=50)
    ap.add_argument("--checkpoint_save_steps", type=int, default=2000)
    ap.add_argument("--save_total_limit", type=int, default=2)
    ap.add_argument("--resume", action="store_true",
                    help="Resume from the latest checkpoint in --checkpoint_dir if one exists.")

    # Eval
    ap.add_argument("--k_eval", type=int, default=10)
    ap.add_argument("--eval_batch_size", type=int, default=8)
    ap.add_argument("--skip_baseline", action="store_true")
    ap.add_argument("--holdout", default=None,
                    help="holdout.jsonl from `holdout.py build`: drop every training row (all sources, "
                         "base included) that matches an eval item by name, exact text or containment.")
    ap.add_argument("--holdout_contain", type=float, default=0.6)
    ap.add_argument("--cross_source_dedup", action="store_true",
                    help="Drop an NL->Lean row whose normalised query was already kept by an EARLIER "
                         "--source (e.g. the same competition problem in FineLeanCorpus and NuminaMath). "
                         "Source order decides which copy survives.")
    ap.add_argument("--dry_run", action="store_true",
                    help="Build and report the mix, print sample batches, then exit (no model load).")
    args = ap.parse_args()

    global HOLDOUT, SEEN_QUERIES
    if args.cross_source_dedup:
        SEEN_QUERIES = set()
    if args.holdout:
        from holdout import Holdout
        HOLDOUT = Holdout(args.holdout, args.holdout_contain)
        print(f"Holdout: {len(HOLDOUT)} entries from {args.holdout} ({dict(HOLDOUT.by_eval)})")

    set_seed(args.seed)
    rng = random.Random(args.seed)
    os.makedirs(args.output_dir, exist_ok=True)

    # ---- base dataset + dev split (identical to v2) ----
    print("=== Load base dataset ===")
    ds = load_dataset(args.dataset_name, args.subset)[args.split]
    pairs = dedup_exact_pairs(build_pairs_from_hf_dataset(
        ds, args.query_field, args.doc_field, args.key_field, args.group_field, args.max_rows))
    train_pairs, dev_pairs = group_split(pairs, args.dev_frac, args.seed)
    print(f"Base pairs={len(pairs)} train={len(train_pairs)} dev={len(dev_pairs)}")
    if not train_pairs or not dev_pairs:
        raise RuntimeError("Train/dev split empty.")
    dev_modules = {norm_module(p.group) for p in dev_pairs}
    dev_docs = {p.d for p in dev_pairs}
    # Short names of dev theorems, for sources that carry a name but no module (Herald).
    n_base = len(ds) if args.max_rows is None else min(len(ds), args.max_rows)
    meta = ds.select(range(n_base)).select_columns(["module_name", "name"])
    dev_names = {
        (nm[-1] if isinstance(nm, list) else str(nm).split(".")[-1])
        for mod, nm in zip(meta["module_name"], meta["name"])
        if nm and norm_module(mod) in dev_modules
    }

    train_sets: Dict[str, Dataset] = {}
    manifest: Dict[str, dict] = {}

    # ---- eval holdout on the base TRAIN pairs (the dev split is never trained on) ----
    # Checked against the theorem's name and every text field a view may use, so a
    # theorem that is a query in another eval (e.g. the frenzy bench's own test split)
    # leaves training entirely.
    base_holdout = Counter()
    if HOLDOUT is not None and not args.no_base_train:
        fields = list(dict.fromkeys([args.query_field, args.doc_field, "name"]
                                    + [f.strip() for f in args.nl_view_fields.split(",")]
                                    + [f.strip() for f in args.lean_view_fields.split(",")]))
        fields = [f for f in fields if f in ds.column_names]
        tab = ds.select(range(n_base)).select_columns(fields)
        by_pair: Dict[Tuple[str, str], dict] = {}
        for row in tab:
            by_pair.setdefault((_s(row[args.query_field]), _s(row[args.doc_field])), row)
        kept_pairs = []
        for p in train_pairs:
            row = by_pair.get((p.q, p.d), {})
            nm = row.get("name")
            names = [".".join(nm) if isinstance(nm, list) else nm] if nm else []
            texts = [p.q, p.d] + [_s(row.get(f)) for f in fields if f not in (args.query_field, args.doc_field, "name")]
            hit = HOLDOUT.match(texts, names)
            if hit:
                base_holdout[f"holdout:{hit[0]}"] += 1
                log_holdout_hit("base", hit, p.q, p.d)
            else:
                kept_pairs.append(p)
        print(f"Base holdout: dropped {len(train_pairs) - len(kept_pairs)} of {len(train_pairs)} train pairs "
              f"{dict(base_holdout)}")
        train_pairs_for_training = kept_pairs
    else:
        train_pairs_for_training = train_pairs
    if not args.no_base_train and not args.multiview:
        q = [wrap_query(p.q, args.instruction) if args.wrap_query else p.q for p in train_pairs_for_training]
        d = [wrap_doc(p.d, args.doc_prefix) if args.wrap_doc else p.d for p in train_pairs_for_training]
        train_sets["base"] = Dataset.from_dict({"anchor": q, "positive": d})
        manifest["base"] = {"path": args.dataset_name, "format": "hf", "kept": len(q),
                            "dropped": dict(base_holdout), "columns": ["anchor", "positive"],
                            "batches_per_epoch": len(q) // args.batch_size}

    if not args.no_base_train and args.multiview:
        # v3's MultiViewDataset, materialised: v3 calls random.sample(all_views, 2) on every
        # access, so each epoch draws a fresh pair per concept. Here epoch e uses its own
        # seeded draw and all epochs are concatenated; training then runs one pass over them.
        nl_f = [f.strip() for f in args.nl_view_fields.split(",") if f.strip()]
        lean_f = [f.strip() for f in args.lean_view_fields.split(",") if f.strip()]
        cols = list(dict.fromkeys([args.query_field, args.doc_field] + nl_f + lean_f))
        tab = ds.select(range(n_base)).select_columns(cols)
        extra: Dict[Tuple[str, str], dict] = {}
        for row in tab:
            extra.setdefault((_s(row[args.query_field]), _s(row[args.doc_field])), row)
        concepts = []          # per train concept: list of (text, modality, field)
        for p in train_pairs_for_training:
            row = extra.get((p.q, p.d), {args.query_field: p.q, args.doc_field: p.d})
            views, seen_t = [], set()
            for f, mod in [(f, "nl") for f in nl_f] + [(f, "lean") for f in lean_f]:
                t = _s(row.get(f))
                if t and t not in seen_t:
                    seen_t.add(t)
                    views.append((t, mod, f))
            if len(views) >= 2:
                concepts.append(views)
        anchors, positives = [], []
        dirs, fields = Counter(), Counter()
        for e in range(args.epochs):
            vr = random.Random(args.seed + 1000 + e)
            for views in concepts:
                (a, am, af), (b, bm, bf) = vr.sample(views, 2)
                instr = args.instruction if am == "nl" else args.reverse_instruction
                anchors.append(wrap_query(a, instr) if args.wrap_query else a)
                positives.append(wrap_doc(b, args.doc_prefix) if args.wrap_doc else b)
                dirs[f"{am}->{bm}"] += 1
                fields[f"{af}->{bf}"] += 1
        train_sets["base"] = Dataset.from_dict({"anchor": anchors, "positive": positives})
        manifest["base"] = {"path": args.dataset_name, "format": "hf-multiview", "kept": len(anchors),
                            "concepts": len(concepts), "epochs_materialised": args.epochs,
                            "dropped": dict(base_holdout),
                            "columns": ["anchor", "positive"],
                            "batches_per_epoch": len(anchors) // args.batch_size,
                            "directions": dict(dirs), "field_pairs": dict(fields.most_common())}

    # ---- extra sources ----
    for spec in args.source:
        name, path, cap = parse_source(spec)
        if name in manifest:
            raise ValueError(f"duplicate source name {name!r}")
        dset, info = build_source(name, path, cap, args, dev_modules, dev_docs, dev_names, rng)
        manifest[name] = info
        if dset is not None:
            train_sets[name] = dset
    if not train_sets:
        raise RuntimeError("No training data.")

    # With --multiview the base already holds every epoch's fresh draw, so the trainer runs
    # one pass; the other sources are repeated so each is still seen --epochs times.
    train_epochs = args.epochs
    materialised = {n for n in train_sets if manifest[n].get("epochs_materialised")}
    if materialised and args.epochs > 1:
        for n in list(train_sets):
            if n not in materialised:
                train_sets[n] = concatenate_datasets([train_sets[n]] * args.epochs)
                manifest[n]["batches_per_epoch"] *= args.epochs
        train_epochs = 1

    total_batches = sum(m["batches_per_epoch"] for n, m in manifest.items() if n in train_sets)
    print(f"\n=== Training mix (batch={args.batch_size}, mixing={args.mixing}) ===")
    print(f"{'source':<22}{'format':<11}{'kept':>8}{'batches':>9}{'share':>8}  cols / dropped")
    for n, m in manifest.items():
        b = m["batches_per_epoch"] if n in train_sets else 0
        share = b / total_batches if total_batches else 0
        print(f"{n:<22}{m['format']:<11}{m['kept']:>8}{b:>9}{share:>8.1%}  "
              f"{'+'.join(c[0] for c in m['columns'])} {m.get('dropped', {})}")
        if "directions" in m:
            print(f"{'':<22}{m.get('concepts')} concepts x {m['epochs_materialised']} epoch(s); "
                  f"directions: {m['directions']}")
    if args.mixing == "round_robin":
        smallest = min(m["batches_per_epoch"] for n, m in manifest.items() if n in train_sets)
        print(f"(round_robin: ~{smallest * len(train_sets)} steps/epoch, stops at the smallest source)")
    else:
        print(f"~{total_batches} steps/epoch (NO_DUPLICATES may drop a few)")
    if HOLDOUT is not None:
        hits_path = os.path.join(args.output_dir, "holdout_hits.jsonl")
        with open(hits_path, "w", encoding="utf-8") as f:
            for h in HOLDOUT_HITS:
                f.write(json.dumps(h, ensure_ascii=False) + "\n")
        print(f"Holdout: {sum(_HIT_COUNT.values())} training rows dropped; sample of hits in {hits_path}")
    with open(os.path.join(args.output_dir, "mix_manifest.json"), "w", encoding="utf-8") as f:
        json.dump({"sources": manifest, "config": vars(args)}, f, indent=2, ensure_ascii=False)

    if args.dry_run:
        for n, dset in train_sets.items():
            ex = dset[0]
            print(f"\n--- {n} sample ---")
            for c, v in ex.items():
                print(f"  {c}: {v[:200]!r}")
        print("\nDry run: exiting before model load.")
        return

    # ---- model ----
    print("=== Load base model ===")
    model = load_model(args.model_name, args.device, args.max_seq_len)
    ev = dict(train_pairs=train_pairs, dev_pairs=dev_pairs, instruction=args.instruction,
              wrap_q=args.wrap_query, wrap_d=args.wrap_doc, doc_prefix=args.doc_prefix,
              k=args.k_eval, batch_size=args.eval_batch_size, device=args.device)

    base = None
    if not args.skip_baseline:
        print("=== Baseline eval (dev queries vs full corpus docs) ===")
        base = eval_retrieval_full_corpus(model=model, **ev)
        print("Baseline:", base)

    print("=== Fine-tune with CachedMultipleNegativesRankingLoss (multi-source) ===")
    loss = losses.CachedMultipleNegativesRankingLoss(model=model, mini_batch_size=args.mini_batch_size)
    targs = SentenceTransformerTrainingArguments(
        output_dir=args.checkpoint_dir,
        num_train_epochs=train_epochs,
        per_device_train_batch_size=args.batch_size,
        learning_rate=args.lr,
        warmup_steps=args.warmup_steps,
        lr_scheduler_type=args.lr_scheduler,
        weight_decay=args.weight_decay,
        max_grad_norm=1.0,
        bf16=args.bf16,
        batch_sampler=BatchSamplers.NO_DUPLICATES,
        multi_dataset_batch_sampler=(MultiDatasetBatchSamplers.PROPORTIONAL if args.mixing == "proportional"
                                     else MultiDatasetBatchSamplers.ROUND_ROBIN),
        dataloader_drop_last=True,
        logging_steps=args.logging_steps,
        save_strategy="steps",
        save_steps=args.checkpoint_save_steps,
        save_total_limit=args.save_total_limit,
        seed=args.seed,
        report_to="none",
        use_cpu=(args.device == "cpu"),
    )
    trainer = SentenceTransformerTrainer(
        model=model,
        args=targs,
        train_dataset=DatasetDict(train_sets),
        loss=loss,  # same loss for every source; handles pairs and triplets
    )
    t0 = time.time()
    resume = None
    if args.resume and os.path.isdir(args.checkpoint_dir):
        ckpts = [d for d in os.listdir(args.checkpoint_dir) if re.fullmatch(r"checkpoint-\d+", d)]
        if ckpts:
            resume = os.path.join(args.checkpoint_dir, max(ckpts, key=lambda d: int(d.split("-")[1])))
            print(f"Resuming from {resume}")
    trainer.train(resume_from_checkpoint=resume)
    train_secs = time.time() - t0
    model.save(args.output_dir)
    print(f"Training time: {train_secs:.1f}s; saved to {args.output_dir}")

    print("=== Post-train eval ===")
    ft_model = load_model(args.output_dir, args.device, args.max_seq_len)
    ft = eval_retrieval_full_corpus(model=ft_model, **ev)
    print("Finetuned:", ft)

    with open(os.path.join(args.output_dir, "metrics.json"), "w", encoding="utf-8") as f:
        json.dump({
            "baseline": {"k": args.k_eval, **base} if base else None,
            "finetuned": {"k": args.k_eval, **ft},
            "config": vars(args),
            "mix": manifest,
            "counts": {"base_train": len(train_pairs), "dev": len(dev_pairs)},
            "train_seconds": train_secs,
            "eval_setting": "dev queries vs (train+dev) doc corpus; gold is dev doc index in full corpus",
            "faiss_available": _HAVE_FAISS,
            "method": "CachedMultipleNegativesRankingLoss, per-source batches, NO_DUPLICATES sampler",
        }, f, indent=2, ensure_ascii=False)
    print(f"Wrote metrics: {args.output_dir}/metrics.json")


if __name__ == "__main__":
    main()
