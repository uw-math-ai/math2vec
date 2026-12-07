#!/usr/bin/env python3
"""Equivalent-vs-implied (EVI) benchmark, standalone.

Port of `run_evi` in the MEGenerator pipeline's train/bench_suite.py: same data,
prompt, query forms, scoring, max_seq_len (512) and JSON schema, so numbers
are comparable with earlier results/bench/*_evi.json and *_evi_checked.json.

Question: does premise P embed closer to a Lean statement EQUIVALENT to it than
to one it merely IMPLIES? Each item has binders, a premise, >=1 equivalent and
>=1 implied statement. Candidates are bare propositions (no binders). Queries
come in two forms:
  bare     the premise alone
  context  "{binders} : {premise}"
each with no prompt and with EVI_PROMPT ("Instruct: ...\\nQuery: "). Metric per
premise = share of (equivalent, implied) pairs where the equivalent scores
higher (ties count half), averaged over premises ("prefers_equivalent";
0.5 = chance). Subsets: "all" and "held_out" (equivalents not seen in training).
A TF-IDF baseline is reported too.

  python evi_bench.py --model <path-or-hub-id> --out results/evi/<name>_evi.json
  python evi_bench.py --model ... --evi-file evi_data/equiv_vs_imp_checked.jsonl --out .../<name>_evi_checked.json
"""
from __future__ import annotations

import argparse
import json
import random
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
EVI_PROMPT = "Retrieve a Lean proposition that is logically equivalent to the given one."


def read_jsonl(path) -> list[dict]:
    return [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]


def wrap_query(text: str, instruction: str) -> str:
    return f"Instruct: {instruction}\nQuery: {text}"


def encode(model, texts, bs, prompt=None):
    if prompt:
        texts = [wrap_query(t, prompt) for t in texts]
    return model.encode(texts, batch_size=bs, normalize_embeddings=True,
                        convert_to_tensor=True, show_progress_bar=False)


def evi_scores(sim_eq, sim_imp, items, key=None):
    pref, sweep, margin = [], [], []
    for se, si in zip(sim_eq, sim_imp):
        d = se[:, None] - si[None, :]
        pref.append(float(((d > 0) + 0.5 * (d == 0)).mean()))
        sweep.append(float(se.min() > si.max()))
        margin.append(float(se.mean() - si.mean()))
    if key:
        items[f"{key} prefers_equivalent"] = pref
        items[f"{key} margin"] = margin
    return {"n": len(pref), "prefers_equivalent": float(np.mean(pref)),
            "all_equivalent_above_all_implied": float(np.mean(sweep)),
            "mean_margin": float(np.mean(margin))}


def run_evi(model, evi_file, bs, limit=None, seed=0, per_item=None):
    from sklearn.feature_extraction.text import TfidfVectorizer
    per_item = {} if per_item is None else per_item
    items = read_jsonl(evi_file)
    if limit:
        items = random.Random(seed).sample(items, min(limit, len(items)))
    subsets = {"all": [(it, it["equivalent"]) for it in items],
               "held_out": [(it, it["equivalent_held_out"]) for it in items if it["equivalent_held_out"]]}
    docs = sorted({t for it in items for t in it["equivalent"] + it["implied"]})
    di = {t: i for i, t in enumerate(docs)}
    queries = {"bare": [it["premise"] for it in items],
               "context": [f"{it['binders']} : {it['premise']}" if it["binders"] else it["premise"]
                           for it in items]}
    qi = {it["id"]: k for k, it in enumerate(items)}

    def score(S, key=None):
        out = {}
        for sub, rows in subsets.items():
            se = [S[qi[it["id"]], [di[t] for t in eqs]] for it, eqs in rows]
            si = [S[qi[it["id"]], [di[t] for t in it["implied"]]] for it, _ in rows]
            out[sub] = evi_scores(se, si, per_item, f"evi {key} {sub}" if key else None)
            if key:
                per_item[f"evi {key} {sub} ids"] = [it["id"] for it, _ in rows]
        return out

    res = {"items": len(items), "held_out_items": len(subsets["held_out"])}
    vec = TfidfVectorizer(token_pattern=r"[A-Za-z_][A-Za-z0-9_.']*|[^\sA-Za-z0-9_]",
                          lowercase=True, sublinear_tf=True).fit(docs + queries["context"])
    Dt = vec.transform(docs)
    for form, qs in queries.items():
        res[f"tfidf query={form}"] = score((vec.transform(qs) @ Dt.T).toarray())
    D = encode(model, docs, bs).float().cpu().numpy()
    for form, qs in queries.items():
        for pname, prompt in (("none", None), ("equiv", EVI_PROMPT)):
            Q = encode(model, qs, bs, prompt).float().cpu().numpy()
            r = score(Q @ D.T, f"query={form} prompt={pname}")
            res[f"query={form} prompt={pname}"] = r
            print(f"[evi] query={form:7s} prompt={pname:5s} "
                  f"all: prefers_eq={r['all']['prefers_equivalent']:.3f} (n={r['all']['n']})  "
                  f"held_out: prefers_eq={r['held_out']['prefers_equivalent']:.3f} "
                  f"sweep={r['held_out']['all_equivalent_above_all_implied']:.3f} (n={r['held_out']['n']})",
                  flush=True)
    for form in queries:
        t = res[f"tfidf query={form}"]
        print(f"[evi] TF-IDF query={form:7s} all: prefers_eq={t['all']['prefers_equivalent']:.3f}  "
              f"held_out: prefers_eq={t['held_out']['prefers_equivalent']:.3f}", flush=True)
    return res


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", required=True)
    ap.add_argument("--evi-file", default=str(HERE / "evi_data" / "equiv_vs_imp.jsonl"))
    ap.add_argument("--out", required=True)
    ap.add_argument("--bf16", action="store_true")
    ap.add_argument("--batch-size", type=int, default=64)
    ap.add_argument("--max-seq-len", type=int, default=512)
    ap.add_argument("--limit", type=int, default=None, help="smoke test only")
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    from sentence_transformers import SentenceTransformer
    kw = {"model_kwargs": {"torch_dtype": "bfloat16"}} if a.bf16 else {}
    model = SentenceTransformer(a.model, **kw)
    model.max_seq_length = a.max_seq_len
    print(f"[evi] model {a.model} on {model.device}; file {a.evi_file}", flush=True)
    t, per_item = time.time(), {}
    r = run_evi(model, a.evi_file, a.batch_size, a.limit, a.seed, per_item)
    r["secs"] = round(time.time() - t)
    out = Path(a.out); out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"model": a.model, "limit": a.limit, "max_seq_len": a.max_seq_len,
                               "evi_file": a.evi_file, "suites": {"evi": r}}, indent=2))
    out.with_name(out.stem + "_items.json").write_text(json.dumps(per_item))
    print(f"[evi] -> {out}")


if __name__ == "__main__":
    main()
