#!/usr/bin/env python3
"""Score embedding models on MELD (Mathematical Equivalence under Linguistic Diversity).

MELD asks one question: does the model know that two statements of the SAME
mathematical fact, written in the dialects of two different subfields, mean the
same thing? 270 hand-curated positive pairs, 541 adversarial distractors that
are lexically close but mathematically false.

    uw-math-ai/MELD-dataset

WHY THIS SCRIPT EXISTS. There is no MELD eval in this repo and no stored MELD
result for any of our checkpoints (checked every branch). So rather than
comparing against a number whose protocol we cannot reconstruct, this scores
every model ourselves under one protocol. MELD is 1,081 short statements, so a
model costs ~1-2 min of GPU after load -- scoring the base-only arm again is
cheaper than guessing what was done to it before.

PROTOCOL. Retrieval, following the dataset card's second suggested protocol:

    query     = entry_1.statement                       (270)
    candidates= every entry_2.statement + distractors   (270 + 541 = 811)
    gold      = that pair's own entry_2

Encoding, normalisation and top-k search are imported from the trainer
(`load_st_model`, `encode_texts`, `wrap_query`, `wrap_doc`), so a checkpoint is
treated exactly as it is in metrics.json.

Because the published protocol is unknown, each model is scored under every
combination of three binary choices and all of them are written out:

    wrap      instruct | plain     query wrapped as "Instruct: ...\\nQuery: ..."
                                   (both arms trained with --wrap_query) or raw
    corpus    full | pairs_only    811 candidates, or the 270 entry_2 only
    direction fwd | rev            entry_1->entry_2, or entry_2->entry_1

That is 8 metric blocks from 2 encode passes. The PRIMARY config -- the one the
comparison table uses -- is wrap=instruct, corpus=full, direction=fwd.
meld_compare.py checks all 8 against the published stock-Qwen numbers to show
which protocol the paper most likely used.

Per-query ranks are written for every config, which is what makes the paired
McNemar and bootstrap tests in meld_compare.py possible.

NEEDS A GPU -- run via meld_eval.slurm.

    python meld_eval.py \
      --models paper=checkpoints/mv3_qwen8b_paper_ep2 \
               docstrings=checkpoints/mv3_qwen8b_docstrings_ep2 \
      --meld_pairs data/meld/adversarial_theorem_pairs_2.json \
      --meld_distractors data/meld/distractors_all.json \
      --out_dir results/meld
"""
import argparse
import importlib.util
import json
import os
import sys

import numpy as np

TRAINER = "train_qwen_mnrl_multiview_v3_tg.py"

# MELD is statement -> equivalent statement. Neither of the trainer's default
# instructions (NL->Lean, Lean->NL) describes that task, so MELD gets its own.
MELD_INSTRUCTION = (
    "Retrieve the statement that expresses the same mathematical fact as the "
    "given statement."
)

PRIMARY = {"wrap": "instruct", "corpus": "full", "direction": "fwd"}


def import_trainer(path=None):
    """Load the trainer as a module so we reuse its exact encode/search code."""
    here = os.path.dirname(os.path.abspath(__file__))
    for cand in [p for p in (path, os.path.join(here, TRAINER),
                             os.path.join(os.getcwd(), TRAINER)) if p]:
        if os.path.isfile(cand):
            spec = importlib.util.spec_from_file_location("mv3_trainer", cand)
            mod = importlib.util.module_from_spec(spec)
            sys.modules["mv3_trainer"] = mod
            spec.loader.exec_module(mod)
            print(f"imported trainer from {cand}")
            return mod
    sys.exit(f"ERROR: could not find {TRAINER}; pass --trainer /path/to/it")


def load_meld(pairs_path, distractors_path):
    """Return (pairs, distractors). Either file can supply the distractors."""
    with open(pairs_path, encoding="utf-8") as fh:
        blob = json.load(fh)

    if isinstance(blob, dict) and "pairs" in blob:
        pairs = blob["pairs"]
        embedded = blob.get("distractors")
    elif isinstance(blob, list):
        pairs, embedded = blob, None
    else:
        sys.exit(f"ERROR: {pairs_path} is neither a list nor an object with 'pairs'")

    distractors = embedded
    if distractors_path and os.path.isfile(distractors_path):
        with open(distractors_path, encoding="utf-8") as fh:
            distractors = json.load(fh)
    if distractors is None:
        sys.exit("ERROR: no distractors found in either file")

    clean = []
    for p in pairs:
        s1 = (p.get("entry_1") or {}).get("statement")
        s2 = (p.get("entry_2") or {}).get("statement")
        if s1 and s2:
            clean.append(p)
    dropped = len(pairs) - len(clean)
    if dropped:
        print(f"WARNING: dropped {dropped} pair(s) missing a statement")
    return clean, distractors


def flatten_distractors(distractors):
    """framing -> [str] becomes a flat list, de-duplicated, order preserved."""
    flat, seen = [], set()
    for framing in sorted(distractors):
        for s in distractors[framing]:
            if isinstance(s, str) and s and s not in seen:
                seen.add(s)
                flat.append(s)
    return flat


def truncation_report(model, texts, max_seq_len):
    """How many statements does max_seq_len actually cut off?"""
    try:
        tok = model.tokenizer
        lengths = [len(tok(t, add_special_tokens=True)["input_ids"]) for t in texts]
    except Exception as e:                                    # noqa: BLE001
        print(f"[tokens] could not measure truncation ({type(e).__name__}: {e})")
        return None
    over = sum(1 for n in lengths if n > max_seq_len)
    rep = {
        "max_seq_len": max_seq_len,
        "n_texts": len(lengths),
        "n_truncated": over,
        "frac_truncated": over / len(lengths) if lengths else 0.0,
        "p50_tokens": int(np.percentile(lengths, 50)),
        "p95_tokens": int(np.percentile(lengths, 95)),
        "max_tokens": max(lengths) if lengths else 0,
    }
    print(f"[tokens] median {rep['p50_tokens']}, p95 {rep['p95_tokens']}, "
          f"max {rep['max_tokens']}; {over}/{len(lengths)} "
          f"({100*rep['frac_truncated']:.1f}%) truncated at {max_seq_len}")
    return rep


def score_block(q_emb, cand_emb, gold_idx, pairs, ks, q_framing, d_framing):
    """Full-ranking metrics plus per-query ranks.

    rank = 1 + (number of candidates scoring strictly above the gold), so ties
    resolve in the gold's favour. Deterministic, and it never depends on a
    top-k cutoff -- that is what lets us report a true mean rank.
    """
    sims = q_emb @ cand_emb.T                       # (nq, ncand), both L2-normed
    nq, ncand = sims.shape

    ranks, per_query = [], []
    for i in range(nq):
        gold_sim = sims[i, gold_idx[i]]
        rank = int(1 + np.sum(sims[i] > gold_sim))
        ranks.append(rank)
        p = pairs[i]
        per_query.append({
            "id": p.get("id"),
            "domain": p.get("domain"),
            "topic": p.get("topic"),
            "framing_query": (p.get(q_framing) or {}).get("framing"),
            "framing_gold": (p.get(d_framing) or {}).get("framing"),
            "rank": rank,
            "hit@1": bool(rank <= 1),
        })

    ranks_arr = np.asarray(ranks, dtype=np.float64)
    out = {f"recall@{k}": float(np.mean(ranks_arr <= k)) for k in ks}
    out.update({
        "mrr": float(np.mean(1.0 / ranks_arr)),
        "mean_rank": float(np.mean(ranks_arr)),
        "median_rank": float(np.median(ranks_arr)),
        "n_queries": int(nq),
        "corpus_size": int(ncand),
        "per_query": per_query,
    })
    return out


def eval_model(T, label, path, pairs, distractor_list, args):
    """Score one model under all 8 configs. Returns the result dict."""
    print(f"\n{'='*70}\n{label}  <-  {path}\n{'='*70}", flush=True)

    e1 = [p["entry_1"]["statement"] for p in pairs]
    e2 = [p["entry_2"]["statement"] for p in pairs]
    n = len(pairs)

    model = T.load_st_model(path, device=args.device, max_seq_len=args.max_seq_len)
    trunc = truncation_report(model, e1 + e2 + distractor_list, args.max_seq_len)

    ks = sorted({1, 5, 10, args.k})
    result = {
        "model_label": label,
        "model_path": path,
        "meld": {
            "n_pairs": n,
            "n_distractors": len(distractor_list),
            "pairs_file": os.path.abspath(args.meld_pairs),
            "distractors_file": os.path.abspath(args.meld_distractors),
        },
        "settings": {
            "protocol": "retrieval: entry_1 query vs entry_2 + distractor pool",
            "instruction": args.instruction,
            "doc_prefix": args.doc_prefix,
            "wrap_doc": bool(args.wrap_doc),
            "max_seq_len": args.max_seq_len,
            "batch_size": args.batch_size,
            "device": args.device,
            "ks": ks,
            "normalize": "L2 (trainer encode_texts)",
            "similarity": "inner product on L2-normalised vectors (= cosine)",
            "rank_rule": "1 + count(sim > gold_sim); ties favour gold",
            "primary_config": PRIMARY,
        },
        "truncation": trunc,
        "configs": {},
    }

    # Candidate-side texts do not depend on the wrap setting unless --wrap_doc
    # is on (it is off by default, matching run.slurm), so encode them once.
    doc_cache = {}

    for wrap in ("instruct", "plain"):
        # One encode pass per wrap setting covers every corpus x direction cut.
        if wrap == "instruct":
            q1 = [T.wrap_query(t, args.instruction) for t in e1]
            q2 = [T.wrap_query(t, args.instruction) for t in e2]
        else:
            q1, q2 = list(e1), list(e2)

        if args.wrap_doc:
            d1 = [T.wrap_doc(t, args.doc_prefix) for t in e1]
            d2 = [T.wrap_doc(t, args.doc_prefix) for t in e2]
            dd = [T.wrap_doc(t, args.doc_prefix) for t in distractor_list]
        else:
            d1, d2, dd = list(e1), list(e2), list(distractor_list)

        enc = lambda xs: T.encode_texts(model, xs, batch_size=args.batch_size,
                                        device=args.device)
        n_docs = 0 if (doc_cache and not args.wrap_doc) else len(d1) + len(d2) + len(dd)
        print(f"\n--- wrap={wrap}: encoding {len(q1) + len(q2) + n_docs} texts ---",
              flush=True)
        q1_emb, q2_emb = enc(q1), enc(q2)

        if doc_cache and not args.wrap_doc:
            d1_emb, d2_emb, dd_emb = doc_cache["d1"], doc_cache["d2"], doc_cache["dd"]
            print("    (reusing candidate embeddings: --wrap_doc is off, so they "
                  "do not depend on the wrap setting)")
        else:
            d1_emb, d2_emb = enc(d1), enc(d2)
            dd_emb = enc(dd) if dd else np.zeros((0, d2_emb.shape[1]), dtype=np.float32)
            doc_cache = {"d1": d1_emb, "d2": d2_emb, "dd": dd_emb}

        for direction in ("fwd", "rev"):
            # fwd: entry_1 asks, entry_2 answers. rev: the other way round.
            if direction == "fwd":
                q_emb, gold_emb, q_f, d_f = q1_emb, d2_emb, "entry_1", "entry_2"
            else:
                q_emb, gold_emb, q_f, d_f = q2_emb, d1_emb, "entry_2", "entry_1"

            for corpus in ("full", "pairs_only"):
                if corpus == "full":
                    cand = np.vstack([gold_emb, dd_emb]) if len(dd_emb) else gold_emb
                else:
                    cand = gold_emb
                gold_idx = list(range(n))        # gold sits at its own index

                key = f"wrap={wrap}|corpus={corpus}|direction={direction}"
                block = score_block(q_emb, cand, gold_idx, pairs, ks, q_f, d_f)
                result["configs"][key] = block
                star = "  <-- PRIMARY" if (wrap == PRIMARY["wrap"]
                                           and corpus == PRIMARY["corpus"]
                                           and direction == PRIMARY["direction"]) else ""
                print(f"  {key:<46} R@1 {block['recall@1']:.4f}  "
                      f"R@5 {block['recall@5']:.4f}  R@10 {block['recall@10']:.4f}  "
                      f"MRR {block['mrr']:.4f}  mean rank {block['mean_rank']:.2f}  "
                      f"(n={block['n_queries']}, corpus={block['corpus_size']}){star}",
                      flush=True)

    del model
    try:
        import torch
        torch.cuda.empty_cache()
    except Exception:                                         # noqa: BLE001
        pass
    return result


def parse_models(specs):
    """'label=path' or bare path (label derived from the basename)."""
    out = []
    for s in specs:
        if "=" in s:
            label, path = s.split("=", 1)
        else:
            path, label = s, os.path.basename(s.rstrip("/")) or s
        out.append((label.strip(), path.strip()))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models", nargs="+", required=True,
                    help="label=path (or bare path), e.g. "
                         "stock=Qwen/Qwen3-Embedding-8B paper=checkpoints/mv3_qwen8b_paper_ep2")
    ap.add_argument("--meld_pairs", default="data/meld/adversarial_theorem_pairs_2.json")
    ap.add_argument("--meld_distractors", default="data/meld/distractors_all.json")
    ap.add_argument("--out_dir", default="results/meld")
    ap.add_argument("--trainer", default=None, help=f"path to {TRAINER}")
    ap.add_argument("--device", default="cuda")
    ap.add_argument("--batch_size", type=int, default=8)
    ap.add_argument("--max_seq_len", type=int, default=128,
                    help="128 matches the training recipe; raise it to stop truncating")
    ap.add_argument("--k", type=int, default=10)
    ap.add_argument("--instruction", default=MELD_INSTRUCTION)
    ap.add_argument("--doc_prefix", default="Document")
    ap.add_argument("--wrap_doc", action="store_true",
                    help="off by default: run.slurm trained with --wrap_query but NOT --wrap_doc")
    args = ap.parse_args()

    T = import_trainer(args.trainer)
    pairs, distractors = load_meld(args.meld_pairs, args.meld_distractors)
    distractor_list = flatten_distractors(distractors)
    print(f"MELD: {len(pairs)} pairs, {len(distractor_list)} distractors "
          f"-> {len(pairs) + len(distractor_list)} candidates in the full pool")

    os.makedirs(args.out_dir, exist_ok=True)
    written = []
    for label, path in parse_models(args.models):
        res = eval_model(T, label, path, pairs, distractor_list, args)
        dest = os.path.join(args.out_dir, f"{label}.json")
        with open(dest, "w", encoding="utf-8") as fh:
            json.dump(res, fh, indent=2)
        print(f"\nwrote {dest}")
        written.append(dest)

    print("\n" + "="*70)
    print("Done. Results:")
    for w in written:
        print(f"  {w}")
    print(f"\nNext: python meld_compare.py --results {args.out_dir} --markdown")


if __name__ == "__main__":
    main()
