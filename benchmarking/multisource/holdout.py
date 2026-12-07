#!/usr/bin/env python3
"""Eval holdout: collect every eval item into one file, then drop training rows that overlap it.

Two parts:

  build   python holdout.py build --out holdout.jsonl [--bench_dir DIR] [--extra NAME=PATH:FIELDS[:NAMEFIELD]]
          Writes one JSON line per protected eval text / declaration name.

  Holdout(path).match(texts, names) -> None | (eval, eval_id, how)
          Used by train_qwen_mnrl_multisource.py --holdout. A training row is dropped when
            * any of its declaration names equals a held-out name ("name"), or
            * for sources with unqualified names (Herald), the last name component equals the
              last component of a specific held-out name ("short_name"), or
            * one of its texts equals a held-out text after normalisation ("exact"), or
            * a long free-text held-out item is mostly contained in one of its texts, or the
              reverse ("contain"): token 8-gram containment >= threshold.
          Each entry's "match" field limits it to name / exact / contain (see below).

Normalisation: NFKC, lower case, LaTeX delimiters and \\left/\\right dropped, braces and
backslashes turned into spaces, tokens = words or single symbols. Declaration names are
compared with '.' and '_' unified, since some evals (equiv_vs_imp) store Foo_bar for Foo.bar.

What is protected (build):
  meld        both statements of every pair (+ distractors with --meld_distractors)
  evi         premise / equivalent / implied texts and every equivalent/implied theorem name
  blueprints  LaTeX statement, Lean statement and declaration name of every theorem
  frenzy      the bench's test split (saharshb/mathlib-informal-split), by theorem NAME (the
              bench's own "clean" definition). It is a different split of the same FrenzyMath
              data the base trains on, so without this the frenzy suite scores training theorems.
  mirb        every query of leanps / mathlibretrieval / modup (not the shared corpora)
  ts_test     theorem-search-dataset theorem-test queries (the trainer already drops
              theorems from those papers; recorded here for the audit)
  --extra     any other file, e.g. Putnam or textbook formalisations once available
"""

from __future__ import annotations

import argparse
import ast
import glob
import json
import os
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from typing import Dict, Iterable, List, Optional, Set, Tuple

NGRAM = 8
MIN_TOKENS = 12         # shorter held-out texts are matched exactly only
EXACT_MIN = 6           # shorter texts are not matched at all (": Cocone F", "b ≤ c"): too generic
CONTAIN = 0.6           # containment threshold
MIN_SHARED_REVERSE = 12 # reverse containment also needs this many shared n-grams
STOP_DF = 20            # n-grams in more eval texts than this are ignored (boilerplate)

# Each entry says how strongly it may match ("match" field):
#   name     declaration names only (theorem-level evals over Mathlib, e.g. frenzy)
#   exact    whole-text equality after normalisation (Lean text: templated, binder-heavy)
#   contain  exact, or 8-gram containment either way (free NL / LaTeX: MELD, blueprints, ...)
# Containment on Mathlib-derived text (LLM descriptions, signatures) matched unrelated
# theorems through shared templates and binders, so it is reserved for free text.

_LATEX_DROP = re.compile(r"\\[()\[\]]|\$|\\left|\\right|\\displaystyle|\\,|\\;|\\!|~")
_TOKEN = re.compile(r"\w+|[^\w\s]", re.UNICODE)
# Declarations only where Lean puts them: at the start of a line, after optional attributes
# and modifiers. Matching anywhere read LaTeX prose ("class ${D}...") as a declaration.
DECL_RE = re.compile(
    r"^[ \t]*(?:@\[[^\]]*\][ \t]*)?(?:(?:private|protected|noncomputable|nonrec|partial)[ \t]+)*"
    r"(?:theorem|lemma|def|abbrev|instance|structure|class)[ \t]+([^\s:({\[]+)", re.M)


def norm_text(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "").lower()
    s = _LATEX_DROP.sub(" ", s)
    s = s.replace("{", " ").replace("}", " ").replace("\\", " ")
    return " ".join(_TOKEN.findall(s))


def norm_name(n) -> str:
    if isinstance(n, (list, tuple)):
        n = ".".join(str(x) for x in n)
    n = str(n or "").strip()
    if n.startswith("[") and n.endswith("]"):          # stringified list, as in the frenzy parquet
        try:
            n = ".".join(ast.literal_eval(n))
        except Exception:
            pass
    n = re.sub(r"_extracted$", "", n)
    return n.replace(".", "_") if n and n.lower() != "none" else ""


def short_name(n) -> str:
    """Last component of a declaration name: `PMF.binomial_apply_zero` -> `binomial_apply_zero`."""
    if isinstance(n, (list, tuple)):
        n = ".".join(str(x) for x in n)
    n = str(n or "").strip()
    if n.startswith("[") and n.endswith("]"):
        try:
            n = ".".join(ast.literal_eval(n))
        except Exception:
            pass
    n = re.sub(r"_extracted$", "", n).split(".")[-1]
    return n if n and n.lower() != "none" else ""


def specific(name: str) -> bool:
    """Names precise enough to identify one declaration. Blueprint projects declare short
    unqualified names (S, D, rho, tau, derivative) that collide with competition code."""
    return bool(name) and ("." in name or "_" in name or len(name) >= 12)


def names_in(text: str) -> Set[str]:
    """Declaration names written in Lean text (`theorem Foo.bar ...`)."""
    return {norm_name(m) for m in DECL_RE.findall(text or "") if norm_name(m)}


def grams(tokens: List[str]) -> Set[int]:
    return {hash(tuple(tokens[i:i + NGRAM])) for i in range(len(tokens) - NGRAM + 1)}


def _as_list(v) -> list:
    if isinstance(v, list):
        return v
    if isinstance(v, str) and v.startswith("["):
        try:
            return ast.literal_eval(v)
        except Exception:
            return [v]
    return [v] if v else []


# ------------------------------------------------------------------------ matching

class Holdout:
    def __init__(self, path: str, contain: float = CONTAIN):
        self.contain = contain
        self.names: Dict[str, Tuple[str, str]] = {}
        # Last name component -> eval item, for training rows whose declarations carry no
        # namespace (Herald writes `binomial_apply_zero_extracted` for PMF.binomial_apply_zero,
        # which the qualified index above never matches). Only specific short names are kept.
        self.short_names: Dict[str, Tuple[str, str]] = {}
        self.exact: Dict[str, Tuple[str, str]] = {}
        self.items: List[Tuple[str, str, int]] = []      # (eval, id, n_grams kept)
        self.index: Dict[int, List[int]] = defaultdict(list)
        self.by_eval = Counter()
        long_grams: List[Set[int]] = []
        with open(path, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                key = (r["eval"], str(r["id"]))
                self.by_eval[r["eval"]] += 1
                if r.get("name") and specific(str(r["name"]).strip()):
                    self.names.setdefault(norm_name(r["name"]), key)
                    sn = short_name(r["name"])
                    if specific(sn):
                        self.short_names.setdefault(sn, key)
                how = r.get("match", "contain")
                if r.get("text") and how in ("exact", "contain"):
                    t = norm_text(r["text"])
                    toks = t.split()
                    if len(toks) < EXACT_MIN:
                        continue
                    self.exact.setdefault(t, key)
                    if how == "contain" and len(toks) >= MIN_TOKENS:
                        self.items.append((key[0], key[1], 0))
                        long_grams.append(grams(toks))
        df = Counter(g for gs in long_grams for g in gs)
        self.stop = {g for g, c in df.items() if c > STOP_DF}
        for i, gs in enumerate(long_grams):
            kept = gs - self.stop
            ev, eid, _ = self.items[i]
            self.items[i] = (ev, eid, len(kept))
            for g in kept:
                self.index[g].append(i)

    def __len__(self) -> int:
        return len(self.exact) + len(self.names)

    def match(self, texts: Iterable[str], names: Iterable[str] = (),
              short_names: Iterable[str] = ()) -> Optional[Tuple[str, str, str]]:
        """`short_names`: unqualified declaration names (no namespace), matched against the
        last component of every held-out name. Over-matches across namespaces by design."""
        for n in names:
            hit = self.names.get(norm_name(n))
            if hit:
                return hit[0], hit[1], "name"
        for n in short_names:
            hit = self.short_names.get(short_name(n))
            if hit:
                return hit[0], hit[1], "short_name"
        for text in texts:
            if not text:
                continue
            t = norm_text(text)
            hit = self.exact.get(t)
            if hit:
                return hit[0], hit[1], "exact"
            for n in names_in(text):
                hit = self.names.get(n)
                if hit:
                    return hit[0], hit[1], "name"
            toks = t.split()
            if len(toks) < NGRAM:
                continue
            tg = grams(toks) - self.stop
            if not tg:
                continue
            cnt = Counter()
            for g in tg:
                for i in self.index.get(g, ()):
                    cnt[i] += 1
            for i, shared in cnt.items():
                ev, eid, n_ev = self.items[i]
                if n_ev and shared / n_ev >= self.contain:
                    return ev, eid, "contain"
                if shared >= MIN_SHARED_REVERSE and shared / len(tg) >= self.contain:
                    return ev, eid, "contain"
        return None


# ------------------------------------------------------------------------- building

def _rec(ev, eid, text=None, name=None, match="contain") -> dict:
    r = {"eval": ev, "id": str(eid)}
    if isinstance(text, str) and text.strip():
        r["text"] = text
        r["match"] = match
    if isinstance(name, (list, tuple)):
        name = ".".join(str(x) for x in name)
    if name:
        r["name"] = str(name)
    return r


def from_meld(path: str, distractors: bool) -> Iterable[dict]:
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    pairs = d["pairs"] if isinstance(d, dict) else d
    for p in pairs:
        for side in ("entry_1", "entry_2"):
            yield _rec("meld", f"{p.get('id')}:{side}", (p.get(side) or {}).get("statement"))
    if distractors and isinstance(d, dict) and d.get("distractors"):
        for framing, items in d["distractors"].items():
            for k, it in enumerate(items):
                yield _rec("meld_distractor", f"{framing}:{k}",
                           it.get("statement") if isinstance(it, dict) else it)


def from_evi(path: str) -> Iterable[dict]:
    with open(path, encoding="utf-8") as f:
        for line in f:
            it = json.loads(line)
            yield _rec("evi", it["id"], f"{it.get('binders') or ''} : {it['premise']}".strip(" :"), match="exact")
            for t in _as_list(it.get("equivalent")) + _as_list(it.get("implied")):
                yield _rec("evi", it["id"], t, match="exact")
            for n in _as_list(it.get("equivalent_ids")) + _as_list(it.get("implied_ids")):
                yield _rec("evi", it["id"], name=n)


def from_blueprints(path: str) -> Iterable[dict]:
    with open(path, encoding="utf-8") as f:
        for bp in json.load(f):
            for t in bp.get("theorems", []):
                eid = f"{bp.get('blueprint_url', '')}#{t.get('id')}"
                yield _rec("blueprints", eid, t.get("LaTeX"))
                yield _rec("blueprints", eid, t.get("highlighted"), match="exact")
                if t.get("lean_decl"):
                    yield _rec("blueprints", eid, name=t["lean_decl"])


def from_frenzy(path: str) -> Iterable[dict]:
    import pyarrow.parquet as pq
    # The bench itself calls a query clean when its theorem NAME is not in training,
    # so the holdout is the same: names only.
    for r in pq.read_table(path).to_pylist():
        eid = norm_name(r.get("name")) or r.get("index")
        yield _rec("frenzy", eid, name=r.get("name"))


def from_mirb(dirpath: str) -> Iterable[dict]:
    for q in sorted(glob.glob(os.path.join(dirpath, "*", "queries.jsonl"))):
        task = os.path.basename(os.path.dirname(q))
        with open(q, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                # leanps queries are Lean proof states (binder-heavy): exact only.
                yield _rec(f"mirb_{task}", r.get("_id"), r.get("text"),
                           match="exact" if task == "leanps" else "contain")


def from_ts_test() -> Iterable[dict]:
    from datasets import load_dataset
    t = load_dataset("uw-math-ai/theorem-search-dataset", "theorem-test", split="train")
    for i, r in enumerate(t):
        yield _rec("ts_test", i, r.get("query"))


def from_extra(spec: str) -> Iterable[dict]:
    """NAME=PATH:field1,field2[:namefield] for a .json list or .jsonl file."""
    name, rest = spec.split("=", 1)
    parts = rest.split(":")
    path, fields = parts[0], [f for f in (parts[1].split(",") if len(parts) > 1 else []) if f]
    namefield = parts[2] if len(parts) > 2 else None
    with open(path, encoding="utf-8") as f:
        head = f.read(1)
        f.seek(0)
        rows = json.load(f) if head == "[" else [json.loads(l) for l in f if l.strip()]
    for k, r in enumerate(rows):
        for fl in fields:
            for v in _as_list(r.get(fl)):
                yield _rec(name, r.get("id", k), v if isinstance(v, str) else json.dumps(v))
        if namefield and r.get(namefield):
            yield _rec(name, r.get("id", k), name=r[namefield])


def build(args) -> None:
    b = args.bench_dir
    sources = []
    p = os.path.join(b, "meld", "adversarial_theorem_pairs_2.json")
    if os.path.exists(p):
        sources.append(("meld", from_meld(p, args.meld_distractors)))
    p = os.path.join(b, "equiv_vs_imp.jsonl")             # the checked file is a subset
    if os.path.exists(p):
        sources.append(("evi", from_evi(p)))
    p = os.path.join(b, "blueprints.json")
    if os.path.exists(p):
        sources.append(("blueprints", from_blueprints(p)))
    p = os.path.join(b, "frenzy", "data", "test-00000-of-00001.parquet")
    if os.path.exists(p):
        sources.append(("frenzy", from_frenzy(p)))
    p = os.path.join(b, "mirb")
    if os.path.isdir(p):
        sources.append(("mirb", from_mirb(p)))
    if not args.no_ts_test:
        sources.append(("ts_test", from_ts_test()))
    for spec in args.extra:
        sources.append((spec.split("=", 1)[0], from_extra(spec)))

    counts = Counter()
    seen = set()
    with open(args.out, "w", encoding="utf-8") as out:
        for label, gen in sources:
            for r in gen:
                k = (r["eval"], r.get("text"), r.get("name"))
                if (not r.get("text") and not r.get("name")) or k in seen:
                    continue
                seen.add(k)
                counts[r["eval"]] += 1
                out.write(json.dumps(r, ensure_ascii=False) + "\n")
    missing = [s for s in ("meld", "evi", "blueprints", "frenzy", "mirb")
               if s not in {l for l, _ in sources}]
    print(f"wrote {sum(counts.values())} holdout entries to {args.out}")
    for ev, c in sorted(counts.items()):
        print(f"  {ev:<22}{c:>7}")
    if missing:
        print(f"[warn] not found under {b}: {', '.join(missing)}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    bp = sub.add_parser("build")
    bp.add_argument("--out", default="holdout.jsonl")
    bp.add_argument("--bench_dir", default="data/bench")
    bp.add_argument("--meld_distractors", action="store_true")
    bp.add_argument("--no_ts_test", action="store_true")
    bp.add_argument("--extra", action="append", default=[], metavar="NAME=PATH:FIELDS[:NAMEFIELD]")
    cp = sub.add_parser("check", help="test one text against a holdout file")
    cp.add_argument("holdout")
    cp.add_argument("text")
    args = ap.parse_args()
    if args.cmd == "build":
        build(args)
    else:
        print(Holdout(args.holdout).match([args.text]))


if __name__ == "__main__":
    main()
