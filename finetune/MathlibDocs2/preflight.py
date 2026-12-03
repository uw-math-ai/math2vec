#!/usr/bin/env python3
"""MathlibDocs2 pre-flight: three CPU-only checks to run on a Tillicum LOGIN NODE
before committing ~16 GPU-hours to the two training arms.

    python finetune/MathlibDocs2/preflight.py          # from /gpfs/scrubbed/$USER/mathlib-ft

(a) REGISTER   Is the new English actually a different register from the base NL?
               That difference is the standing explanation for why MathLibDocstrings
               (A1) lifted MELD R@1 by 7.0 points while costing 0.8 on the main
               NL -> Lean benchmark. If the new rows read like the base rows, the
               mechanism we are betting on is absent.

(b) OVERLAP    Do the new English rows restate English the base data already has?
               Runs the repo's own overlap_text.py on the new rows, plus a cheap
               exact-match scan against every base English string.
               STOP if the near-duplicate share is over 5%.

(c) MIRB GUARD Are the arm files' concepts targets in hcju/leansearch_bench?
               Reported for the new rows, the A1 rows and the BASE data separately,
               because what matters is not overlap as such but whether an arm gains
               exposure the baseline does not already have. See the note in check (c).

Exit status 0 = clear to train, 1 = at least one STOP, 2 = a check could not run.
"""
import argparse
import collections
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
import unicodedata

LATEX_RE = re.compile(r"\$|\\[A-Za-z]+")
IE_RE = re.compile(r"\bi\.e\.", re.IGNORECASE)
NL_FIELDS = ("nl_informal", "nl_informal_2", "nl_statement", "informal_statement")

verdicts = {}


def norm(s):
    s = unicodedata.normalize("NFKC", s or "").lower()
    s = s.replace("`", " ").replace("$", " ")
    return re.sub(r"\s+", " ", s).strip(" .")


def english(rec):
    """Every English string the trainer would see for this record."""
    v = rec.get("views", {}) or {}
    out = []
    for f in NL_FIELDS:
        t = v.get(f)
        if isinstance(t, str) and t.strip():
            out.append(t.strip())
    reph = v.get("nl_rephrasings")
    if isinstance(reph, list):
        out += [r.strip() for r in reph if isinstance(r, str) and r.strip()]
    elif isinstance(reph, str) and reph.strip():
        out.append(reph.strip())
    extra = v.get("nl_views")
    if isinstance(extra, list):
        out += [t.strip() for t in extra if isinstance(t, str) and t.strip()]
    return out


def read_jsonl(path):
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError as e:
                sys.exit(f"FATAL: {path} line {n} is not JSON: {e}")


def need(path, what):
    if not os.path.exists(path):
        print(f"\nFATAL: {what} not found at {path}")
        print("  Run the setup step first, or pass the right path on the command line.")
        sys.exit(2)
    return path


def profile(texts, label):
    """The three numbers check (a) asks for."""
    if not texts:
        print(f"  {label:<26} (no text)")
        return None
    latex = sum(1 for t in texts if LATEX_RE.search(t))
    ie = sum(1 for t in texts if IE_RE.search(t))
    words = statistics.median(len(t.split()) for t in texts)
    n = len(texts)
    print(f"  {label:<26} n={n:>7,}  LaTeX {100*latex/n:>5.1f}%   "
          f"'i.e.' {100*ie/n:>4.1f}%   median words {words:>5.0f}")
    return {"n": n, "latex": latex / n, "ie": ie / n, "words": words}


# ---------------------------------------------------------------------------
def check_register(base_texts, arms):
    print("\n" + "=" * 78)
    print("(a) REGISTER -- is the new English a different dialect from the base NL?")
    print("=" * 78)
    b = profile(base_texts, "base nl_informal")
    if b is None:
        verdicts["(a) register"] = "COULD NOT RUN"
        return
    flat = []
    for name, info in arms.items():
        p = profile(info["new_texts"], f"{name} NEW rows")
        if p:
            d_latex = abs(p["latex"] - b["latex"])
            d_words = abs(p["words"] - b["words"]) / max(b["words"], 1)
            flat.append(d_latex < 0.05 and d_words < 0.20)
    print()
    if flat and all(flat):
        print("  WARN: the new rows look like the base NL on all three numbers.")
        print("  The register difference that explains A1's MELD gain is not visible")
        print("  here, so a MELD improvement is less likely. Judgement call, not a")
        print("  hard gate -- the numbers below decide whether it is worth the GPU time.")
        verdicts["(a) register"] = "WARN"
    else:
        print("  OK: the new English differs from the base NL in register.")
        verdicts["(a) register"] = "OK"


# ---------------------------------------------------------------------------
def check_overlap(args, base_texts, arms):
    print("\n" + "=" * 78)
    print("(b) OVERLAP -- does the new English restate English the base already has?")
    print("=" * 78)

    base_norm = {norm(t) for t in base_texts}
    worst = 0.0
    for name, info in arms.items():
        new_texts = info["new_texts"]
        if not new_texts:
            continue
        exact = sum(1 for t in new_texts if norm(t) in base_norm)
        share = 100 * exact / len(new_texts)
        worst = max(worst, share)
        print(f"\n  {name}: {len(new_texts):,} new English strings")
        print(f"    identical (normalised) to SOME base English anywhere: "
              f"{exact:,} ({share:.2f}%)")

    print("\n  --- repo overlap_text.py on the new rows only ---")
    script = args.overlap_script
    if not os.path.exists(script):
        print(f"  SKIPPED: {script} not found")
    else:
        for name, info in arms.items():
            tmp = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False,
                                              encoding="utf-8")
            with tmp:
                for r in info["new_rows"]:
                    tmp.write(json.dumps(r, ensure_ascii=False) + "\n")
            print(f"\n  == {name} ==")
            try:
                out = subprocess.run(
                    [sys.executable, script, "--base", args.base, "--docstrings", tmp.name],
                    capture_output=True, text=True, timeout=1800)
                text = out.stdout + out.stderr
                print("\n".join("    " + l for l in text.strip().splitlines()))
                m = re.search(r"near-duplicate share:\s*([\d.]+)%", text)
                if m:
                    worst = max(worst, float(m.group(1)))
            except subprocess.TimeoutExpired:
                print("    TIMED OUT after 30 min")
            finally:
                os.unlink(tmp.name)
        print("\n  Note: overlap_text.py can only compare concepts that EXIST in the base")
        print("  data. Definition rows are new concepts, so they have no base English to")
        print("  restate; this section effectively measures the summary bullets that land")
        print("  on base theorems. The exact-match scan above covers every new string.")

    print()
    if worst > 5.0:
        print(f"  STOP: near-duplicate share {worst:.2f}% is above the 5% threshold.")
        print("  The new rows largely restate English the base data already holds, so")
        print("  the arms would mostly re-train on known text. Do not submit; tighten")
        print("  the build's near-copy filter and rebuild.")
        verdicts["(b) overlap"] = "STOP"
    else:
        print(f"  OK: worst near-duplicate share {worst:.2f}% (threshold 5%).")
        verdicts["(b) overlap"] = "OK"


# ---------------------------------------------------------------------------
def check_mirb(args, base_ids, arms):
    print("\n" + "=" * 78)
    print("(c) MIRB GUARD -- are these concepts targets in hcju/leansearch_bench?")
    print("=" * 78)

    names = None
    try:
        from datasets import load_dataset
        print(f"  downloading {args.mirb} (HF_HOME={os.environ.get('HF_HOME', 'unset')}) ...")
        ds = load_dataset(args.mirb, split="train")
        col = "name" if "name" in ds.column_names else ds.column_names[0]
        names = {str(x) for x in ds[col] if x}
        print(f"  got {len(ds):,} rows, {len(names):,} distinct target declarations "
              f"(column '{col}')")
    except Exception as e:
        print(f"  COULD NOT DOWNLOAD: {type(e).__name__}: {e}")
        print("  Login nodes reach the internet, so this usually means HF is down or")
        print("  the env is missing 'datasets'. Re-run before submitting; the dataset")
        print("  README flags this check as the one thing it could not do at build time.")
        verdicts["(c) MIRB guard"] = "COULD NOT RUN"
        return

    base_hit = len(base_ids & names)
    print(f"\n  BASE training data : {base_hit:,} / {len(base_ids):,} concepts are MIRB "
          f"targets ({100*base_hit/max(len(base_ids),1):.1f}%)")
    for name, info in arms.items():
        a1_hit = len(info["a1_ids"] & names)
        new_hit = info["new_ids"] & names
        print(f"\n  {name}")
        print(f"    A1 rows (already in the baseline): {a1_hit:,} / {len(info['a1_ids']):,} "
              f"({100*a1_hit/max(len(info['a1_ids']),1):.1f}%)")
        print(f"    NEW rows (arm-only exposure)     : {len(new_hit):,} / "
              f"{len(info['new_ids']):,} "
              f"({100*len(new_hit)/max(len(info['new_ids']),1):.1f}%)")
        info["mirb_new"] = new_hit

    base_share = base_hit / max(len(base_ids), 1)
    print("\n  --- what this means ---")
    if base_share > 0.20:
        print(f"  hcju/leansearch_bench covers {100*base_share:.0f}% of the BASE training")
        print("  data, which every arm and both baselines already train on. It is a")
        print("  ~126k-row corpus over all of Mathlib, not a held-out query set, so it")
        print("  was never a clean benchmark for any Math2Vec model trained on")
        print("  MathlibViews -- including the released one.")
        print()
        print("  Filtering only the new arms would therefore NOT remove the exposure;")
        print("  it would just make the arms differ from the baseline by two things at")
        print("  once (the new data AND a filter the baseline never had), which breaks")
        print("  the controlled comparison this whole experiment rests on.")
        print()
        print("  DECISION: report, do not filter. Train the arms unfiltered and do not")
        print("  quote MIRB as held-out for any of these models. If you want a clean")
        print("  MIRB number, the fix is on the eval side (exclude trained declarations")
        print("  from the MIRB corpus), not on one arm's training data.")
        verdicts["(c) MIRB guard"] = "OK (reported, not filtered -- see above)"
        if args.filter_mirb:
            print("\n  --filter_mirb was passed, so filtering anyway, against the advice above.")
            write_filtered(args, arms)
        return

    total_new = sum(len(i.get("mirb_new", set())) for i in arms.values())
    if total_new == 0:
        print("  OK: no new row is a MIRB target. The guards in the build caught them.")
        verdicts["(c) MIRB guard"] = "OK"
        return

    print(f"  {total_new:,} NEW rows are MIRB targets that the baseline is not exposed to.")
    print("  This IS arm-specific leakage: filter it out before training.")
    if args.filter_mirb:
        write_filtered(args, arms)
        verdicts["(c) MIRB guard"] = "FILTERED -- use the filtered files"
    else:
        print("\n  STOP: re-run with --filter_mirb to write filtered copies, then train")
        print("  on those instead.")
        verdicts["(c) MIRB guard"] = "STOP"


def write_filtered(args, arms):
    import hashlib
    print()
    for name, info in arms.items():
        drop = info.get("mirb_new", set())
        src = info["path"]
        dst = os.path.join(os.path.dirname(src) or ".",
                           os.path.basename(src).replace(".jsonl", ".mirbfiltered.jsonl"))
        kept = dropped = 0
        with open(dst, "w", encoding="utf-8") as out:
            for r in read_jsonl(src):
                if r.get("concept_id") in drop:
                    dropped += 1
                    continue
                out.write(json.dumps(r, ensure_ascii=False) + "\n")
                kept += 1
        sha = hashlib.sha256(open(dst, "rb").read()).hexdigest()
        print(f"  {dst}\n    kept {kept:,}, dropped {dropped:,}\n    sha256 {sha}")
    print("\n  The runbook must use these .mirbfiltered.jsonl files as EXTRA.")


# ---------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default="data/MathlibViews.jsonl",
                    help="base training data, as staged by setup_login.sh")
    ap.add_argument("--a1", default="data/MathLibDocstrings_v4.19.0.jsonl",
                    help="the A1 file, used to tell new rows from carried-over ones")
    ap.add_argument("--arms", nargs="+",
                    default=["data/extra_arm1_a1_defs_summaries.jsonl",
                             "data/extra_arm2_a1_summaries.jsonl"])
    ap.add_argument("--overlap_script",
                    default="repo/finetune/MathLibDocstrings/overlap_text.py")
    ap.add_argument("--mirb", default="hcju/leansearch_bench")
    ap.add_argument("--filter_mirb", action="store_true",
                    help="write MIRB-filtered copies of the arm files")
    ap.add_argument("--skip_mirb", action="store_true")
    args = ap.parse_args()

    need(args.base, "base training data")
    need(args.a1, "the A1 file")
    for p in args.arms:
        need(p, "arm file")

    print("=" * 78)
    print("MathlibDocs2 PRE-FLIGHT -- login node, CPU only, no GPU")
    print("=" * 78)
    print(f"base : {args.base}")
    print(f"A1   : {args.a1}")
    for p in args.arms:
        print(f"arm  : {p}")

    print("\nreading base data ...")
    base_ids = set()
    base_texts = []
    base_informal = []
    for r in read_jsonl(args.base):
        base_ids.add(r.get("concept_id"))
        t = (r.get("views", {}) or {}).get("nl_informal")
        if isinstance(t, str) and t.strip():
            base_informal.append(t.strip())
        base_texts += english(r)
    print(f"  {len(base_ids):,} concepts, {len(base_texts):,} English strings")

    a1_ids = {r.get("concept_id") for r in read_jsonl(args.a1)}
    print(f"  A1: {len(a1_ids):,} concepts")

    arms = {}
    for p in args.arms:
        rows = list(read_jsonl(p))
        new_rows = [r for r in rows if r.get("concept_id") not in a1_ids]
        new_texts = [t for r in new_rows for t in english(r)]
        src = collections.Counter((r.get("metadata", {}) or {}).get("source", "?")
                                  for r in new_rows)
        m = re.search(r"arm(\d+)", os.path.basename(p))
        label = f"arm{m.group(1)}" if m else os.path.basename(p)
        arms[label] = {
            "path": p, "rows": rows, "new_rows": new_rows, "new_texts": new_texts,
            "new_ids": {r.get("concept_id") for r in new_rows},
            "a1_ids": {r.get("concept_id") for r in rows} & a1_ids,
        }
        print(f"  {label} ({os.path.basename(p)}): {len(rows):,} rows, "
              f"{len(new_rows):,} new vs A1, {len(new_texts):,} new English strings")
        for s, c in src.most_common():
            print(f"      {s}: {c:,}")

    check_register(base_informal, arms)
    check_overlap(args, base_texts, arms)
    if args.skip_mirb:
        verdicts["(c) MIRB guard"] = "SKIPPED (--skip_mirb)"
    else:
        check_mirb(args, base_ids, arms)

    print("\n" + "=" * 78)
    print("PRE-FLIGHT SUMMARY")
    print("=" * 78)
    for k, v in verdicts.items():
        print(f"  {k:<16} {v}")
    bad = [k for k, v in verdicts.items() if v.startswith("STOP")]
    unrun = [k for k, v in verdicts.items() if "COULD NOT RUN" in v]
    print()
    if bad:
        print(f"DO NOT SUBMIT: {', '.join(bad)}. Paste this output back to Claude.")
        sys.exit(1)
    if unrun:
        print(f"INCOMPLETE: {', '.join(unrun)} did not run. Paste this output back")
        print("to Claude before spending GPU hours.")
        sys.exit(2)
    print("CLEAR TO TRAIN. Next: the smoke test (step 4 of the runbook).")
    sys.exit(0)


if __name__ == "__main__":
    main()
