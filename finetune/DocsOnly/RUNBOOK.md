# Docs-only — Tillicum runbook

Fine-tune stock `Qwen/Qwen3-Embedding-8B` on **A1 + MathlibDocs2 only, with no
FrenzyMath English in training**, then score it against the existing models.

**The question:** with FrenzyMath removed and everything else held fixed, does
MELD R@1 stay at Arm 1's 54.4, go up or go down? And how much does the main
NL → Lean benchmark lose?

Copy-paste into a terminal. The only placeholder is your NetID in the ssh line.
Blocks are one command per line, with no loops and no quotes that could get
mangled. If a line looks mangled, read the clean source on the cluster with
`cat repo/finetune/DocsOnly/RUNBOOK.md`.

---

## What changes, and what does not

| | Arm 1 (`mv3_qwen8b_docs2_ep2`) | Docs-only (`mv3_qwen8b_docsonly_ep2`) |
|---|---|---|
| Base data, split (seed 42, module-level, 0.1) | MathlibViews.jsonl | **same** |
| Dev set / eval corpus | 15,287 / 133,621 | **same** (checked in pre-flight) |
| EXTRA file, dev-leak drops, merge | Arm 1 file | **same** (`[extra]` line identical) |
| Training concepts | 145,483 | **40,753**: only concepts that carry Arm 1-file English |
| Training English | FrenzyMath + A1 + defs + summaries | **Arm 1 file only**: 0 base strings, and the trainer asserts it |
| Lean views of those concepts | as in the data | **same** |
| Recipe (batch 16, len 128, 2 ep, 700 warm-up, const LR, no HN, `--wrap_query`) | | **same** |
| Optimizer steps | 18,184 | **5,094** |

**The view rule.** The trainer has no fixed anchor and positive. For each
concept, each epoch, it picks two random views from all of that concept's NL
and Lean views (`MultiViewBaseDataset`). `--drop_base_train` keeps that logic
and changes only which NL views a concept has:

- A base train concept that the Arm 1 file merged into keeps **only the English
  the merge appended**. All of its own base English is removed: `nl_informal`,
  `nl_rephrasings`, `nl_informal_2`, `nl_formal` and `nl_concise`. Its Lean
  views (`lean_type`, `lean_signature`) stay.
- A new concept from the Arm 1 file is kept as-is (file English + `lean_signature`).
- A base train concept with no Arm 1-file English (104,730 of them) leaves training.
  It stays in the eval corpus.
- The resulting pair mix is 86.9% NL↔Lean, 10.9% Lean↔Lean (`lean_type` ↔
  `lean_signature` on the 13,604 merged concepts) and 2.2% NL↔NL (two
  Arm 1-file strings). Arm 1's mix was 71.8% / 14.8% / 13.5%.

The trainer is a copy, `train_qwen_mnrl_multiview_v3_tg_docsonly.py`. Its diff
against the original is in `trainer.diff` (+64 / −1 lines). It prints
`[docsonly] train_concepts=… train_pairs=… base_anchor_strings_in_train=0 …`
and exits with an error if any base English string becomes a training view.

---

## Step 0 — Log in

```
ssh YOUR_NETID@tillicum.hyak.uw.edu
```

---

## Step 1 — Workspace, branch, data

Gets the branch, stages the slurm files and the trainer copy into the
workspace root (as A1 and MathlibDocs2 did), and makes sure the three data
files are in `data/`.
Success: `docsonly-experiment` in the log line and three files listed. The
checksums are checked in step 3.

```
cd /gpfs/scrubbed/$USER/mathlib-ft
git -C repo fetch origin
git -C repo checkout docsonly-experiment
git -C repo pull --ff-only
git -C repo log --oneline -1
cp -n repo/dataset/MathlibDocs2/extra_arm1_a1_defs_summaries.jsonl data/
cp repo/finetune/DocsOnly/run_docsonly.slurm .
cp repo/finetune/DocsOnly/train_qwen_mnrl_multiview_v3_tg_docsonly.py .
cp repo/finetune/MathLibDocstrings/meld_eval.slurm .
cp repo/finetune/MathlibDocs2/docs2_docstring_eval.slurm .
ls -la data/MathlibViews.jsonl data/MathLibDocstrings_v4.19.0.jsonl data/extra_arm1_a1_defs_summaries.jsonl
sha256sum data/extra_arm1_a1_defs_summaries.jsonl data/MathLibDocstrings_v4.19.0.jsonl
```

Expected hashes: `83fe5e35…c4c5` (Arm 1 file) and `da823e14…45d3` (A1).

**If `MathLibDocstrings_v4.19.0.jsonl` is missing**, copy it from the A1 branch:
```
git -C repo show origin/trainingdata-mathlibdocstring:dataset/MathLibDocstrings/MathLibDocstrings_v4.19.0.jsonl > data/MathLibDocstrings_v4.19.0.jsonl
```
**If `MathlibViews.jsonl` is missing**, copy it from the project folder:
```
cp /gpfs/projects/mathai/math2vec/MathlibViews.jsonl data/
```

---

## Step 2 — Which existing models are still on disk

Scratch is purged after 60 days and the archive has no weights. Prints each
model's MELD source. A model with a checkpoint is rescored. A model without
one falls back to its archived per-query JSON. MELD scoring has been exactly
repeatable (identical ranks on all 270 queries, Dec 1 vs Dec 3), so that
fallback is safe. Success: a table where every old model says `rescore` or
`archive (...)` and none says `MISSING`. `docsonly` will say `NOT TRAINED`
until step 7.

```
cd /gpfs/scrubbed/$USER/mathlib-ft
bash repo/finetune/DocsOnly/meld_models.sh
ls -d checkpoints/mv3_qwen8b_paper_ep2 checkpoints/mv3_qwen8b_a1_ep2 checkpoints/mv3_qwen8b_docs2_ep2 checkpoints/mv3_qwen8b_docs2sum_ep2
ls /gpfs/projects/mathai/math2vec/experiments/$USER/MathlibDocs2/ /gpfs/projects/mathai/math2vec/experiments/$USER/MathlibDocs2/meld
```

**If an old model says `MISSING`**, the run can still go ahead. That model's
row will be absent from the MELD table. Tell Claude when you paste results.

---

## Step 3 — Pre-flight (login node, CPU, ~5–10 min)

```
cd /gpfs/scrubbed/$USER/mathlib-ft
bash repo/finetune/DocsOnly/preflight.sh 2>&1 | tee logs/preflight_docsonly.log
```

The last line must read `PRE-FLIGHT: PASS`. Each check and its stop rule:

| Check | Pass | Stop rule |
|---|---|---|
| 0. staged files | trainer copy, `run_docsonly.slurm`, `meld_eval.slurm`, `docs2_docstring_eval.slurm` in the workspace root are byte-identical to `repo/` | **STOP**: re-run step 1's `cp` lines |
| 1. sha256 | Arm 1 file `83fe5e35…`, A1 `da823e14…` | **STOP** on mismatch: re-copy from `repo/` |
| 2. `validate_extra.py` | `RESULT: PASS` for both files | **STOP** otherwise |
| 3. `--build_only`, docs-only | `[identity] concepts_total=133621 train=118334 dev=15287 n_dev_used=15287 corpus_size=133621`, `[extra] extra_in=45267, … merged_into_train=13604, … new_train_only=27149` (4,514 dropped), `[docsonly] train_concepts=40753 train_pairs=40753 base_anchor_strings_in_train=0 dropped_base_only_concepts=104730` | **STOP** on any difference: the split or the data is not what Arm 1 saw |
| 3. `--build_only`, A1-only | same identity line, `[extra] extra_in=18747 … merged 13004 … new 3847`, `[docsonly] train_concepts=16851 … =0 …` | **STOP** (only if you plan to run A1-only) |
| 4. disk | `/gpfs/scrubbed` ≥ 100 GB free | **STOP** under 100 GB: each run writes a ~15 GB model plus intermediate checkpoints |

A `WARN` about the `MathlibViews.jsonl` hash alone isn't a stop. Your copy may
come from the project folder rather than Hugging Face, and the identity line in
check 3 is the real test. **On STOP, don't submit.** Paste
`logs/preflight_docsonly.log` back to Claude.

---

## Step 4 — Submit

`sbatch` copies your shell's environment into the job, so an active conda env
kills it in about 3 seconds. The first line clears that. A1-only is the
commented-out line; to run it, paste that line without the `#`.

```
cd /gpfs/scrubbed/$USER/mathlib-ft
unset $(compgen -v CONDA_) _CE_CONDA _CE_M
sbatch -J mv3_qwen8b_docsonly_ep2 --export=ALL,RUN=mv3_qwen8b_docsonly_ep2,EXTRA=data/extra_arm1_a1_defs_summaries.jsonl run_docsonly.slurm
# sbatch -J mv3_qwen8b_a1only_ep2 --export=ALL,RUN=mv3_qwen8b_a1only_ep2,EXTRA=data/MathLibDocstrings_v4.19.0.jsonl run_docsonly.slurm
squeue -u $USER
```

Success: `Submitted batch job <id>`, then the job shows as `PD` or `R`. The
slurm file's 12 h limit is about 2.6× the estimate, so no `--time` is needed.
If `--account=mathai` is rejected, add `--account=<yours>`;
`sacctmgr -nP show assoc user=$USER format=account,qos` lists yours.

**Do step 5 once it is `R`, then you can log off.** Training takes about 4.5 h.

---

## Step 5 — Confirm the right data went in (2–5 min after it starts)

```
cd /gpfs/scrubbed/$USER/mathlib-ft
grep -E '^\[(extra|docsonly)\]' logs/mv3_qwen8b_docsonly_ep2_*.out
grep -E '^Base dataset:|^\[lr schedule\]' logs/mv3_qwen8b_docsonly_ep2_*.out
```

Success: the `[extra]` and first `[docsonly]` lines are **identical** to the
pre-flight's, including `base_anchor_strings_in_train=0`. The second
`[docsonly]` line shows `total_steps=5094`. `Base dataset: 40753 concepts …
~2547 batches/epoch` appears once the base model has loaded and the baseline
eval is done, about 1.5 h in.

**If the lines differ or are missing after ~10 min of `R`**, cancel and stop:
```
scancel -n mv3_qwen8b_docsonly_ep2
```

---

## Step 6 — Monitor

```
cd /gpfs/scrubbed/$USER/mathlib-ft
squeue -u $USER
sacct -u $USER -X -o JobID,JobName%28,State,Elapsed,Start --starttime today
tail -5 logs/mv3_qwen8b_docsonly_ep2_*.out
```

**Healthy:** `RUNNING`. The log goes through baseline eval (about 1.5 h with
no progress bar for training), then a training bar to 5,094 steps (~1.3 h),
then post-train eval (about 1.5 h). `Elapsed` should end near 4.5 h.

| Symptom | Cause / action |
|---|---|
| Dies in ~3 s, log says `Conda is already active` | conda leaked into sbatch: re-run step 4 from its `unset` line (the slurm file also clears it) |
| `CUDA out of memory` | not expected at batch 16 / len 128 (Arm 1 ran fine): paste the log back |
| `nan` loss, or `FATAL: … base English strings` | stop and paste the log back: don't rerun blind |
| `TIMEOUT` / `DUE TO TIME LIMIT` | past 12 h. That means something is badly wrong, since the estimate is 4.6 h: paste the log back |
| `PENDING` for hours | queue: `squeue -u $USER --start` estimates the start |

---

## Step 7 — Evals, after training shows COMPLETED

Confirm the job finished and wrote its metrics:

```
cd /gpfs/scrubbed/$USER/mathlib-ft
sacct -u $USER -X -o JobID,JobName%28,State,Elapsed --starttime now-2days
ls -la checkpoints/mv3_qwen8b_docsonly_ep2/metrics.json checkpoints/mv3_qwen8b_docsonly_ep2/config.json
ls -la data/meld
```

If `data/meld` lacks `adversarial_theorem_pairs_2.json` and `distractors_all.json`
(it should have them from Dec 1), download them on the login node:
```
module load conda/Miniforge3-25.3.1-3
conda activate /gpfs/scrubbed/$USER/conda-envs/mathlib-ft
huggingface-cli download uw-math-ai/MELD-dataset adversarial_theorem_pairs_2.json --repo-type dataset --local-dir data/meld
huggingface-cli download uw-math-ai/MELD-dataset distractors_all.json --repo-type dataset --local-dir data/meld
conda deactivate
```

**Main benchmark:** nothing to submit. The NL → Lean numbers are in
`checkpoints/mv3_qwen8b_docsonly_ep2/metrics.json`, and step 8 tabulates them
against Arm 1 and FrenzyMath-only.

**MELD:** one job under the Dec 1 / Dec 3 protocol (all 8 configs, wrapped and
unwrapped). It scores stock, every old model whose checkpoint exists, and
docs-only (plus A1-only if trained). Results go to `results/meld_docsonly/`, so
Dec 3's `results/meld/` stays the reference the rescored ranks are checked
against.

**Docstring eval:** new model(s) only. Earlier models' numbers come from the
archive. If you trained A1-only, use the second docstring line instead of the
first.

```
cd /gpfs/scrubbed/$USER/mathlib-ft
unset $(compgen -v CONDA_) _CE_CONDA _CE_M
bash repo/finetune/DocsOnly/meld_models.sh --submit
sbatch --export=ALL,MODELS=checkpoints/mv3_qwen8b_docsonly_ep2,OUT=docstring_eval_docsonly.json docs2_docstring_eval.slurm
# sbatch --export=ALL,MODELS="checkpoints/mv3_qwen8b_docsonly_ep2 checkpoints/mv3_qwen8b_a1only_ep2",OUT=docstring_eval_docsonly.json docs2_docstring_eval.slurm
squeue -u $USER
```

Success: two `Submitted batch job` lines. MELD finishes in minutes and the
docstring eval in about 0.5–1 h. Check with:
```
tail -15 logs/meld_eval_*.out
tail -15 logs/mv3_docstring_eval_docs2_*.out
ls -la results/meld_docsonly
```

---

## Step 8 — Collect everything in one command

```
cd /gpfs/scrubbed/$USER/mathlib-ft
bash repo/finetune/DocsOnly/collect_docsonly.sh 2>&1 | tee logs/collect_docsonly.log
```

Prints jobs and GPU-hours, the pre-flight verdict, the `[extra]`/`[docsonly]`
lines from the training log, the dev-set identity check, the main benchmark
with Δ vs Arm 1 and vs FrenzyMath-only, the MELD source of each model and
whether rescored ranks are **identical to the archive**, MELD tables (wrapped
and unwrapped), the paired tests labelled by model name, and the docstring eval.

**Paste the whole output back to Claude.**

---

## Step 9 — Archive (copies only)

```
cd /gpfs/scrubbed/$USER/mathlib-ft
mkdir -p /gpfs/projects/mathai/math2vec/experiments/$USER/DocsOnly
cp -v logs/preflight_docsonly.log logs/collect_docsonly.log logs/buildonly_docsonly.log logs/buildonly_a1only.log /gpfs/projects/mathai/math2vec/experiments/$USER/DocsOnly/
cp -v logs/mv3_qwen8b_docsonly_ep2_*.out /gpfs/projects/mathai/math2vec/experiments/$USER/DocsOnly/
cp -v checkpoints/mv3_qwen8b_docsonly_ep2/metrics.json /gpfs/projects/mathai/math2vec/experiments/$USER/DocsOnly/metrics_docsonly.json
mkdir -p /gpfs/projects/mathai/math2vec/experiments/$USER/DocsOnly/meld
cp -v results/meld_docsonly/*.json /gpfs/projects/mathai/math2vec/experiments/$USER/DocsOnly/meld/
cp -v docstring_eval_docsonly.json /gpfs/projects/mathai/math2vec/experiments/$USER/DocsOnly/
grep -h -E '^\[(extra|docsonly)\]' logs/mv3_qwen8b_docsonly_ep2_*.out > /gpfs/projects/mathai/math2vec/experiments/$USER/DocsOnly/extra_docsonly_lines.txt
ls -la /gpfs/projects/mathai/math2vec/experiments/$USER/DocsOnly
```

If A1-only ran, also:
```
cp -v logs/mv3_qwen8b_a1only_ep2_*.out /gpfs/projects/mathai/math2vec/experiments/$USER/DocsOnly/
cp -v checkpoints/mv3_qwen8b_a1only_ep2/metrics.json /gpfs/projects/mathai/math2vec/experiments/$USER/DocsOnly/metrics_a1only.json
```

**Suggested, not run:** once the results are in, free scratch by deleting the
intermediate checkpoints. Keep the final model for future MELD runs.
```
du -sh checkpoints/ckpt_mv3_qwen8b_docsonly_ep2
# rm -rf checkpoints/ckpt_mv3_qwen8b_docsonly_ep2
# rm -rf checkpoints/ckpt_mv3_qwen8b_a1only_ep2
```

---

## Cost and time ($0.90 / GPU-hour)

Calibrated on the three finished 8B runs. Elapsed time is about **3.40 h fixed**
(model load plus the baseline and post-train eval suites over the
133,621-document corpus) **+ 0.878 s per optimizer step**. That fits job 486429
(15,272 steps, 7.12 h) and 558955 (18,184 steps, 7.83 h), and predicts 558956
(15,594 steps) at 7.20 h against an actual 7.26 h.

| Job | Steps | GPU-h | Cost |
|---|---|---|---|
| **Docs-only training** | 5,094 | **~4.6** | ~$4.15 |
| A1-only training (optional) | 2,106 | ~3.9 | ~$3.50 |
| MELD, up to 7 models | — | ~0.1–0.3 | ~$0.20 |
| Docstring eval, 1–2 models | — | ~0.5–1 per model | ~$0.50–0.90 each |
| **Total, docs-only only** | | **~5.4** | **~$4.90** |
| Total, with A1-only | | ~10 | ~$9 |

**This is about 2 GPU-h above your 2–3 h guess.** Only ~1.2 h of the run is
training. The other ~3.4 h is the fixed eval suite every run does, and it
doesn't shrink with less data. Skipping it (`--skip_pair_type_eval`) would
change what `metrics.json` holds compared with the other runs, so it stays.

**Warm-up note (recipe held fixed on purpose):** 700 warm-up steps are 13.7%
of docs-only's 5,094 steps (Arm 1: 3.8%) and 33% of A1-only's 2,106. The LR is
constant after warm-up, so docs-only also gets ~72% fewer full-LR updates than
Arm 1. That is part of what "remove FrenzyMath" means. Keep it in mind if
docs-only comes out lower.

**Wall clock:** ~4.7 h of training, then under 1 h of evals.
