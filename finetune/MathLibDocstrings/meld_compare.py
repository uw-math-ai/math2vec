#!/usr/bin/env python3
"""Compare MELD results across models, with a paired test on the arms that matter.

Reads the JSON files meld_eval.py wrote and prints:

  1. The comparison table (Markdown with --markdown): control, the base-only
     arm, the +MathLibDocstrings arm, and the delta between the two arms.
  2. A protocol check -- all 8 configs for the control model against the
     published stock-Qwen numbers (R@1 17.0, R@5 47.8, mean rank 16.1), so we
     can see which protocol the paper most likely used. Our numbers are not
     expected to match exactly; the point is which config comes closest.
  3. A PAIRED test of the base-only arm vs the +MathLibDocstrings arm, which is
     possible because both were scored on the same 270 queries and meld_eval.py
     saved per-query ranks:
       - McNemar (exact binomial) on the R@1 hits
       - bootstrap 95% CI on the R@1 difference and the mean-rank difference
     With 270 queries a single R@1 point is ~2.7 queries, so the CI is what
     decides whether a delta means anything.

CPU-only, standard library only. Run it on the login node.

    python meld_compare.py --results results/meld --markdown
"""
import argparse
import glob
import json
import math
import os
import random
import statistics

# Published stock Qwen3-Embedding-8B numbers for MELD, quoted for reference.
# NOT recomputed by us and NOT from this repo -- no MELD result is stored here.
PUBLISHED_STOCK = {"recall@1": 0.170, "recall@5": 0.478, "mean_rank": 16.1}

PRIMARY_KEY = "wrap=instruct|corpus=full|direction=fwd"


def load_results(results_dir):
    out = {}
    for path in sorted(glob.glob(os.path.join(results_dir, "*.json"))):
        with open(path, encoding="utf-8") as fh:
            blob = json.load(fh)
        label = blob.get("model_label") or os.path.splitext(os.path.basename(path))[0]
        out[label] = blob
    return out


def get_block(blob, key):
    cfgs = blob.get("configs", {})
    if key in cfgs:
        return cfgs[key]
    return None


def fmt(x, nd=4):
    return "n/a" if x is None else f"{x:.{nd}f}"


def pct(x):
    return "n/a" if x is None else f"{100*x:.1f}"


def mcnemar_exact(b, c):
    """Two-sided exact McNemar. b, c are the discordant counts.

    b = control hit / treatment miss, c = control miss / treatment hit.
    Under H0 each discordant query is a fair coin, so the count is
    Binomial(b+c, 0.5).
    """
    n = b + c
    if n == 0:
        return 1.0
    lo = min(b, c)
    tail = sum(math.comb(n, i) for i in range(lo + 1)) / (2 ** n)
    return min(1.0, 2 * tail)


def bootstrap_ci(values_a, values_b, stat, reps=10000, seed=42, alpha=0.05):
    """Paired bootstrap CI for stat(b) - stat(a), resampling queries together."""
    rng = random.Random(seed)
    n = len(values_a)
    if n == 0:
        return (None, None, None)
    point = stat(values_b) - stat(values_a)
    diffs = []
    for _ in range(reps):
        idx = [rng.randrange(n) for _ in range(n)]
        sa = stat([values_a[i] for i in idx])
        sb = stat([values_b[i] for i in idx])
        diffs.append(sb - sa)
    diffs.sort()
    lo = diffs[int((alpha / 2) * reps)]
    hi = diffs[min(reps - 1, int((1 - alpha / 2) * reps))]
    return (point, lo, hi)


def aligned(block_a, block_b):
    """Line up two models' per-query results by MELD pair id."""
    if not block_a or not block_b:
        return None
    a = {q["id"]: q for q in block_a.get("per_query", [])}
    b = {q["id"]: q for q in block_b.get("per_query", [])}
    ids = sorted(set(a) & set(b))
    if not ids:
        return None
    return {
        "ids": ids,
        "hits_a": [1 if a[i]["hit@1"] else 0 for i in ids],
        "hits_b": [1 if b[i]["hit@1"] else 0 for i in ids],
        "ranks_a": [float(a[i]["rank"]) for i in ids],
        "ranks_b": [float(b[i]["rank"]) for i in ids],
        "n_a_only": len(set(a) - set(b)),
        "n_b_only": len(set(b) - set(a)),
    }


def print_table(rows, markdown):
    head = ["model", "R@1", "R@5", "R@10", "MRR", "mean rank", "n"]
    if markdown:
        print("| " + " | ".join(head) + " |")
        print("|" + "|".join(["---"] * len(head)) + "|")
        for r in rows:
            print("| " + " | ".join(r) + " |")
    else:
        widths = [max(len(head[i]), max((len(r[i]) for r in rows), default=0))
                  for i in range(len(head))]
        line = "  ".join(h.ljust(widths[i]) for i, h in enumerate(head))
        print(line)
        print("-" * len(line))
        for r in rows:
            print("  ".join(r[i].ljust(widths[i]) for i in range(len(head))))


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--results", default="results/meld")
    ap.add_argument("--config", default=PRIMARY_KEY,
                    help="which config block to tabulate")
    ap.add_argument("--control", default="stock_qwen8b",
                    help="label of the stock/control model")
    ap.add_argument("--original", default="paper",
                    help="label of the base-only (FrenzyMath-only) arm")
    ap.add_argument("--treatment", default="docstrings",
                    help="label of the +MathLibDocstrings arm")
    ap.add_argument("--reps", type=int, default=10000)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--markdown", action="store_true")
    args = ap.parse_args()

    res = load_results(args.results)
    if not res:
        raise SystemExit(f"No result JSON found in {args.results}")

    print(f"MELD comparison  (config: {args.config})")
    print(f"results dir: {os.path.abspath(args.results)}")
    print(f"models found: {', '.join(sorted(res))}\n")

    # ---- 1. the table -----------------------------------------------------
    display = [
        (args.control, "stock Qwen3-Embedding-8B (control)"),
        (args.original, "FT: FrenzyMath only (base-only arm)"),
        (args.treatment, "FT: FrenzyMath + MathLibDocstrings"),
    ]
    extras = [l for l in sorted(res) if l not in {d[0] for d in display}]
    display += [(l, l) for l in extras]

    rows, blocks = [], {}
    for label, pretty in display:
        blob = res.get(label)
        if not blob:
            rows.append([f"{pretty} *(not scored)*", "-", "-", "-", "-", "-", "-"])
            continue
        blk = get_block(blob, args.config)
        if not blk:
            rows.append([f"{pretty} *(config missing)*", "-", "-", "-", "-", "-", "-"])
            continue
        blocks[label] = blk
        rows.append([
            pretty,
            pct(blk.get("recall@1")),
            pct(blk.get("recall@5")),
            pct(blk.get("recall@10")),
            fmt(blk.get("mrr")),
            fmt(blk.get("mean_rank"), 2),
            str(blk.get("n_queries", "-")),
        ])

    # delta row
    if args.original in blocks and args.treatment in blocks:
        o, t = blocks[args.original], blocks[args.treatment]
        rows.append([
            "**+MathLibDocstrings minus base-only**",
            f"{100*(t['recall@1']-o['recall@1']):+.1f}",
            f"{100*(t['recall@5']-o['recall@5']):+.1f}",
            f"{100*(t['recall@10']-o['recall@10']):+.1f}",
            f"{t['mrr']-o['mrr']:+.4f}",
            f"{t['mean_rank']-o['mean_rank']:+.2f}",
            "",
        ])

    rows.append([
        "_published stock Qwen (reference, not ours)_",
        pct(PUBLISHED_STOCK["recall@1"]),
        pct(PUBLISHED_STOCK["recall@5"]),
        "-",
        "-",
        f"{PUBLISHED_STOCK['mean_rank']:.2f}",
        "-",
    ])

    print("R@k in percent. Higher R@k/MRR is better; LOWER mean rank is better.\n")
    print_table(rows, args.markdown)

    # ---- 2. protocol check ------------------------------------------------
    ctrl = res.get(args.control)
    print("\n" + "=" * 72)
    print("PROTOCOL CHECK -- which config best reproduces the published stock numbers?")
    print("=" * 72)
    if not ctrl:
        print(f"Control model '{args.control}' was not scored, so no check is possible.")
    else:
        print(f"published: R@1 {pct(PUBLISHED_STOCK['recall@1'])}  "
              f"R@5 {pct(PUBLISHED_STOCK['recall@5'])}  "
              f"mean rank {PUBLISHED_STOCK['mean_rank']:.2f}\n")
        scored = []
        for key, blk in ctrl.get("configs", {}).items():
            # distance in R@1/R@5 points plus a scaled mean-rank term
            d = (abs(blk["recall@1"] - PUBLISHED_STOCK["recall@1"]) * 100
                 + abs(blk["recall@5"] - PUBLISHED_STOCK["recall@5"]) * 100
                 + abs(blk["mean_rank"] - PUBLISHED_STOCK["mean_rank"]) / 2)
            scored.append((d, key, blk))
        scored.sort(key=lambda x: x[0])
        for i, (d, key, blk) in enumerate(scored):
            mark = "  <-- closest" if i == 0 else ""
            print(f"  {key:<46} R@1 {pct(blk['recall@1']):>5}  "
                  f"R@5 {pct(blk['recall@5']):>5}  "
                  f"mean rank {blk['mean_rank']:>7.2f}  "
                  f"corpus {blk['corpus_size']:>4}  dist {d:6.1f}{mark}")
        print("\nA large distance for every config means the published protocol differs")
        print("from all eight (different corpus, instruction, or model revision).")
        print("The comparison between OUR three models stays valid either way --")
        print("they were all scored identically.")

    # ---- 3. paired test ---------------------------------------------------
    print("\n" + "=" * 72)
    print(f"PAIRED TEST -- '{args.treatment}' vs '{args.original}' on the same queries")
    print("=" * 72)
    al = aligned(blocks.get(args.original), blocks.get(args.treatment))
    if not al:
        print("Per-query results for both arms are not available, so no paired test")
        print("can be run. Score both arms with meld_eval.py to enable it.")
        if args.original in blocks and args.treatment in blocks:
            o, t = blocks[args.original], blocks[args.treatment]
            n = o["n_queries"]
            pa, pb = o["recall@1"], t["recall@1"]
            se = math.sqrt(pa * (1 - pa) / n + pb * (1 - pb) / max(1, t["n_queries"]))
            d = pb - pa
            print(f"\nUnpaired fallback: R@1 diff {100*d:+.1f} pts, "
                  f"approx 95% CI [{100*(d-1.96*se):+.1f}, {100*(d+1.96*se):+.1f}] pts")
            print("(unpaired is wider than it needs to be -- it ignores that both arms")
            print(" answered the same questions)")
    else:
        ha, hb = al["hits_a"], al["hits_b"]
        n = len(ha)
        if al["n_a_only"] or al["n_b_only"]:
            print(f"NOTE: {al['n_a_only']} queries only in '{args.original}', "
                  f"{al['n_b_only']} only in '{args.treatment}'; using the "
                  f"{n} they share.\n")
        both = sum(1 for i in range(n) if ha[i] and hb[i])
        b = sum(1 for i in range(n) if ha[i] and not hb[i])
        c = sum(1 for i in range(n) if not ha[i] and hb[i])
        neither = n - both - b - c

        print(f"n = {n} shared queries\n")
        print(f"  both hit @1            {both:>4}")
        print(f"  only {args.original:<18} {b:>4}   (lost by adding MathLibDocstrings)")
        print(f"  only {args.treatment:<18} {c:>4}   (gained by adding MathLibDocstrings)")
        print(f"  neither                {neither:>4}")

        p = mcnemar_exact(b, c)
        print(f"\n  McNemar exact (two-sided) on {b + c} discordant queries: p = {p:.4f}")
        if p < 0.05:
            print(f"  -> the R@1 difference is statistically significant at 0.05")
        else:
            print(f"  -> NOT significant at 0.05: with {b + c} discordant queries this")
            print(f"     split is within coin-flip range. Do not call it an effect.")

        mean = lambda xs: sum(xs) / len(xs)
        pt, lo, hi = bootstrap_ci(ha, hb, mean, reps=args.reps, seed=args.seed)
        print(f"\n  R@1 difference (+MathLibDocstrings minus base-only):")
        print(f"    point  {100*pt:+.2f} pts")
        print(f"    95% CI [{100*lo:+.2f}, {100*hi:+.2f}] pts  "
              f"({args.reps} paired bootstrap reps, seed {args.seed})")
        if lo <= 0 <= hi:
            print(f"    -> the interval contains 0: consistent with no real change.")
        else:
            print(f"    -> the interval excludes 0: a real "
                  f"{'improvement' if pt > 0 else 'regression'}.")

        rpt, rlo, rhi = bootstrap_ci(al["ranks_a"], al["ranks_b"], mean,
                                     reps=args.reps, seed=args.seed)
        print(f"\n  Mean-rank difference (negative = +MathLibDocstrings ranks gold higher):")
        print(f"    point  {rpt:+.2f}")
        print(f"    95% CI [{rlo:+.2f}, {rhi:+.2f}]")
        if rlo <= 0 <= rhi:
            print(f"    -> contains 0: no reliable change in mean rank.")
        else:
            print(f"    -> excludes 0: a real "
                  f"{'improvement' if rpt < 0 else 'regression'} in mean rank.")

        # per-domain, where the action is
        blk_o, blk_t = blocks[args.original], blocks[args.treatment]
        by_id_o = {q["id"]: q for q in blk_o["per_query"]}
        by_id_t = {q["id"]: q for q in blk_t["per_query"]}
        doms = {}
        for i in al["ids"]:
            d = by_id_o[i].get("domain") or "?"
            doms.setdefault(d, []).append(i)
        print(f"\n  R@1 by domain (base-only -> +MathLibDocstrings):")
        for d in sorted(doms):
            ids = doms[d]
            a1 = sum(1 for i in ids if by_id_o[i]["hit@1"]) / len(ids)
            b1 = sum(1 for i in ids if by_id_t[i]["hit@1"]) / len(ids)
            print(f"    {d:<26} {100*a1:>5.1f} -> {100*b1:>5.1f}  "
                  f"({100*(b1-a1):+5.1f} pts, n={len(ids)})")

    print("\n" + "=" * 72)
    print("Reminder: MELD has 270 queries. One R@1 point = 2.7 queries. Trust the")
    print("CI and the McNemar p, not the headline delta.")


if __name__ == "__main__":
    main()
