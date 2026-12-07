#!/usr/bin/env python3
"""math2vec general benchmark (benchmarking/src/main.py) over several models, one encode per model.

Headline number = exactly what main.py prints: blueprints LaTeX -> Lean, FAISS IP top-1,
"Percent Correct Pairs" (gold = same index), via the repo's own data/encoder/pairing/evaluation code.

Extra columns from the SAME embeddings:
  top1_dedup : correct if the retrieved Lean string equals the gold string (blueprints.json has
               688 duplicate Lean entries, which index matching always scores wrong)
  R@5, R@10, MRR, mean_rank (dedup-aware; rank = 1 + #distinct-text docs scoring above gold)
  each for queries raw (as main.py does) and wrapped "Instruct: ...\nQuery: " (as in training).

  MODELS="stock=Qwen/Qwen3-Embedding-8B ms=checkpoints/..." python <repo>/benchmarking/multisource/eval/general_bench.py
Checkpoint paths are relative to the current directory. Env: BS (batch, default 8), OUT, INSTR, N (smoke-test cap).
On macOS set OMP_NUM_THREADS=1 KMP_DUPLICATE_LIB_OK=TRUE (faiss + torch OpenMP clash segfaults otherwise).
"""
import json, os, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]                      # math2vec repo root
sys.path.insert(0, str(REPO / "benchmarking" / "src"))
import numpy as np
import torch
import data, pairing, evaluation
DEV = "cuda" if torch.cuda.is_available() else "cpu"
from encoder import Encoder
from model import SentenceTransformerModel

INSTR = os.environ.get("INSTR", "Retrieve the corresponding Lean theorem statement for the given informal math description.")
BS = int(os.environ.get("BS", 8))
OUT = Path(os.environ.get("OUT", "results/general_bench")); OUT.mkdir(parents=True, exist_ok=True)

theorems = data.load_corpus(REPO / "dataset" / "blueprints.json")[:int(os.environ.get("N", 10**9))]
latex = [t["LaTeX"] for t in theorems]; lean = [t["Lean"] for t in theorems]
n = len(theorems)
# dedup corpus: map every Lean string to one canonical column
uniq = {}; col = np.array([uniq.setdefault(s, len(uniq)) for s in lean])
first = np.zeros(len(uniq), dtype=int)
for i in range(n - 1, -1, -1): first[col[i]] = i
print(f"{n} pairs, {len(uniq)} distinct Lean strings", flush=True)


def extra(q, d):
    """dedup-aware ranking metrics; q, d L2-normalised float32."""
    du = torch.from_numpy(d[first]).to(DEV)
    gold = torch.from_numpy(col).to(DEV)
    ranks = []
    for s in range(0, n, 1024):
        sim = torch.from_numpy(q[s:s + 1024]).to(DEV) @ du.T
        g = sim.gather(1, gold[s:s + 1024, None])
        ranks.append(1 + (sim > g).sum(1))
    r = torch.cat(ranks).float().cpu().numpy()
    return {"top1_dedup": float((r == 1).mean() * 100), "R@5": float((r <= 5).mean() * 100),
            "R@10": float((r <= 10).mean() * 100), "MRR": float((1 / r).mean()),
            "mean_rank": float(r.mean()), "median_rank": float(np.median(r))}, r


rows = {}
for spec in os.environ["MODELS"].split():
    name, path = spec.split("=", 1)
    local = path.startswith(("checkpoints", "/", ".")) or path.count("/") > 1
    if local and not Path(path).exists():
        print(f"SKIP {name}: {path} not found", flush=True); continue
    t0 = time.time()
    m = SentenceTransformerModel(model_name=path, dtype="bfloat16")
    enc = Encoder(m, batch_size=BS, normalize=True)
    d = enc.encode(lean).astype(np.float32)
    res = {}
    for mode, qs in (("raw", latex), ("instruct", [f"Instruct: {INSTR}\nQuery: {x}" for x in latex])):
        q = enc.encode(qs).astype(np.float32)
        _, idx_pairs = pairing.find_pairs(q, d, normalized=True)
        pct = evaluation.compute_bitext_mining_metrics(idx_pairs, [(i, i) for i in range(n)])["Percent Correct Pairs"]
        ex, ranks = extra(q, d)
        res[mode] = {"main_py_pct_correct": float(pct), **ex}
        np.save(OUT / f"{name}_{mode}_ranks.npy", ranks)
    rows[name] = res
    json.dump({"model": path, "n": n, "results": res}, open(OUT / f"{name}.json", "w"), indent=2)
    print(f"[{name}] {path}  ({time.time() - t0:.0f}s)\n  " +
          "\n  ".join(f"{k:8s} " + "  ".join(f"{a}={b:.4g}" for a, b in v.items()) for k, v in res.items()), flush=True)
    del m, enc
    if DEV == "cuda": torch.cuda.empty_cache()

print("\n| model | main.py % (raw) | top1 dedup raw | top1 dedup instr | R@10 instr | MRR instr | mean rank instr |")
print("|---|---|---|---|---|---|---|")
for k, v in rows.items():
    r, i = v["raw"], v["instruct"]
    print(f"| {k} | {r['main_py_pct_correct']:.2f} | {r['top1_dedup']:.2f} | {i['top1_dedup']:.2f} | "
          f"{i['R@10']:.2f} | {i['MRR']:.3f} | {i['mean_rank']:.2f} |")
