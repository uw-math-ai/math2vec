#!/usr/bin/env python3
"""Mix the easy-negative anchors with positives from FineLeanCorpus.

Output (v3 concept JSONL, shuffled), by default 5000 rows:
  * the 500 anchors of easy_negatives_v3.v3.jsonl, each with its one easy negative
  * 4500 FineLeanCorpus problems as plain positives (statement <-> Lean)

The positives follow the anchors' difficulty distribution exactly, exclude every
problem the easy negatives were built from, and get the same text cleaning.

    python finetune/build_easy_negative_mix.py          # login node (needs the dataset)
"""
from __future__ import annotations

import argparse
import json
import random
import re
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent


def clean_lean(code: str) -> str:
    """Same cleaning as convert_to_v3_extra.py, so positives and anchors look alike."""
    lines = [l for l in code.splitlines() if not l.strip().startswith("import ")]
    return re.sub(r"\s*:=\s*by\s+sorry\s*$", "", "\n".join(lines).strip()).strip()


def key(text: str) -> str:
    return " ".join(text.split()).casefold()


def level(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return int(number) if number.is_integer() else None


def quotas(counts: Counter, total: int) -> dict:
    """Split `total` in proportion to `counts` (largest remainder, so it sums exactly)."""
    n = sum(counts.values())
    out = {d: total * c // n for d, c in counts.items()}
    by_remainder = sorted(counts, key=lambda d: (-(total * counts[d] % n), d))
    for d in by_remainder[: total - sum(out.values())]:
        out[d] += 1
    return out


def load_corpus(source: str | None):
    if source:
        with open(source, encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]
    from datasets import load_dataset

    return load_dataset("m-a-p/FineLeanCorpus", split="train").select_columns(
        ["id", "statement", "lean_code", "difficulty"])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--negatives", default=str(HERE / "easy_negatives_v3.v3.jsonl"))
    ap.add_argument("--negatives_meta", default=str(HERE / "easy_negatives_v3.json"))
    ap.add_argument("--source", default=None,
                    help="local FineLeanCorpus JSONL; default downloads/loads m-a-p/FineLeanCorpus")
    ap.add_argument("--n_positives", type=int, default=4500)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", default=str(HERE / "data" / "easy_neg_mix.v3.jsonl"))
    args = ap.parse_args()

    meta = json.loads(Path(args.negatives_meta).read_text(encoding="utf-8"))
    with open(args.negatives, encoding="utf-8") as f:
        anchors = [r for r in map(json.loads, f) if r["hard_negatives"]["nl"]]
    difficulty = {f"medium_{r['id']}": level(r["difficulty"]) for r in meta}
    counts = Counter(difficulty[a["concept_id"]] for a in anchors)
    want = quotas(counts, args.n_positives)

    # Every problem that appears in the easy negatives, as anchor or as donor.
    used_ids = {str(r[k]) for r in meta for k in ("id", "donor_id")}
    seen_nl, seen_lean = set(), set()
    for r in meta:
        for nl, lean in ((r["statement"], r["lean_code"]),
                         (r["hard_negative"]["nl"], r["hard_negative"]["lean"])):
            seen_nl.add(key(nl))
            seen_lean.add(key(clean_lean(lean)))

    corpus = load_corpus(args.source)
    order = list(range(len(corpus)))
    rng = random.Random(args.seed)
    rng.shuffle(order)

    need = dict(want)
    positives = []
    for i in order:
        if not any(need.values()):
            break
        row = corpus[i]
        d = level(row.get("difficulty"))
        if not need.get(d):
            continue
        nl = (row.get("statement") or "").strip()
        lean = clean_lean(row.get("lean_code") or "")
        rid = str(row.get("id"))
        if not nl or not lean or rid in used_ids or key(nl) in seen_nl or key(lean) in seen_lean:
            continue
        seen_nl.add(key(nl))
        seen_lean.add(key(lean))
        need[d] -= 1
        positives.append({
            "concept_id": f"flc_{i}_{rid}",
            "views": {"nl_informal": nl, "lean_signature": lean},
            "hard_negatives": {"nl": []},
            "metadata": {"module_name": "FineLeanCorpus", "difficulty": d},
        })
    if any(need.values()):
        raise SystemExit(f"not enough FineLeanCorpus rows; still short by difficulty: {need}")

    rows = anchors + positives
    rng.shuffle(rows)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    tmp.replace(out)

    print(f"{'difficulty':>10} {'anchors':>8} {'positives':>10}")
    for d in sorted(counts):
        print(f"{d:>10} {counts[d]:>8} {want[d]:>10}")
    print(f"Wrote {len(rows)} rows ({len(anchors)} with a negative, {len(positives)} positives) -> {out}")


if __name__ == "__main__":
    main()
