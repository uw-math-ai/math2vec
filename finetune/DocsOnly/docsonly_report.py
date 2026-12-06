#!/usr/bin/env python3
"""Docs-only experiment: every number the summary needs, labelled by MODEL NAME.

Login node, CPU, standard library only. Run from /gpfs/scrubbed/$USER/mathlib-ft:

    python3 repo/finetune/DocsOnly/docsonly_report.py

Sections
  A. Dev-set identity + [extra]/[docsonly] counts, from each run's metrics.json
  B. Main benchmark (NL -> Lean signature), with deltas vs Arm 1 and vs FrenzyMath-only
  C. MELD source per model, and for every model rescored this time: are its
     per-query ranks identical to the archived ones (all 8 configs)?
  D. MELD tables, wrapped (primary) and unwrapped protocols
  E. MELD paired tests, using meld_compare.py's own McNemar and bootstrap
  F. Docstring eval: the new model(s) beside Arm 1's archived numbers

A model with no checkpoint is read from the archive; every fallback is printed.
"""
import argparse
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "MathLibDocstrings"))
import meld_compare as MC  # noqa: E402  (mcnemar_exact, bootstrap_ci, aligned)

USER = os.environ.get("USER", "")
ARCH = f"/gpfs/projects/mathai/math2vec/experiments/{USER}"

# (meld label, run name, display name)
MODELS = [
    ("stock_qwen8b", None, "stock"),
    ("paper", "mv3_qwen8b_paper_ep2", "FrenzyMath only"),
    ("a1", "mv3_qwen8b_a1_ep2", "FrenzyMath+A1"),
    ("docs2_arm1", "mv3_qwen8b_docs2_ep2", "Arm 1"),
    ("docs2_arm2", "mv3_qwen8b_docs2sum_ep2", "Arm 2"),
    ("docsonly", "mv3_qwen8b_docsonly_ep2", "Docs-only"),
    ("a1only", "mv3_qwen8b_a1only_ep2", "A1-only"),
]
NAME = {m[0]: m[2] for m in MODELS}
NEW = {"docsonly", "a1only"}

# Archived metrics.json for runs whose checkpoint may be gone.
METRICS_FALLBACK = {
    "mv3_qwen8b_paper_ep2": [f"{ARCH}/MathLibDocstrings/mv3_qwen8b_paper_ep2/metrics.json"],
    "mv3_qwen8b_a1_ep2": [f"{ARCH}/MathLibDocstrings/mv3_qwen8b_a1_ep2/metrics.json",
                          f"{ARCH}/MathlibDocs2/metrics_a1_baseline.json"],
    "mv3_qwen8b_docs2_ep2": [f"{ARCH}/MathlibDocs2/metrics_docs2_arm1.json"],
    "mv3_qwen8b_docs2sum_ep2": [f"{ARCH}/MathlibDocs2/metrics_docs2_arm2.json"],
}

PRIMARY = "wrap=instruct|corpus=full|direction=fwd"
UNWRAPPED = "wrap=plain|corpus=full|direction=fwd"

PAIRS = [  # (treatment, base): ΔR@1 = treatment - base
    ("docsonly", "docs2_arm1"),
    ("docsonly", "a1"),
    ("docsonly", "paper"),
    ("docsonly", "stock_qwen8b"),
    ("a1only", "a1"),
    ("a1only", "docsonly"),
]


def hr(t):
    print("\n" + "=" * 78 + "\n" + t + "\n" + "=" * 78)


def load_json(p):
    with open(p, encoding="utf-8") as fh:
        return json.load(fh)


def find_metrics(run):
    for p in [f"checkpoints/{run}/metrics.json"] + METRICS_FALLBACK.get(run, []):
        if os.path.isfile(p):
            return p
    return None


def section_main():
    hr("A. DEV-SET IDENTITY AND TRAINING COUNTS  +  B. MAIN BENCHMARK (NL -> Lean signature)")
    rows, sigs = [], {}
    for label, run, name in MODELS:
        if not run:
            continue
        p = find_metrics(run)
        if not p:
            print(f"  {name:<16} {run}: no metrics.json on scratch or in the archive")
            continue
        d = load_json(p)
        c, b, f = d.get("counts", {}), d.get("baseline", {}), d.get("finetuned", {})
        sig = (c.get("concepts_total"), c.get("train"), c.get("dev"),
               int(b.get("n_dev_used", -1)), int(b.get("corpus_size", -1)))
        sigs[name] = sig
        rows.append((label, name, run, p, c, b, f, d.get("lr_schedule", {})))

    print("\nDev-set identity (concepts_total / train / dev / n_dev_used / corpus_size):")
    expect = (133621, 118334, 15287, 15287, 133621)
    for name, sig in sigs.items():
        print(f"  {name:<16} {' / '.join(f'{x:,}' for x in sig)}  "
              f"{'MATCH' if sig == expect else 'MISMATCH'}")
    print("  OVERALL:", "MATCH" if sigs and all(s == expect for s in sigs.values())
          else "MISMATCH -- main-benchmark deltas are NOT valid")

    print("\nTraining counts:")
    for label, name, run, p, c, b, f, lr in rows:
        e, ds = c.get("extra_train") or {}, c.get("docsonly") or {}
        steps = (lr.get("base_loader_batches_per_epoch", 0) or 0) * 2
        line = f"  {name:<16} fit_records={c.get('fit_records')} steps={steps}"
        if e:
            line += (f" | [extra] in={e.get('extra_in')} merged={e.get('merged_into_train')} "
                     f"new={e.get('new_train_only')} "
                     f"dropped={e.get('drop_dev_id', 0) + e.get('drop_dev_module', 0)}")
        if ds:
            line += " | [docsonly] " + " ".join(f"{k}={v}" for k, v in ds.items())
        print(line)
        if not p.startswith("checkpoints/"):
            print(f"  {'':<16} (metrics from archive: {p})")

    by = {r[0]: r for r in rows}
    stock = next((r[5] for r in rows if r[5]), {})
    print("\nMain benchmark, fine-tuned (stock row = the shared baseline block):")
    print(f"  {'model':<16}{'R@1':>8}{'R@5':>8}{'R@10':>8}{'MRR@10':>8}"
          f"{'dR@1 vs Arm1':>14}{'dR@1 vs Frenzy':>16}")
    if stock:
        print(f"  {'stock':<16}{stock.get('recall@1', 0):>8.4f}{stock.get('recall@5', 0):>8.4f}"
              f"{stock.get('recall@10', 0):>8.4f}{stock.get('mrr@10', 0):>8.4f}")
    a1r1 = by.get("docs2_arm1", [None] * 7)[6] or {}
    pr1 = by.get("paper", [None] * 7)[6] or {}
    for label, name, run, p, c, b, f, lr in rows:
        d1 = (f"{f['recall@1'] - a1r1['recall@1']:+.4f}" if a1r1 and f else "")
        d2 = (f"{f['recall@1'] - pr1['recall@1']:+.4f}" if pr1 and f else "")
        print(f"  {name:<16}{f.get('recall@1', 0):>8.4f}{f.get('recall@5', 0):>8.4f}"
              f"{f.get('recall@10', 0):>8.4f}{f.get('mrr@10', 0):>8.4f}{d1:>14}{d2:>16}")


def ranks_by_config(blob):
    return {k: {q["id"]: q["rank"] for q in v.get("per_query", [])}
            for k, v in blob.get("configs", {}).items()}


def section_meld(results_dir, ref_dirs):
    hr("C. MELD SOURCES AND RESCORE REPRODUCIBILITY")
    fresh = MC.load_results(results_dir) if os.path.isdir(results_dir) else {}
    refs = {}
    for d in ref_dirs:
        if os.path.isdir(d):
            for lbl, blob in MC.load_results(d).items():
                refs.setdefault(lbl, (blob, d))
    if "a1" not in refs and "docstrings" in refs:   # Dec 1 scored A1 under this label
        refs["a1"] = refs["docstrings"]

    res, all_identical, rescored, archived = {}, True, [], []
    for label, run, name in MODELS:
        if label in fresh:
            res[label] = fresh[label]
            if label in NEW:
                print(f"  {name:<16} scored now (new model)")
                continue
            rescored.append(name)
            if label not in refs:
                print(f"  {name:<16} rescored; NO archived JSON to compare against")
                continue
            ref, src = refs[label]
            a, b = ranks_by_config(fresh[label]), ranks_by_config(ref)
            common = sorted(set(a) & set(b))
            bad = {k: sum(1 for i in a[k] if b[k].get(i) != a[k][i]) for k in common}
            nq = len(a[PRIMARY]) if PRIMARY in a else 0
            same = all(v == 0 for v in bad.values()) and common
            all_identical &= bool(same)
            print(f"  {name:<16} rescored; vs {src}: "
                  + (f"ranks IDENTICAL on {len(common)}/{len(a)} configs x {nq} queries"
                     if same else f"ranks DIFFER: { {k: v for k, v in bad.items() if v} }"))
        elif label in refs:
            res[label], src = refs[label][0], refs[label][1]
            archived.append(name)
            print(f"  {name:<16} from archive: {src}/")
        else:
            print(f"  {name:<16} not available (not trained, or no checkpoint and no archive)")
    print(f"\n  rescored: {', '.join(rescored) or 'none'} | from archive: "
          f"{', '.join(archived) or 'none'} | ranks identical to archive: "
          f"{'yes' if all_identical else 'NO -- read the lines above'}")

    for cfg, title in ((PRIMARY, "D. MELD, WRAPPED (primary)"), (UNWRAPPED, "D'. MELD, UNWRAPPED")):
        hr(f"{title}: {cfg}   (R@k in %, n = 270; lower mean rank is better)")
        print(f"  {'model':<16}{'R@1':>7}{'R@5':>7}{'R@10':>7}{'MRR':>8}{'mean rank':>11}{'n':>5}")
        for label, run, name in MODELS:
            blk = MC.get_block(res[label], cfg) if label in res else None
            if not blk:
                continue
            print(f"  {name:<16}{100 * blk['recall@1']:>7.1f}{100 * blk['recall@5']:>7.1f}"
                  f"{100 * blk['recall@10']:>7.1f}{blk['mrr']:>8.4f}{blk['mean_rank']:>11.2f}"
                  f"{blk['n_queries']:>5}")

    hr("E. MELD PAIRED TESTS (meld_compare.py's McNemar exact + paired bootstrap, 10k reps, seed 42)")
    print("  'gained' = queries only the first model gets at rank 1; 'lost' = only the second.")
    print("  dR@1 and d mean rank are first minus second (negative mean rank = first ranks gold higher).\n")
    for cfg in (PRIMARY, UNWRAPPED):
        print(f"  config {cfg}")
        for t, b in PAIRS:
            if cfg == UNWRAPPED and (t, b) != ("docsonly", "docs2_arm1"):
                continue
            if t not in res or b not in res:
                continue
            al = MC.aligned(MC.get_block(res[b], cfg), MC.get_block(res[t], cfg))
            if not al:
                print(f"    {NAME[t]} vs {NAME[b]}: no per-query data")
                continue
            hb, ht = al["hits_a"], al["hits_b"]
            gained = sum(1 for i in range(len(hb)) if ht[i] and not hb[i])
            lost = sum(1 for i in range(len(hb)) if hb[i] and not ht[i])
            p = MC.mcnemar_exact(lost, gained)
            mean = lambda xs: sum(xs) / len(xs)
            d, lo, hi = MC.bootstrap_ci(hb, ht, mean, reps=10000, seed=42)
            rd, rlo, rhi = MC.bootstrap_ci(al["ranks_a"], al["ranks_b"], mean, reps=10000, seed=42)
            print(f"    {NAME[t] + ' vs ' + NAME[b]:<32} gained {gained:>3} / lost {lost:>3}  "
                  f"McNemar p={p:.4f}  dR@1 {100 * d:+.2f} [{100 * lo:+.2f}, {100 * hi:+.2f}]  "
                  f"d mean rank {rd:+.2f} [{rlo:+.2f}, {rhi:+.2f}]  n={len(hb)}")
        print()


def section_docstring(new_json, arm1_jsons):
    hr("F. DOCSTRING EVAL R@1 (docstring query / base-style control), 1,497 held-out A1 records")

    def show(path, keep=None):
        for model, blk in load_json(path).get("results", {}).items():
            run = os.path.basename(model.rstrip("/"))
            if keep and run != keep:
                continue
            dq, bq = blk.get("docstring_query", {}), blk.get("base_nl_query", {})
            print(f"  {run:<26} {dq.get('recall@1', float('nan')):.4f} / "
                  f"{bq.get('recall@1', float('nan')):.4f}   n={dq.get('n_queries')}   ({path})")

    arm1 = next((p for p in arm1_jsons if os.path.isfile(p)), None)
    if arm1:
        show(arm1, keep="mv3_qwen8b_docs2_ep2")
    else:
        print("  Arm 1: no archived docstring_eval_docs2.json found")
    if os.path.isfile(new_json):
        show(new_json)
    else:
        print(f"  MISSING {new_json} -- the docstring eval for the new model(s) has not run")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--meld_results", default="results/meld_docsonly")
    ap.add_argument("--meld_ref", nargs="+",
                    default=["results/meld", f"{ARCH}/MathlibDocs2/meld",
                             f"{ARCH}/MathLibDocstrings/meld"])
    ap.add_argument("--docstring_new", default="docstring_eval_docsonly.json")
    ap.add_argument("--docstring_arm1", nargs="+",
                    default=["docstring_eval_docs2.json", f"{ARCH}/MathlibDocs2/docstring_eval_docs2.json"])
    args = ap.parse_args()
    section_main()
    section_meld(args.meld_results, args.meld_ref)
    section_docstring(args.docstring_new, args.docstring_arm1)


if __name__ == "__main__":
    main()
