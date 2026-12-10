#!/usr/bin/env python3
"""Find fine-tuned embedding checkpoints on Tillicum and pick the one to train next.

Login-node safe: standard library only, reads small JSON files, never loads a model.

    python3 -I bench_mv3/find_best_model.py                         # scan /gpfs/scrubbed/math-ai
    python3 -I bench_mv3/find_best_model.py --roots /gpfs/scrubbed/math-ai /gpfs/scrubbed/$USER
    python3 -I bench_mv3/find_best_model.py --prefer ''             # rank by MELD only, no preferred run

What it does
  1. Walks every root (no symlinks, --max_depth levels) and lists each finished
     SentenceTransformer directory: config.json + modules.json + complete weights.
     Trainer step checkpoints (checkpoint-N, ckpt_*) are skipped unless --include_step_ckpts.
  2. Reads each model's metrics.json (written by train_qwen_mnrl_multiview_v3_tg.py):
     dev R@1 / MRR, base model, EXTRA file, epochs.
  3. Reads every MELD result JSON it finds (meld_eval.py output: a dict with
     "configs" and "model_path", usually under results/meld/) and attaches the
     PRIMARY config's R@1 (wrap=instruct|corpus=full|direction=fwd) to the model it scored.
  4. Picks the model:
       - the newest complete directory whose name matches --prefer (default: the
         Docs+Defs run, mv3_qwen8b_docs2_ep2, the best MELD model so far), else
       - (with --prefer '' or --fallback_meld) the highest MELD R@1, else
       - nothing: prints the table and exits 2 so you can pass --pick PATH.
  5. Writes the chosen absolute path to --out (default bench_mv3/best_model.txt),
     which train_intermediate_docsdefs.slurm reads.

Dev R@1 is printed for reference only: it is not comparable across runs with
different dev splits (FrenzyMath-split vs MathlibViews-split trainers).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

PRIMARY_MELD = "wrap=instruct|corpus=full|direction=fwd"
DEFAULT_ROOTS = ["/gpfs/scrubbed/math-ai"]
# MathlibDocs2 Arm 1 = "Docs+Defs", or its rebuild. Anchored so that continue-trained
# outputs such as mv3_qwen8b_docs2_ep2_intmix_<jobid> are never picked as the start model.
DEFAULT_PREFER = r"^mv3_qwen8b_docs2_ep2(_rebuild)?$"
SKIP_DIRS = {".git", "hf_cache", "conda-envs", "envs", "__pycache__", "_src", "tmp",
             "node_modules", "datasets", "hub", "wandb", ".cache"}
STEP_CKPT = re.compile(r"^(checkpoint-\d+|ckpt_.*|.*_ckpt)$")
MAX_JSON_BYTES = 20 * 1024 * 1024


def load_json(path: Path):
    try:
        if path.stat().st_size > MAX_JSON_BYTES:
            return None
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def weights_status(d: Path, names: set[str]) -> str | None:
    """'ok', 'incomplete' or None (no weights at all)."""
    for index in ("model.safetensors.index.json", "pytorch_model.bin.index.json"):
        if index in names:
            idx = load_json(d / index) or {}
            shards = set((idx.get("weight_map") or {}).values())
            if not shards:
                return "incomplete"
            return "ok" if all((d / s).is_file() and (d / s).stat().st_size > 0
                               for s in shards) else "incomplete"
    for single in ("model.safetensors", "pytorch_model.bin"):
        if single in names:
            return "ok" if (d / single).stat().st_size > 0 else "incomplete"
    return None


def dir_size_gb(d: Path) -> float:
    total = 0
    try:
        for e in os.scandir(d):
            if e.is_file(follow_symlinks=False):
                total += e.stat(follow_symlinks=False).st_size
    except OSError:
        pass
    return total / 1e9


def walk(roots, max_depth, include_steps, verbose):
    """Yield ('model', path, names) and ('meld', path) entries."""
    stack = [(Path(r), 0) for r in roots]
    while stack:
        d, depth = stack.pop()
        try:
            entries = list(os.scandir(d))
        except (PermissionError, FileNotFoundError, NotADirectoryError) as e:
            if verbose:
                print(f"[skip] {d}: {type(e).__name__}", file=sys.stderr)
            continue
        names = {e.name for e in entries if e.is_file(follow_symlinks=False)}
        if "config.json" in names and "modules.json" in names:
            yield ("model", d, names)
            continue                     # do not descend into a model directory
        in_meld = "meld" in str(d).lower()
        for e in entries:
            if e.is_file(follow_symlinks=False) and e.name.endswith(".json") and in_meld:
                yield ("meld", Path(e.path), None)
        if depth >= max_depth:
            continue
        for e in entries:
            if not e.is_dir(follow_symlinks=False) or e.name in SKIP_DIRS:
                continue
            if not include_steps and STEP_CKPT.match(e.name):
                continue
            stack.append((Path(e.path), depth + 1))


def describe(d: Path, names: set[str]) -> dict:
    info = {"path": str(d.resolve()), "name": d.name, "weights": weights_status(d, names),
            "mtime": d.stat().st_mtime, "size_gb": dir_size_gb(d),
            "dev_r1": None, "dev_mrr": None, "base": None, "extra": None, "epochs": None,
            "train_extra_only": None, "meld_r1": None, "meld_mrr": None, "meld_src": None}
    m = load_json(d / "metrics.json") if "metrics.json" in names else None
    if isinstance(m, dict):
        ft = m.get("finetuned") or {}
        info["dev_r1"] = ft.get("recall@1")
        k = ft.get("k")
        info["dev_mrr"] = ft.get(f"mrr@{k}") if k else None
        cfg = m.get("config") or {}
        info["base"] = cfg.get("model_name")
        info["extra"] = os.path.basename(cfg.get("extra_train_jsonl") or "") or None
        info["epochs"] = cfg.get("epochs")
        info["train_extra_only"] = cfg.get("train_extra_only")
    return info


def read_meld(path: Path):
    r = load_json(path)
    if not isinstance(r, dict) or "configs" not in r or "model_path" not in r:
        return None
    blk = (r.get("configs") or {}).get(PRIMARY_MELD)
    if not isinstance(blk, dict) or "recall@1" not in blk:
        return None
    return {"model_path": r["model_path"], "label": r.get("model_label"),
            "r1": blk["recall@1"], "mrr": blk.get("mrr"), "src": str(path),
            "mtime": path.stat().st_mtime}


def fmt(x, pct=False):
    if x is None:
        return "-"
    return f"{100 * x:.1f}" if pct else f"{x:.4f}"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--roots", nargs="+", default=DEFAULT_ROOTS,
                    help="directories to scan (default: %(default)s)")
    ap.add_argument("--max_depth", type=int, default=7)
    ap.add_argument("--prefer", default=DEFAULT_PREFER,
                    help="regex on the directory name to pick if present ('' = rank by MELD)")
    ap.add_argument("--fallback_meld", action="store_true",
                    help="if nothing matches --prefer, take the highest MELD R@1 instead of stopping")
    ap.add_argument("--pick", default=None, help="skip selection and use this path")
    ap.add_argument("--include_step_ckpts", action="store_true")
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent / "best_model.txt"))
    ap.add_argument("--json", default=None, help="also write the full table as JSON here")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    roots = [r for r in args.roots if os.path.isdir(r)]
    for r in set(args.roots) - set(roots):
        print(f"[warn] root not found: {r}", file=sys.stderr)
    if not roots and not args.pick:
        print("No scan root exists. Pass --roots, e.g. --roots /gpfs/scrubbed/$USER", file=sys.stderr)
        return 1

    t0 = time.time()
    models, melds = [], []
    for kind, p, names in walk(roots, args.max_depth, args.include_step_ckpts, args.verbose):
        if kind == "model":
            models.append(describe(p, names))
        else:
            r = read_meld(p)
            if r:
                melds.append(r)

    # Attach the newest MELD result to each model it scored (matched on resolved path,
    # then on the directory name, since results often record a relative path).
    by_path = {m["path"]: m for m in models}
    by_name: dict[str, list] = {}
    for m in models:
        by_name.setdefault(m["name"], []).append(m)
    for r in sorted(melds, key=lambda r: r["mtime"]):
        mp = r["model_path"]
        target = None
        if os.path.isabs(mp):
            target = by_path.get(os.path.realpath(mp))
        if target is None:
            cands = by_name.get(os.path.basename(mp.rstrip("/")), [])
            target = cands[0] if len(cands) == 1 else None
        if target is not None:
            target.update(meld_r1=r["r1"], meld_mrr=r["mrr"], meld_src=r["src"])

    models.sort(key=lambda m: (m["meld_r1"] is not None, m["meld_r1"] or 0,
                               m["dev_r1"] or 0), reverse=True)

    print(f"Scanned {', '.join(roots)} in {time.time() - t0:.0f}s: "
          f"{len(models)} model dirs, {len(melds)} MELD result files\n")
    hdr = f"{'MELD R@1':>8} {'MELD MRR':>8} {'dev R@1':>7} {'GB':>5} {'wts':>4}  {'modified':<10}  path  [base | extra]"
    print(hdr)
    print("-" * len(hdr))
    for m in models:
        print(f"{fmt(m['meld_r1'], True):>8} {fmt(m['meld_mrr']):>8} {fmt(m['dev_r1']):>7} "
              f"{m['size_gb']:>5.1f} {('ok' if m['weights'] == 'ok' else 'BAD'):>4}  "
              f"{time.strftime('%Y-%m-%d', time.localtime(m['mtime']))}  {m['path']}  "
              f"[{m['base'] or '?'} | {m['extra'] or '-'}]")
    unscored = [m for m in models if m["meld_r1"] is None and m["weights"] == "ok"]
    if unscored:
        print(f"\n{len(unscored)} complete model(s) have no MELD result. To score them, pass to meld_eval.py:")
        print("  --models " + " ".join(f"{m['name']}={m['path']}" for m in unscored[:12]))

    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(models, fh, indent=2)

    chosen, why = None, None
    if args.pick:
        chosen, why = os.path.realpath(args.pick), "--pick"
    else:
        ok = [m for m in models if m["weights"] == "ok"]
        if args.prefer:
            pref = [m for m in ok if re.search(args.prefer, m["name"])]
            if pref:
                # The original run beats a rebuild; among equals take the newest.
                best = max(pref, key=lambda m: (not m["name"].endswith("_rebuild"), m["mtime"]))
                chosen, why = best["path"], f"name matches --prefer '{args.prefer}'"
                if len(pref) > 1:
                    print(f"\n[note] {len(pref)} dirs match --prefer; took the original over a rebuild, then the newest. Others:")
                    for m in pref:
                        if m is not best:
                            print(f"         {m['path']}")
            else:
                bad = [m for m in models if re.search(args.prefer, m["name"])]
                if bad:
                    print(f"\n[warn] {len(bad)} dir(s) match --prefer but have incomplete weights: "
                          + ", ".join(m["path"] for m in bad))
                print(f"\n[warn] no complete model matches --prefer '{args.prefer}'.")
        if chosen is None and (not args.prefer or args.fallback_meld):
            scored = [m for m in ok if m["meld_r1"] is not None]
            if scored:
                chosen, why = scored[0]["path"], f"highest MELD R@1 ({fmt(scored[0]['meld_r1'], True)})"

    if chosen is None:
        print("\nNo model selected. Re-run with --roots pointing at the checkpoints, or --pick PATH.\n"
              "If Docs+Defs is gone from scratch, rebuild it: see bench_mv3/README.md "
              "('Docs+Defs on the intermediate negatives').", file=sys.stderr)
        return 2

    Path(args.out).write_text(chosen + "\n", encoding="utf-8")
    print(f"\nSelected ({why}):\n  {chosen}\nWrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
