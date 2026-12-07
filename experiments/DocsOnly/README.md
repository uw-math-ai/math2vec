# Experiment: does FrenzyMath dilute Mathlib's documentation? (Docs-only)

**Status:** complete. Run 2026-12-05/06 on Tillicum (UW Hyak).
**Jobs:** `571226` (training, docs-only), `580435` (MELD), `580436` (docstring
eval). All `COMPLETED`. **5.99 GPU-hours (~$5.39).** The optional A1-only run
was not done.
**Headline:** No, FrenzyMath does not dilute it. Removing FrenzyMath's English
drops MELD Recall@1 from **54.4 → 47.8** (−6.67 pts, McNemar p = 0.0021, 95% CI
[−10.74, −2.96]) and the main NL→Lean benchmark from **0.8438 → 0.8106** (−3.3
pts). Arm 1 (FrenzyMath + A1 + MathlibDocs2) stays the best MELD model.

---

## 1. The question

MathlibDocs2's Arm 1 trains on FrenzyMath's English plus A1 (Mathlib theorem
docstrings), definition docstrings and "Main results" summaries. It is the best
MELD model so far, at 54.4 R@1. One worry: FrenzyMath's English is about 3× the
volume of the documentation and written in a different register. Maybe it
**dilutes** the documentation signal that MELD rewards.

> Fine-tune on A1 + MathlibDocs2 **only**, with no FrenzyMath English. Does
> MELD R@1 stay at 54.4, go up or go down? And what does the main benchmark
> lose?

If MELD went up, FrenzyMath would be costing us MELD performance. If it went
down, FrenzyMath helps.

## 2. The models compared

| Model | RUN | Trains on (English side) |
|---|---|---|
| stock | `Qwen/Qwen3-Embedding-8B` | nothing (no fine-tuning) |
| FrenzyMath only | `mv3_qwen8b_paper_ep2` | FrenzyMath |
| FrenzyMath+A1 | `mv3_qwen8b_a1_ep2` | FrenzyMath + A1 |
| **Arm 1** (best so far) | `mv3_qwen8b_docs2_ep2` | FrenzyMath + A1 + definitions + summaries |
| Arm 2 | `mv3_qwen8b_docs2sum_ep2` | FrenzyMath + A1 + summaries |
| **Docs-only** (new) | `mv3_qwen8b_docsonly_ep2` | A1 + definitions + summaries, **no FrenzyMath** |

**Docs-only vs Arm 1 is the comparison.** The two models share:

- the same EXTRA file, `dataset/MathlibDocs2/extra_arm1_a1_defs_summaries.jsonl`
  (sha256 `83fe5e35…c4c5`), reused in place;
- the same split, merge, dev set and eval corpus;
- the same Lean views and the same recipe.

The only change is that FrenzyMath's English is removed from training.

## 3. What entered training (the anchor rule)

The trainer has no fixed anchor and positive. For each concept, each epoch,
`MultiViewBaseDataset` samples two random views from all of that concept's NL
and Lean views. The new `--drop_base_train` flag keeps that sampling and changes
only which NL views each concept has:

- **A base train concept the Arm 1 file merged into** (13,604) keeps only the
  English the merge appended. All of its base English is removed: `nl_informal`,
  `nl_rephrasings`, `nl_informal_2`, `nl_formal` and `nl_concise`. Its Lean
  views (`lean_type`, `lean_signature`) stay.
- **A new concept from the Arm 1 file** (27,149) is kept as-is, with its file
  English and `lean_signature`.
- **A base train concept with no Arm 1-file English** (104,730) is left out of
  training.
- **Hard negatives** are cleared. The recipe disables them anyway
  (`--n_hard_negs 1000`).
- **The split, merge and eval are untouched.** The filtering runs on copies,
  after the merge, so the dev set and eval corpus are byte-identical to Arm 1's.
- **Leak check.** The trainer builds the set of every base English string in
  train and dev, counts how many appear as training NL views, and exits if the
  count is non-zero. The logged count was **0**.

| | Arm 1 | Docs-only |
|---|---|---|
| Training concepts | 145,483 | **40,753** |
| NL views in training | FrenzyMath + file English | 43,746, all from the file |
| Optimizer steps (2 epochs, batch 16) | 18,184 | **5,094** (28%) |
| Warm-up share (700 steps) | 3.8% | 13.7% |
| Pair mix NL↔Lean / NL↔NL / Lean↔Lean | 71.8 / 13.5 / 14.8 % | 86.9 / 2.2 / 10.9 % |

The NL↔NL pairs that remain are two docstring views of the same concept. They
never contain FrenzyMath text.

### Trainer change

`finetune/DocsOnly/train_qwen_mnrl_multiview_v3_tg_docsonly.py` is a copy of
`finetune/train_qwen_mnrl_multiview_v3_tg.py`, +64/−1 lines. The full diff is
`finetune/DocsOnly/trainer.diff`. The original trainer and `run.slurm` were not
edited. The copy adds:

1. `--drop_base_train`:
   - records each train concept's base NL view count before the merge, keyed by
     record identity (`concept_id` repeats 7,562 times in `MathlibViews.jsonl`);
   - after the merge, keeps only the NL views appended after that count;
   - prints the `[docsonly]` count lines and runs the leak check.
2. `--build_only`: builds the split and the training set, prints the
   `[identity]`/`[extra]`/`[docsonly]` lines, and exits before loading the model.
   This is a CPU dry run for the login node.
3. A `"docsonly"` block in `metrics.json`.

## 4. Checks that passed

| Check | Result |
|---|---|
| Dev-set identity (concepts_total / train / dev / n_dev_used / corpus_size) | 133,621 / 118,334 / 15,287 / 15,287 / 133,621, **MATCH** for all six models |
| `[extra]` line, identical to Arm 1 | `extra_in=45267, drop_dev_id=1593, drop_dev_module=2921, merged_into_train=13604, nl_views_added=14166, new_train_only=27149` (4,514 dropped) |
| `[docsonly]` line | `train_concepts=40753 train_pairs=40753 base_anchor_strings_in_train=0 dropped_base_only_concepts=104730` |
| Steps | `total_steps=5094`, the same as the local `--build_only` prediction |
| MELD reproducibility | All 5 old models rescored from their checkpoints. Ranks are **identical to the Dec 3 archive** on 8/8 configs × 270 queries |

The login-node pre-flight (`preflight.sh`) was skipped to save time. The
training log's `[identity]`/`[extra]`/`[docsonly]` lines were checked against
the expected values before any eval was submitted, and every line matched.

## 5. Results

### 5.1 MELD, primary protocol (`wrap=instruct|corpus=full|direction=fwd`, n = 270)

| Model | R@1 | R@5 | R@10 | MRR | mean rank |
|---|---|---|---|---|---|
| stock | 24.4 | 55.9 | 74.8 | 0.4000 | 10.30 |
| FrenzyMath only | 39.3 | 77.0 | 89.6 | 0.5630 | 5.54 |
| FrenzyMath+A1 | 46.3 | 84.1 | 91.1 | 0.6227 | 4.34 |
| **Arm 1** | **54.4** | **84.8** | 92.2 | **0.6774** | 3.85 |
| Arm 2 | 45.9 | 83.7 | 91.5 | 0.6289 | **3.75** |
| **Docs-only** | 47.8 | 83.3 | **92.6** | 0.6339 | 3.96 |

### 5.2 Paired tests on the same 270 queries

The tests are McNemar exact and a paired bootstrap (10k reps, seed 42).
"Gained" means queries only docs-only gets at rank 1; "lost" means queries only
the other model gets at rank 1.

| Docs-only vs | gained / lost | McNemar p | ΔR@1 [95% CI] | Δ mean rank [95% CI] |
|---|---|---|---|---|
| **Arm 1** | 7 / 25 | **0.0021** | **−6.67 [−10.74, −2.96]** | +0.11 [−0.31, +0.50] |
| FrenzyMath+A1 | 16 / 12 | 0.5716 | +1.48 [−2.22, +5.19] | −0.38 [−1.10, +0.28] |
| FrenzyMath only | 32 / 9 | 0.0004 | +8.52 [+3.70, +12.96] | −1.58 [−2.57, −0.80] |
| stock | 67 / 4 | <0.0001 | +23.33 [+18.15, +28.89] | −6.35 [−8.17, −4.71] |

### 5.3 The loss survives the unwrapped protocol (`wrap=plain`)

| Model | R@1 |
|---|---|
| stock | 18.1 |
| FrenzyMath only | 36.3 |
| FrenzyMath+A1 | 42.6 |
| Arm 1 | 49.6 |
| Arm 2 | 44.8 |
| Docs-only | 44.8 |

Docs-only vs Arm 1, unwrapped: 10 gained / 23 lost, p = 0.0351, ΔR@1 −4.81 [−8.89, −0.74].

### 5.4 Main benchmark: NL → Lean signature (15,287 dev concepts)

| Model | R@1 | R@5 | R@10 | MRR@10 |
|---|---|---|---|---|
| stock | 0.7517 | 0.9534 | 0.9761 | 0.8406 |
| FrenzyMath only | 0.8592 | 0.9836 | 0.9929 | 0.9148 |
| FrenzyMath+A1 | 0.8511 | 0.9813 | 0.9920 | 0.9099 |
| Arm 1 | 0.8438 | 0.9840 | 0.9933 | 0.9064 |
| Arm 2 | **0.8614** | **0.9870** | **0.9952** | **0.9180** |
| **Docs-only** | 0.8106 | 0.9755 | 0.9880 | 0.8840 |

On R@1, docs-only is −3.32 pts vs Arm 1, −4.85 vs FrenzyMath only, and +5.89
vs stock.

### 5.5 Docstring eval (1,497 held-out A1 records, R@1)

These records come from held-out modules, so neither model trained on them.

| Model | docstring query | base-style control |
|---|---|---|
| Arm 1 | 0.6627 | **0.8490** |
| Docs-only | **0.6740** | 0.8203 |

Docs-only is +1.13 pts on docstring-style queries (about 17 queries net) and
−2.87 pts on the base-style control (about 43 queries). No paired test was run
on this eval. The +1.1 is within what one seed could move, so do not read it as
a gain. The −2.9 on the control matches the main benchmark's −3.3.

## 6. Interpretation

1. **FrenzyMath is not diluting the documentation. It is complementary.**
   Taking it out costs 6.7 MELD R@1 points (p = 0.002) and 3.3 main-benchmark
   points. Neither metric improves. Arm 1 remains the best MELD model.
2. **Without FrenzyMath, the definition docstrings' MELD gain disappears.**
   MathlibDocs2 found that the definitions raised MELD from 46.3 (FrenzyMath+A1)
   to 54.4 (Arm 1). Docs-only has all the same definitions and lands at 47.8,
   which is not significantly different from FrenzyMath+A1 (p = 0.57). The
   definitions helped on top of FrenzyMath, not instead of it.
3. **On its own, Mathlib's documentation is still better MELD training than
   FrenzyMath on its own.** Docs-only beats FrenzyMath only by +8.5 R@1
   (p = 0.0004). It does so with 40,753 concepts and 5,094 steps, against
   118,334 concepts and 14,790 steps.
4. **The lost queries are near misses.** Docs-only loses 25 rank-1 queries to
   Arm 1, but its mean rank is the same as Arm 1's (+0.11, CI spans 0) and its
   R@10 is slightly higher (92.6 vs 92.2). It still puts the right theorem near
   the top; it is worse at ranking it first. FrenzyMath's extra training seems
   to sharpen fine distinctions, not recall.
5. **The main-benchmark cost is expected.** That benchmark's queries are
   FrenzyMath-style `nl_informal` strings, and docs-only never saw that register.
   It loses 3.3 points vs Arm 1 and 4.9 vs FrenzyMath only, the same size as its
   −2.9 on the docstring eval's base-style control.

**Verdict:** Dropping FrenzyMath lowers MELD (54.4 → 47.8, p = 0.002) and costs
3.3 points of main-benchmark R@1, so FrenzyMath + documentation (Arm 1) stays
the recipe.

## 7. Caveats

- **Docs-only trains for 28% as many steps as Arm 1** (5,094 vs 18,184). This
  is inherent to removing 104,730 concepts with the recipe held fixed, but it
  means this run cannot separate "FrenzyMath's content helps" from "more
  training helps". A step-matched docs-only run (about 7 epochs, or repeating
  the 40,753 concepts until about 18k steps) would separate them. Docs-only's
  warm-up is also 13.7% of training against Arm 1's 3.8%.
- **One seed per model.** The paired tests control for query difficulty, not for
  run-to-run variance. A −6.67 gap with a CI that excludes 0 is unlikely to be
  seed noise, but no replicate was run.
- **MELD is 270 queries.** One R@1 point is 2.7 queries. Quote the CI and the
  p-value, not the point estimate alone.
- **The docstring eval has no paired test.** Treat its rows as descriptive.
- **The pair mix changed.** NL↔NL pairs fell from 13.5% to 2.2% of training,
  because base concepts carried several FrenzyMath NL views. Some of the MELD
  loss could come from losing NL↔NL contrast rather than FrenzyMath's content.
  This run can't tell those apart.
- **The A1-only run was not done**, so A1's contribution without FrenzyMath is
  not measured. It is cheap (about 3.9 GPU-h) if that question matters.

## 8. Cost

| Job | What | Elapsed | GPU-h |
|---|---|---|---|
| 571226 | training (`mv3_qwen8b_docsonly_ep2`) | 4:59:00 | 4.98 |
| 580435 | MELD: stock, 4 old checkpoints, docs-only | 0:02:23 | 0.04 |
| 580436 | docstring eval, docs-only | 0:58:21 | 0.97 |
| | **total** | | **5.99 (~$5.39 at $0.90/GPU-h)** |

Actual training time was 3,650 s (about 1 h). The rest of the 4.98 h is the
fixed model load and the baseline and post-train evals over the
133,621-document corpus. The estimate was 4.6 GPU-h.

## 9. Reproducing this experiment

The code is on branch `docsonly-experiment`, under `finetune/DocsOnly/`.
`finetune/DocsOnly/RUNBOOK.md` has every step with its success criteria and stop
rules. Everything runs on Tillicum in `/gpfs/scrubbed/$USER/mathlib-ft`, the
same workspace and conda env (`conda-envs/mathlib-ft`) used for A1 and
MathlibDocs2.

**Inputs:**

- `data/MathlibViews.jsonl`: 133,621 records, the FrenzyMath base set. Copy it
  from `/gpfs/projects/mathai/math2vec/MathlibViews.jsonl`.
- `data/extra_arm1_a1_defs_summaries.jsonl`: sha256
  `83fe5e35e7ac65db351fac8584e0d73962825ed63c14eb27591a730fd632c4c5`. Copy it
  from `repo/dataset/MathlibDocs2/`.
- MELD data in `data/meld/`: `adversarial_theorem_pairs_2.json` and
  `distractors_all.json`.
- To rescore the comparison models, their checkpoints in `checkpoints/`.
  Without them, `meld_models.sh` falls back to the archived MELD JSONs.

**1. Stage the code** (login node):
```
cd /gpfs/scrubbed/$USER/mathlib-ft
git -C repo fetch origin && git -C repo checkout docsonly-experiment && git -C repo pull --ff-only
cp -n repo/dataset/MathlibDocs2/extra_arm1_a1_defs_summaries.jsonl data/
cp repo/finetune/DocsOnly/run_docsonly.slurm .
cp repo/finetune/DocsOnly/train_qwen_mnrl_multiview_v3_tg_docsonly.py .
cp repo/finetune/MathLibDocstrings/meld_eval.slurm .
cp repo/finetune/MathlibDocs2/docs2_docstring_eval.slurm .
```

**2. Pre-flight** (optional, CPU, about 10 min). It checks sha256s, parses the
EXTRA file, runs a `--build_only` dry run against the expected counts in §4,
and checks disk space. The last line must say `PRE-FLIGHT: PASS`.
```
bash repo/finetune/DocsOnly/preflight.sh 2>&1 | tee logs/preflight_docsonly.log
```

**3. Train** (about 5 GPU-h; the 12 h limit is left as-is):
```
unset $(compgen -v CONDA_) _CE_CONDA _CE_M
sbatch -J mv3_qwen8b_docsonly_ep2 --export=ALL,RUN=mv3_qwen8b_docsonly_ep2,EXTRA=data/extra_arm1_a1_defs_summaries.jsonl run_docsonly.slurm
```
Before running any eval, check that the training log's `[extra]` and
`[docsonly]` lines and `total_steps=5094` match §4:
```
grep -E '^\[(extra|docsonly)\]' logs/mv3_qwen8b_docsonly_ep2_*.out
```

**4. Evaluate** (about 1 GPU-h). The first command sends one MELD job that
rescores stock and every checkpoint on disk into `results/meld_docsonly/`. The
second sends the docstring eval for the new model.
```
unset $(compgen -v CONDA_) _CE_CONDA _CE_M
bash repo/finetune/DocsOnly/meld_models.sh --submit
sbatch --export=ALL,MODELS=checkpoints/mv3_qwen8b_docsonly_ep2,OUT=docstring_eval_docsonly.json docs2_docstring_eval.slurm
```

**5. Collect.** This prints every table in this write-up: identity, counts,
main benchmark, MELD sources and the archive rank check, MELD tables, paired
tests and the docstring eval.
```
bash repo/finetune/DocsOnly/collect_docsonly.sh 2>&1 | tee logs/collect_docsonly.log
```

**6. Archive** to `/gpfs/projects/mathai/math2vec/experiments/$USER/DocsOnly/`.
The commands are in RUNBOOK step 9: logs, `metrics.json`, the MELD JSONs and
the docstring eval JSON. Scratch is purged after 60 days, and the archive keeps
no weights.

**Variant: A1-only.** Replace the EXTRA file with
`data/MathLibDocstrings_v4.19.0.jsonl` (sha256 `da823e14…45d3`) and set
`RUN=mv3_qwen8b_a1only_ep2`. The expected counts are 16,851 training concepts
and 2,106 steps.

## 10. Suggested next steps

1. **Run a step-matched docs-only model** if the training-length confound
   matters. That means about 18k steps on the same 40,753 concepts (about
   7 epochs, roughly 7.8 GPU-h). If it still trails Arm 1, FrenzyMath's content,
   not just its volume, is what helps.
2. **Keep Arm 1 as the MELD model.** This experiment gives no reason to remove
   FrenzyMath from training.
3. **Free scratch.** `checkpoints/ckpt_mv3_qwen8b_docsonly_ep2` holds 127 GB of
   intermediate checkpoints. Keep the 15 GB final model for future MELD runs.
   `/gpfs` is 99% full overall.

## 11. Files

| Path | What |
|---|---|
| `finetune/DocsOnly/train_qwen_mnrl_multiview_v3_tg_docsonly.py` | trainer copy with `--drop_base_train` and `--build_only` |
| `finetune/DocsOnly/trainer.diff` | diff of the copy vs the original trainer |
| `finetune/DocsOnly/run_docsonly.slurm` | `run.slurm` with the trainer copy, `--drop_base_train` and a conda guard |
| `finetune/DocsOnly/preflight.sh` | login-node checks |
| `finetune/DocsOnly/meld_models.sh` | MELD plan and submit: rescore or archive, per model |
| `finetune/DocsOnly/docsonly_report.py` | named tables, rank check, paired tests |
| `finetune/DocsOnly/collect_docsonly.sh` | one-command collection |
| `finetune/DocsOnly/RUNBOOK.md` | full runbook |
| `experiments/DocsOnly/README.md` | this write-up |
