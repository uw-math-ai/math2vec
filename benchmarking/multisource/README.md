# Multisource Cached-MNRL fine-tune (Qwen3-Embedding-8B)

Fine-tunes `Qwen/Qwen3-Embedding-8B` with `CachedMultipleNegativesRankingLoss` on the FrenzyMath
`mathlib_informal_v4.19.0` table (first 200k rows, module-grouped dev split) **plus eight extra
training-only sources**, two epochs. Each batch of 16 comes from a single source, the reason for this being
that the multimodality of sources would make the learning task mainly identifying sources if the batches were
entirely randomized. Sources interleaved in proportion to their size. 
 
Model (on Tillicum): `checkpoints/cached_mnrl_multisource_qwen8b_r200k_ep2` (304,292 steps).

## Files

| File | Role |
|---|---|
| `train_qwen_mnrl_multisource.py` | Trainer (`SentenceTransformerTrainer`, per-source batches, holdout filtering, resume) |
| `train_qwen_mnrl_v2.py` | Imported by the trainer (FrenzyMath loading, dev split, dev eval) |
| `holdout.py` | Builds `holdout.jsonl` and drops training rows that match eval items (name, exact text, 5-gram) |
| `run_cached_mnrl_multisource.slurm` | The production run: all sources, `--multiview`, 2 epochs, chained 6-24 h jobs with `--resume` |
| `run_cached_mnrl_baseonly.slurm` | Control: identical, with no extra sources |
| `precache_datasets.py`, `check_offline.py` | Pre-download HF datasets on the login node; check that compute nodes can run offline |
| `plot_loss.py` | Loss / lr plot from the newest checkpoint's `trainer_state.json` |
| `loss/` | Loss chart and the binned loss data behind it (see "Training loss") |
| `eval/` | General benchmark + EVI for any set of checkpoints (see "Running the benchmarks") |

Setup steps (data files, holdout build, dry run) are in the header of
`run_cached_mnrl_multisource.slurm`. Always check the mix first with `--dry_run`.

## Training mix (share of batches)

theorem-search 55.0% · Herald 20.9% · FineLeanCorpus 11.7% · **FrenzyMath base 6.5%** · Numina 4.2% ·
formal_nobinders 0.63% · **MathLib docstrings 0.62%** · leanpool 0.34% · iff_docstrings 0.04%

## Results

MELD (270 queries; `wrap=instruct | corpus=full | direction=fwd`):

| Model | R@1 | R@5 | R@10 | MRR | Mean rank |
|---|---|---|---|---|---|
| Stock Qwen3-Embedding-8B | 24.4 | 55.9 | 74.8 | 0.400 | 10.30 |
| Multisource, step 200k | 28.1 | 65.9 | 78.5 | 0.455 | 8.86 |
| **Multisource, final (step 304k)** | 29.3 | 65.6 | 78.1 | 0.461 | 8.89 |
| Base-only control (this trainer, no extra sources) | 40.7 | 67.8 | 81.5 | 0.541 | 8.20 |
| MathLeap / paper arm (v3 trainer, MathlibViews) | 39.3 | 77.0 | 89.6 | 0.563 | 5.54 |
| Docstrings only (v3 trainer, A1 docstrings) | 45.6 | 87.8 | 95.2 | 0.632 | 3.72 |

FrenzyMath dev (this trainer's own split; not comparable with v3 dev numbers):

| Model | R@1 | R@5 | R@10 | MRR@10 |
|---|---|---|---|---|
| Base-only control | 0.743 | 0.928 | 0.950 | 0.824 |
| Multisource, final | 0.748 | 0.925 | 0.950 | 0.826 |

## What the runs showed

- **The extra sources cost MELD R@1.** Mathleap beats multisource step 200k by +12.6 R@1
  (34 queries only base-only gets right, 0 the other way; McNemar p = 1e-10). They did not change
  FrenzyMath dev retrieval, so they did not make the model worse in general. They eroded the
  near-miss distinctions MELD tests while taking 93.5% of the batches.
- **The extra 285k steps bought nothing measurable.** Training loss is flat at ~0.002 from step ~15k,
  and the final model scores the same on MELD as step 200k (29.3 vs 28.1 R@1, mean rank 8.89 vs 8.86).

## Training loss

![Loss: multisource vs base-only control](loss/loss_multisource_vs_baseonly.png)

Left: multisource, mean loss per 2,000 steps (shaded: min–max per bin), all 304,292 steps. Middle: the
base-only control (Frenzy only with informal name field), per 1,000 steps, all 19,907 steps. 
Right: both on the fraction of their run.
Data: `loss/multisource_loss_2k_bins.csv`, `loss/baseonly_loss_1k_bins.csv`
(columns: step, mean, min, max loss in the bin, lr at the bin end, mean grad norm).

- **Multisource flattens almost immediately.** Loss falls from 0.010 to ~0.002 by step ~15k (5% of
  the run) and then stays flat for the remaining ~289k steps: epoch 1 after step 15k averages 0.0020,
  epoch 2 averages 0.0015–0.0016, and the last 20k steps (lr decaying to zero) average 0.0016.
  Gradient norms stay at 0.02–0.6. No step at the epoch boundary (no memorisation signal) and no
  jumps at any of the chained-job resumes.
- **The control's loss is ~3× higher and keeps improving for longer** (0.033 → ~0.004 by step 15k),
  then levels off at 0.0040–0.0049 over the last 5k steps as its lr decays to zero. Base FrenzyMath
  batches are harder for the model than the mix's average batch: the multisource average is dominated
  by the 93.5% of batches from the extra sources, which the model separates almost perfectly. The
  control's loss rises slightly at its epoch boundary (each epoch draws a new pair of views per
  concept) and then falls again.
- **The loss level does not predict retrieval quality.** The two runs train on different batches, so
  their losses are not comparable, and with 15 in-batch negatives the loss saturates near zero long
  before the model learns MELD's near-miss distinctions. Multisource's near-zero loss coexists with
  the worst MELD score of the fine-tuned models. Use MELD and dev retrieval, not training loss, to
  compare runs.

## Running the benchmarks

`eval/run_eval.slurm` scores several models in one job (defaults: stock, multisource, base-only,
paper arm, docstrings-only; missing checkpoints are skipped). Run it from the directory that holds
`checkpoints/`, with `REPO` pointing at a math2vec clone:

```bash
sbatch --export=ALL,REPO=/gpfs/scrubbed/$USER/math2vec $REPO/benchmarking/multisource/eval/run_eval.slurm
# subset:  --export=ALL,REPO=...,SUITES="evi",MODELS="ms=checkpoints/cached_mnrl_multisource_qwen8b_r200k_ep2"
```

- **General benchmark** (`eval/general_bench.py`): `benchmarking/src/main.py`'s task (blueprints
  LaTeX -> Lean, 4,378 pairs) through the repo's own `data` / `encoder` / `pairing` / `evaluation` code;
  `main_py_pct_correct` is exactly the number `main.py` prints. Extra columns from the same embeddings:
  `top1_dedup` (blueprints.json has 688 duplicate Lean strings, which index matching always scores
  wrong), R@5/10, MRR, mean rank, each with raw queries (as `main.py`) and with the training instruction.
- **EVI** (`eval/evi_bench.py`, data in `eval/evi_data/`): does a premise embed closer to a statement
  *equivalent* to it than to one it only *implies*? `prefers_equivalent` (0.5 = chance), on all items
  and on held-out equivalents, for the original and the decoy-checked file. Queries are `bare`
  (premise) or `context` (`binders : premise`); candidates have no binders. Standalone port of
  `run_evi` from the MEGenerator pipeline's `bench_suite.py`, verified to give identical output.
  `python eval/evi_table.py results/evi` prints the table.

## Recommendation

Docstrings offer much more targeted training, and, in previous experiments, teach a superset of meld pairs. 
Prefer docstring-style data for training sets, try to scrape other human-written and human-vetted pairs.
