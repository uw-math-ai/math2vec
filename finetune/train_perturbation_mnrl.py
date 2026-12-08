#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
train_perturbation_mnrl.py

Fine-tune an embedding model to tell apart Lean statements that look alike but
say different things, using the Lean-certified perturbations exported by
perturbations/pipeline/export_training_data.py.

Two objectives, both CachedMultipleNegativesRankingLoss:

  Perturbation loader: one example per anchor per epoch,
    [Lean anchor, Lean equivalent variant, Lean hard negative x N].
    The positive is a rewrite Lean proved equivalent (contrapositive, De Morgan,
    premise order, ...); the hard negatives are near-identical statements that
    mean something else (negation, dropped hypothesis, swapped quantifiers,
    weakened typeclass, ...). All three are Lean, so the model cannot separate
    them by modality. The positive and negatives are re-sampled on every
    __getitem__, so each epoch sees different pairings. One example per anchor
    keeps an anchor's own variants from turning up as in-batch negatives.

  Retention loader (--retention_rows > 0): informal description -> Lean
    signature pairs from FrenzyMath/mathlib_informal (the train_qwen_mnrl_v2.py
    task), so the model keeps its retrieval ability while it learns the finer
    distinctions. Split by Lean module; only the train side is used here.

  --plain_query_frac F: with --wrap_query, a fraction F of anchors (and of
    retention queries) are encoded without the instruction. Training only ever
    with the instruction teaches an instruction-conditioned behaviour: plain
    statement-to-statement similarity got *worse* than the base model's in the
    mathlib_partial run, and the benchmark (benchmarking/src/main.py) and any
    dedup or clustering use plain embeddings on both sides.

Evaluation, before and after training, with the instruction on the query and
without it (key suffix ``_plain``):

  * perturbation dev set (held-out projects): for each anchor, rank its
    equivalent variants against its hard negatives -- MRR, P@1, and how often
    an equivalent beats a negative, overall, per negative class, and per
    perturbation on each side (which is how a held-out perturbation is read);
  * NL -> Lean retrieval on the retention dev modules (Recall@1/5/10, MRR@10),
    to check that nothing was lost;
  * --pairs_csv: informal/formal pairing on the expert-review sheet (research
    projects, not Mathlib): how often each informal statement's nearest formal
    statement is its own pair, the benchmark's "Percent Correct Pairs".

Run:
    python train_perturbation_mnrl.py \\
        --train_jsonl ../perturbations/data/blueprint-review/training/train.jsonl \\
        --dev_jsonl   ../perturbations/data/blueprint-review/training/dev.jsonl

    # smoke test (CPU, tiny model, no retention data)
    python train_perturbation_mnrl.py --train_jsonl ... --dev_jsonl ... \\
        --model_name sentence-transformers/all-MiniLM-L6-v2 --device cpu \\
        --loss plain --batch_size 4 --retention_rows 0 --output_dir /tmp/pert_test
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import random
import time
from collections import defaultdict
from typing import Any, Dict, List, Optional

import numpy as np
from torch.utils.data import DataLoader, Dataset
from sentence_transformers import InputExample, losses

from train_qwen_mnrl_multiview_v3_tg import load_st_model
from train_qwen_mnrl_v2 import (
    build_pairs_from_hf_dataset,
    dedup_exact_pairs,
    eval_retrieval_full_corpus,
    group_split,
    set_seed,
    wrap_query,
)

# Same wording as perturbations/pipeline/mteb_perturbation_eval.py, so the
# fine-tuned model is queried there the way it was trained.
PERTURBATION_INSTRUCTION = (
    "Given a Lean 4 theorem statement, retrieve statements that are "
    "mathematically equivalent to it"
)
RETRIEVAL_INSTRUCTION = (
    "Retrieve the corresponding Lean theorem statement for the given informal math description."
)


def load_records(path: str) -> List[Dict[str, Any]]:
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


class PerturbationDataset(Dataset):
    """[anchor, equivalent, hard negatives...], re-sampled per __getitem__.

    Anchors with fewer than n_hn negatives sample them with replacement: a
    repeated negative only weighs that negative twice in the softmax.
    """

    def __init__(self, records: List[Dict[str, Any]], n_hn: int, wrap_q: bool,
                 plain_frac: float = 0.0):
        self.records = records
        self.n_hn = n_hn
        self.wrap_q = wrap_q
        self.plain_frac = plain_frac

    def __len__(self) -> int:
        return len(self.records)

    def __getitem__(self, idx: int) -> InputExample:
        r = self.records[idx]
        anchor = r["anchor"]
        if self.wrap_q and random.random() >= self.plain_frac:
            anchor = wrap_query(anchor, PERTURBATION_INSTRUCTION)
        positive = random.choice(r["positives"])["text"]
        negs = [n["text"] for n in r["negatives"]]
        if len(negs) >= self.n_hn:
            hns = random.sample(negs, self.n_hn)
        else:
            hns = [random.choice(negs) for _ in range(self.n_hn)]
        return InputExample(texts=[anchor, positive, *hns])


def eval_perturbations(model, records: List[Dict[str, Any]], wrap_q: bool,
                       batch_size: int, device: Optional[str]) -> Dict[str, Any]:
    """Rank each dev anchor's equivalents against its own hard negatives."""
    if not records:
        return {}
    queries = [wrap_query(r["anchor"], PERTURBATION_INSTRUCTION) if wrap_q else r["anchor"]
               for r in records]
    docs = sorted({c["text"] for r in records for c in r["positives"] + r["negatives"]})
    index = {t: i for i, t in enumerate(docs)}
    enc = dict(batch_size=batch_size, convert_to_numpy=True, normalize_embeddings=True,
               show_progress_bar=False, device=device)
    q_emb = np.asarray(model.encode(queries, **enc), dtype=np.float32)
    d_emb = np.asarray(model.encode(docs, **enc), dtype=np.float32)

    rr, p1, pos_cos, neg_cos = [], [], [], []
    wins: Dict[str, float] = defaultdict(float)
    pairs: Dict[str, int] = defaultdict(int)
    # The same win counts, keyed by the perturbation on each side: a held-out
    # perturbation shows up here as a row the model never trained on.
    pos_wins: Dict[str, float] = defaultdict(float)
    pos_pairs: Dict[str, int] = defaultdict(int)
    neg_wins: Dict[str, float] = defaultdict(float)
    neg_pairs: Dict[str, int] = defaultdict(int)
    for qi, r in enumerate(records):
        pos = [(float(d_emb[index[c["text"]]] @ q_emb[qi]), c["perturbation"]) for c in r["positives"]]
        neg = [(float(d_emb[index[c["text"]]] @ q_emb[qi]), c["class"], c["perturbation"])
               for c in r["negatives"]]
        ranked = sorted([(s, 1) for s, _ in pos] + [(s, 0) for s, _, _ in neg], key=lambda x: -x[0])
        first = next(i for i, (_, lab) in enumerate(ranked) if lab)
        rr.append(1.0 / (first + 1))
        p1.append(float(ranked[0][1]))
        pos_cos += [s for s, _ in pos]
        neg_cos += [s for s, _, _ in neg]
        for p, ppert in pos:
            for s, cls, npert in neg:
                w = 1.0 if p > s else 0.5 if p == s else 0.0
                for key in (cls, "all"):
                    wins[key] += w
                    pairs[key] += 1
                pos_wins[ppert] += w
                pos_pairs[ppert] += 1
                neg_wins[npert] += w
                neg_pairs[npert] += 1
    return {
        "anchors": len(records),
        "mrr": float(np.mean(rr)),
        "p_at_1": float(np.mean(p1)),
        "equivalent_beats_negative": {c: wins[c] / pairs[c] for c in sorted(pairs)},
        "by_positive_perturbation": {p: {"beats_negative": pos_wins[p] / pos_pairs[p], "pairs": pos_pairs[p]}
                                     for p in sorted(pos_pairs)},
        "by_negative_perturbation": {p: {"beaten_by_equivalent": neg_wins[p] / neg_pairs[p],
                                         "pairs": neg_pairs[p]}
                                     for p in sorted(neg_pairs)},
        "mean_cos_equivalent": float(np.mean(pos_cos)),
        "mean_cos_negative": float(np.mean(neg_cos)),
    }


def print_perturbation_metrics(tag: str, m: Dict[str, Any]) -> None:
    print(f"{tag} perturbation dev ({m['anchors']} anchors): "
          f"MRR={m['mrr']:.4f} P@1={m['p_at_1']:.4f} "
          f"cos(equiv)={m['mean_cos_equivalent']:.4f} cos(neg)={m['mean_cos_negative']:.4f}")
    for cls, v in m["equivalent_beats_negative"].items():
        print(f"    equivalent > {cls:<14} {v:.4f}")
    for p, v in m["by_positive_perturbation"].items():
        print(f"    positive {p:<26} beats negatives {v['beats_negative']:.4f} ({v['pairs']} pairs)")
    for p, v in m["by_negative_perturbation"].items():
        print(f"    negative {p:<26} beaten by equivalents {v['beaten_by_equivalent']:.4f} ({v['pairs']} pairs)")


def load_pairs_csv(path: str) -> List[Dict[str, str]]:
    """Informal/formal pairs from the expert-review sheet.

    Each row holds two sides, columns 3-8 and 9-14 (Type, Paper / declaration,
    arXiv / module, Ref / file, Slogan, LaTeX / Lean); either side can be the
    formal one. The header repeats column names, so read by position.
    """
    pairs = []
    with open(path, encoding="utf-8", newline="") as fh:
        rows = list(csv.reader(fh))
    for row in rows[1:]:
        if len(row) < 15:
            continue
        sides = {row[3].strip(): row[8].strip(), row[9].strip(): row[14].strip()}
        informal, formal = sides.get("Informal", ""), sides.get("Formal", "")
        if informal and formal:
            pairs.append({"informal": informal, "formal": formal})
    return pairs


def eval_pairs(model, pairs: List[Dict[str, str]], wrap_q: bool,
               batch_size: int, device: Optional[str]) -> Dict[str, Any]:
    """Match each informal statement to its formal one among all formal statements."""
    if not pairs:
        return {}
    informal = [wrap_query(p["informal"], RETRIEVAL_INSTRUCTION) if wrap_q else p["informal"]
                for p in pairs]
    enc = dict(batch_size=batch_size, convert_to_numpy=True, normalize_embeddings=True,
               show_progress_bar=False, device=device)
    q = np.asarray(model.encode(informal, **enc), dtype=np.float32)
    d = np.asarray(model.encode([p["formal"] for p in pairs], **enc), dtype=np.float32)
    sim = q @ d.T
    # rank of the true pair (diagonal) in each row, and in each column
    rank_i2f = (sim > np.diag(sim)[:, None]).sum(axis=1)
    rank_f2i = (sim > np.diag(sim)[None, :]).sum(axis=0)
    return {
        "pairs": len(pairs),
        "informal_to_formal_acc@1": float(np.mean(rank_i2f == 0)),
        "informal_to_formal_mrr": float(np.mean(1.0 / (rank_i2f + 1))),
        "formal_to_informal_acc@1": float(np.mean(rank_f2i == 0)),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--train_jsonl", required=True,
                    help="train.jsonl from export_training_data.py")
    ap.add_argument("--dev_jsonl", required=True,
                    help="dev.jsonl from export_training_data.py")

    ap.add_argument("--model_name", default="Qwen/Qwen3-Embedding-8B",
                    help="HF model ID or local path")
    ap.add_argument("--output_dir", default="checkpoints/perturbation_mnrl")
    ap.add_argument("--checkpoint_dir", default="checkpoints/ckpt_perturbation_mnrl",
                    help="mid-training checkpoints, optimizer state included (several times "
                         "the model's size); pass '' for none")
    ap.add_argument("--checkpoint_save_steps", type=int, default=2000)
    ap.add_argument("--device", default=None)
    ap.add_argument("--wrap_query", action="store_true",
                    help="prefix queries with the instruction (recommended for Qwen3)")
    ap.add_argument("--plain_query_frac", type=float, default=0.0,
                    help="with --wrap_query, fraction of training queries left without the "
                         "instruction, so plain statement-to-statement similarity is trained too")
    ap.add_argument("--pairs_csv", default=None,
                    help="expert-review sheet of informal/formal pairs to evaluate pairing on")

    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--epochs", type=int, default=3)
    ap.add_argument("--batch_size", type=int, default=16)
    ap.add_argument("--n_hard_negs", type=int, default=3)
    ap.add_argument("--max_seq_len", type=int, default=256,
                    help="Lean statements with many binders run past 128 tokens")
    ap.add_argument("--lr", type=float, default=2e-5)
    ap.add_argument("--warmup_steps", type=int, default=100)
    ap.add_argument("--loss", default="cached", choices=["cached", "plain"],
                    help="'cached' for CachedMNRL (GPU); 'plain' for MNRL (CPU smoke tests)")
    ap.add_argument("--mini_batch_size", type=int, default=8,
                    help="CachedMNRL forward chunk; lower it if the GPU runs out of memory")

    ap.add_argument("--retention_dataset", default="FrenzyMath/mathlib_informal_v4.19.0")
    ap.add_argument("--retention_rows", type=int, default=20000,
                    help="NL -> Lean pairs mixed in to keep retrieval ability; 0 disables")
    ap.add_argument("--retention_dev_frac", type=float, default=0.1)
    ap.add_argument("--k_eval", type=int, default=10)
    ap.add_argument("--eval_batch_size", type=int, default=32)
    args = ap.parse_args()

    os.makedirs(args.output_dir, exist_ok=True)
    if args.checkpoint_dir:
        os.makedirs(args.checkpoint_dir, exist_ok=True)
    set_seed(args.seed)

    print("=== Load perturbation data ===")
    train_records = load_records(args.train_jsonl)
    dev_records = load_records(args.dev_jsonl)
    print(f"Train anchors: {len(train_records)} | Dev anchors: {len(dev_records)}")
    if not train_records or not dev_records:
        raise RuntimeError("Empty train or dev perturbation set; check export_training_data.py output.")

    ret_train, ret_dev = [], []
    if args.retention_rows > 0:
        from datasets import load_dataset

        print(f"=== Load retention data: {args.retention_dataset} ===")
        ds = load_dataset(args.retention_dataset, split="train")
        pairs = dedup_exact_pairs(build_pairs_from_hf_dataset(
            ds, query_field="informal_description", doc_field="signature",
            key_field="index", group_field="module_name", max_rows=args.retention_rows))
        ret_train, ret_dev = group_split(pairs, dev_frac=args.retention_dev_frac, seed=args.seed)
        print(f"Retention train={len(ret_train)} dev={len(ret_dev)} (grouped by module_name)")

    if not 0.0 <= args.plain_query_frac <= 1.0:
        raise ValueError("--plain_query_frac must be between 0 and 1")
    expert_pairs = load_pairs_csv(args.pairs_csv) if args.pairs_csv else []
    if args.pairs_csv:
        print(f"Expert-review pairs: {len(expert_pairs)} from {args.pairs_csv}")

    print("=== Load base model ===")
    model = load_st_model(args.model_name, args.device, args.max_seq_len)

    # Keys without a suffix use the instruction (when --wrap_query), as before;
    # "_plain" keys embed the query side bare, the way the benchmark does.
    modes = [("", True), ("_plain", False)] if args.wrap_query else [("", False)]

    def evaluate(tag: str, m) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        for suffix, wrap in modes:
            label = f"{tag}{' (no instruction)' if suffix else ''}"
            out["perturbation" + suffix] = eval_perturbations(
                m, dev_records, wrap, args.eval_batch_size, args.device)
            print_perturbation_metrics(label, out["perturbation" + suffix])
            if ret_dev:
                out["retrieval" + suffix] = eval_retrieval_full_corpus(
                    model=m, train_pairs=ret_train, dev_pairs=ret_dev,
                    instruction=RETRIEVAL_INSTRUCTION, wrap_q=wrap, wrap_d=False,
                    doc_prefix="Document", k=args.k_eval, batch_size=args.eval_batch_size,
                    device=args.device)
                print(f"{label} NL->Lean retrieval: " + ", ".join(
                    f"{k}={v:.4f}" for k, v in out["retrieval" + suffix].items()))
            if expert_pairs:
                out["pairs" + suffix] = eval_pairs(
                    m, expert_pairs, wrap, args.eval_batch_size, args.device)
                print(f"{label} expert-review pairing: " + ", ".join(
                    f"{k}={v:.4f}" for k, v in out["pairs" + suffix].items() if k != "pairs"))
        return out

    print("=== Baseline eval ===")
    baseline = evaluate("Baseline", model)

    print("=== Build training objectives ===")
    loss = (losses.CachedMultipleNegativesRankingLoss(model=model, mini_batch_size=args.mini_batch_size)
            if args.loss == "cached" else losses.MultipleNegativesRankingLoss(model=model))
    pert_loader = DataLoader(PerturbationDataset(train_records, args.n_hard_negs, args.wrap_query,
                                                 args.plain_query_frac),
                             batch_size=args.batch_size, shuffle=True, drop_last=True)
    objectives = [(pert_loader, loss)]
    print(f"[training] perturbation loader: {len(pert_loader)} batches/epoch"
          + (f", {args.plain_query_frac:.0%} of queries without the instruction"
             if args.wrap_query and args.plain_query_frac else ""))
    if ret_train:
        # Drawn once per pair (seeded above), not per epoch: the loader holds fixed examples.
        ret_examples = [InputExample(texts=[
            wrap_query(p.q, RETRIEVAL_INSTRUCTION)
            if args.wrap_query and random.random() >= args.plain_query_frac else p.q, p.d])
            for p in ret_train]
        ret_loader = DataLoader(ret_examples, batch_size=args.batch_size, shuffle=True, drop_last=True)
        objectives.append((ret_loader, loss))
        print(f"[training] retention loader: {len(ret_loader)} batches/epoch")
    if len(pert_loader) == 0:
        raise RuntimeError(f"Fewer train anchors ({len(train_records)}) than --batch_size.")

    # warmupconstant: with two loaders of different lengths the default
    # WarmupLinear schedule decays to zero early (see train_qwen_mnrl_multiview_v3_tg.py).
    t0 = time.time()
    model.fit(
        train_objectives=objectives,
        epochs=args.epochs,
        scheduler="warmupconstant",
        warmup_steps=args.warmup_steps,
        optimizer_params={"lr": args.lr},
        output_path=args.output_dir,
        show_progress_bar=True,
        # The trainer also checkpoints at the last step, so any checkpoint_path
        # writes the full optimizer state at least once (tens of GB for an 8B model).
        checkpoint_path=args.checkpoint_dir or None,
        checkpoint_save_steps=args.checkpoint_save_steps,
    )
    train_seconds = time.time() - t0
    print(f"Training time: {train_seconds:.1f}s; saved to {args.output_dir}")

    print("=== Post-train eval ===")
    finetuned = evaluate("Finetuned", load_st_model(args.output_dir, args.device, args.max_seq_len))

    metrics_path = os.path.join(args.output_dir, "metrics.json")
    with open(metrics_path, "w", encoding="utf-8") as fh:
        json.dump({
            "baseline": baseline,
            "finetuned": finetuned,
            "config": vars(args),
            "counts": {"train_anchors": len(train_records), "dev_anchors": len(dev_records),
                       "retention_train": len(ret_train), "retention_dev": len(ret_dev),
                       "expert_pairs": len(expert_pairs)},
            "train_seconds": round(train_seconds, 1),
        }, fh, indent=2, ensure_ascii=False)
    print(f"Wrote metrics: {metrics_path}")


if __name__ == "__main__":
    main()
