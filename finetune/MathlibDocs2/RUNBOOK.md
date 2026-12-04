# MathlibDocs2 — Tillicum runbook

Two training arms plus evals, against the **FrenzyMath + A1** baseline that is
already on disk. Copy-paste into a fresh terminal ssh'd into Tillicum.

`$USER` resolves to your NetID on the cluster, so there is **nothing to edit** —
no placeholder to fill in.

> **This run is complete** (2026-12-03, jobs `558955` / `558956`). The results
> and what they mean are in `experiments/MathlibDocs2/README.md`; the
> operational overview, the files table and the known wrinkles are in
> `README.md` next to this file. Follow the steps below only to reproduce it.

**Copy-paste note.** Every block below is plain one-command-per-line, no loops
and no `$( )`, because copying rendered markdown mangles quotes (that is what
broke step 1 of the MELD runbook). Paste a whole block at a time; each line runs
on its own. If a line ever looks mangled, read the clean source on the cluster:

```
cat repo/finetune/MathlibDocs2/RUNBOOK.md
```

---

## Three things to know before you start

1. **The baseline is reused, not retrained.** `mv3_qwen8b_a1_ep2` (job 486429,
   Nov 16) is the comparison point. The trainer on this branch is byte-identical
   to the one that produced it, so a rerun would only burn 7 GPU-hours to
   reproduce a number we already have. Step 2 confirms the checkpoint is there.
2. **Scratch is purged after 60 days and the archive holds no weights.**
   `collect.sh --archive` copies metrics, runinfo and logs only. If a checkpoint
   is gone, the only way back is retraining it — there is no restore. Step 2
   checks this *before* anything is submitted.
3. **Never submit from a conda-activated shell.** `sbatch` exports your
   environment, so an active `CONDA_PREFIX` makes Lmod refuse the module load
   and `set -e` kills the job in about 3 seconds. That is exactly how MELD job
   544761 died. `run.slurm` does not guard against this, so every submit block
   below starts with an `unset` line. Do not skip it.

---

## Step 1 — Workspace, branch, and data

Gets the branch, stages both arm files into `data/`, and verifies their
checksums. Success: `sha256sum -c` prints `OK` twice.

```
cd /gpfs/scrubbed/$USER/mathlib-ft
git -C repo fetch origin
git -C repo checkout mathlibdocs2-experiment
git -C repo pull --ff-only
git -C repo log --oneline -1
cp repo/dataset/MathlibDocs2/extra_arm1_a1_defs_summaries.jsonl data/
cp repo/dataset/MathlibDocs2/extra_arm2_a1_summaries.jsonl data/
cp repo/finetune/MathLibDocstrings/run.slurm .
cp repo/finetune/MathLibDocstrings/meld_eval.slurm .
cp repo/finetune/MathlibDocs2/smoke.slurm .
cp repo/finetune/MathlibDocs2/docs2_docstring_eval.slurm .
grep extra_arm repo/dataset/MathlibDocs2/SHA256SUMS > data/docs2.sums
cd data
sha256sum -c docs2.sums
cd /gpfs/scrubbed/$USER/mathlib-ft
ls -la data/
```

Expected:

```
extra_arm1_a1_defs_summaries.jsonl: OK
extra_arm2_a1_summaries.jsonl: OK
```

**If a checksum fails**, stop. The file was corrupted in transit; re-copy it
from `repo/dataset/MathlibDocs2/` and try again.

---

## Step 2 — Confirm the checkpoints you are comparing against

Both baselines must exist *before* you spend anything. Success: four file
listings, no "No such file".

```
cd /gpfs/scrubbed/$USER/mathlib-ft
ls -la checkpoints/mv3_qwen8b_a1_ep2/config.json
ls -la checkpoints/mv3_qwen8b_a1_ep2/metrics.json
ls -la checkpoints/mv3_qwen8b_paper_ep2/config.json
ls -la checkpoints/mv3_qwen8b_paper_ep2/metrics.json
du -sh checkpoints/mv3_qwen8b_a1_ep2
du -sh checkpoints/mv3_qwen8b_paper_ep2
df -h /gpfs/scrubbed
```

Each checkpoint is about 15G. You need roughly **30G free** for the two new
arms.

**If `mv3_qwen8b_a1_ep2` is missing**, the experiment cannot proceed as
designed: that checkpoint *is* the baseline. Check the archive for its metrics

```
ls -la /gpfs/projects/mathai/math2vec/experiments/$USER/MathLibDocstrings/
```

and note that this gives you its **numbers** but not its **weights** — so MELD
and the docstring eval, which need to run the model, cannot be done against it.
Stop and tell Claude; retraining the baseline is a 7-GPU-hour decision that is
yours to make, not one to make by accident.

---

## Step 3 — Pre-flight (login node, CPU only, no GPU, ~5–15 min)

Three checks, each with its own stop rule. Nothing here costs GPU time, and it
is the last chance to catch a bad dataset before ~16 GPU-hours.

```
cd /gpfs/scrubbed/$USER/mathlib-ft
module load conda/Miniforge3-25.3.1-3
conda activate /gpfs/scrubbed/$USER/conda-envs/mathlib-ft
export HF_HOME=/gpfs/scrubbed/$USER/hf_cache
python repo/finetune/MathlibDocs2/preflight.py 2>&1 | tee logs/preflight.log
```

It prints a summary block at the end and exits non-zero if anything says STOP.

| Check | What it tests | Stop rule |
|---|---|---|
| **(a) register** | LaTeX share, "i.e." share and median word count, base NL vs the new rows | WARN (judgement call) if the new rows look like the base NL on all three — the register difference is the mechanism we are betting on |
| **(b) overlap** | do the new English rows restate English the base already has | **STOP** if the near-duplicate share is over 5% |
| **(c) MIRB guard** | are the arm concepts targets in `hcju/leansearch_bench` | **STOP** only if the overlap is *arm-specific*; see below |

**What (c) will almost certainly tell you, and why it is not a blocker.**
`hcju/leansearch_bench` is a **126,208-row corpus over all of Mathlib**, not a
held-out query set. Measured here before you run it: **56.3%** of A1's 18,747
concepts are already in it — and A1 *is* the baseline. The new rows add only
**487** (Arm 1) and **486** (Arm 2) on top of that.

So filtering the arms would not make MIRB clean; it would only make the arms
differ from the baseline by two things at once — the new data *and* a filter the
baseline never had — which breaks the one controlled comparison this experiment
rests on. The script therefore **reports and does not filter**, and prints its
reasoning. The honest conclusion is that MIRB was never a clean benchmark for
any Math2Vec model trained on MathlibViews, including the released one. Do not
quote it as held-out. (`--filter_mirb` exists if you ever want the filtered
copies anyway.)

**If (b) says STOP**, do not submit. Paste the output back to Claude.

---

## Step 4 — Smoke test with the Arm 1 file (debug QOS, 1 GPU, ~15–25 min)

Proves the `--extra_train_jsonl` path works for the real arm file before
committing the real hours. **Its metrics are meaningless** (0.6B model, 2,000
base rows, 1 epoch) — read only the `[extra]` line and the PASS/FAIL lines.

```
cd /gpfs/scrubbed/$USER/mathlib-ft
unset CONDA_PREFIX CONDA_DEFAULT_ENV CONDA_SHLVL CONDA_PROMPT_MODIFIER CONDA_EXE CONDA_PYTHON_EXE _CE_CONDA _CE_M
sbatch --export=ALL,EXTRA=data/extra_arm1_a1_defs_summaries.jsonl smoke.slurm
squeue -u $USER
```

Watch it, then read the result:

```
cd /gpfs/scrubbed/$USER/mathlib-ft
squeue -u $USER
ls -t logs/mv3_smoke_docs2_*.out | head -1
tail -40 logs/mv3_smoke_docs2_*.out
grep extra logs/mv3_smoke_docs2_*.out
```

**Success** is a line like

```
[extra] extra_in=45267, drop_dev_id=..., drop_dev_module=..., merged_into_train=..., nl_views_added=..., new_train_only=...
```

with `extra_in=45267` and both PASS lines. `extra_in` must equal the arm file's
record count exactly.

**If `extra_in` is 0 or the `[extra]` line is missing**, the EXTRA path did not
load — stop and paste the log back. **If the job dies in ~3 seconds**, you
skipped the `unset` line; `tail` the log, you will see "Conda is already active".

The merged/new counts here are **not** the real-run numbers (`--max_rows 2000`
makes the base split tiny). Only `extra_in` and "nothing errored" matter.

---

## Step 5 — Submit both arms (~8.5 and ~7.3 GPU-hours)

Both at once; `normal` QOS allows 16 GPUs for 24 h, so they run concurrently.
Arm 1 gets `--time=14:00:00` on the sbatch line — its estimate is 8.5 h and
`run.slurm`'s built-in limit is 12 h, which would fit, but a timeout at hour 12
throws away all 12 GPU-hours, and unused time is not billed. Arm 2 uses the
default.

```
cd /gpfs/scrubbed/$USER/mathlib-ft
unset CONDA_PREFIX CONDA_DEFAULT_ENV CONDA_SHLVL CONDA_PROMPT_MODIFIER CONDA_EXE CONDA_PYTHON_EXE _CE_CONDA _CE_M
sbatch --time=14:00:00 --export=ALL,RUN=mv3_qwen8b_docs2_ep2,EXTRA=data/extra_arm1_a1_defs_summaries.jsonl run.slurm
sbatch --export=ALL,RUN=mv3_qwen8b_docs2sum_ep2,EXTRA=data/extra_arm2_a1_summaries.jsonl run.slurm
squeue -u $USER
```

No baseline rerun: the trainer, `run.slurm` and the base data are unchanged
since job 486429, so `mv3_qwen8b_a1_ep2` is reused as-is. The dev-set identity
block in step 8 is the final check on that, and it is the thing that decides.

**You can log off now.** The jobs keep running. Check back in about 9 hours.

> If `--account=mathai` is rejected, add `--account=<account>` to each `sbatch`
> line. `sacctmgr -nP show assoc user=$USER format=account,qos` lists yours.

---

## Step 6 — Monitor

```
cd /gpfs/scrubbed/$USER/mathlib-ft
squeue -u $USER
sacct -u $USER -X -o JobID,JobName,State,Elapsed,Start --starttime today
ls -t logs/mv3_qwen8b_*.out | head -4
tail -20 logs/mv3_qwen8b_*.out
```

**Healthy** looks like: `State=RUNNING`, a steadily advancing step/loss line in
the log, `Elapsed` climbing toward 8–9 h for Arm 1 and 7–8 h for Arm 2.

**Failure looks like:**

| Symptom | Cause |
|---|---|
| dies in ~3 s, log says "Conda is already active" | you skipped the `unset` line in step 5 |
| `State=FAILED`, `CUDA out of memory` | not expected at batch 16 / len 128; paste the log back |
| `State=TIMEOUT` or `CANCELLED DUE TO TIME LIMIT` | ran past the limit; the checkpoint is incomplete and the arm must be resubmitted |
| `State=PENDING` for hours | queue is busy; `squeue -u $USER --start` estimates a start time |
| no `[extra]` line in the log | EXTRA did not load — the arm is training on base data only, so **kill it** and stop |

That last one is worth one explicit check per arm as soon as they start, because
it silently invalidates the whole run:

```
cd /gpfs/scrubbed/$USER/mathlib-ft
grep extra logs/mv3_qwen8b_*.out
```

---

## Step 7 — Evals, after **both** arms show COMPLETED

Confirm first, then submit the two eval jobs. Both are no-training.

```
cd /gpfs/scrubbed/$USER/mathlib-ft
sacct -u $USER -X -o JobID,JobName,State,Elapsed --starttime $(date -d '2 days ago' +%Y-%m-%d)
ls -la checkpoints/mv3_qwen8b_docs2_ep2/metrics.json
ls -la checkpoints/mv3_qwen8b_docs2sum_ep2/metrics.json
```

MELD needs its two data files present (they should be, from Dec 1):

```
cd /gpfs/scrubbed/$USER/mathlib-ft
ls -la data/meld
```

If that directory is empty or missing, download it on the **login node**:

```
cd /gpfs/scrubbed/$USER/mathlib-ft
module load conda/Miniforge3-25.3.1-3
conda activate /gpfs/scrubbed/$USER/conda-envs/mathlib-ft
export HF_HOME=/gpfs/scrubbed/$USER/hf_cache
huggingface-cli download uw-math-ai/MELD-dataset adversarial_theorem_pairs_2.json --repo-type dataset --local-dir data/meld
huggingface-cli download uw-math-ai/MELD-dataset distractors_all.json --repo-type dataset --local-dir data/meld
ls -la data/meld
```

Now submit both eval jobs. One MELD job scores all five models under one
protocol, which is the point — every row comes from the same run.

```
cd /gpfs/scrubbed/$USER/mathlib-ft
unset CONDA_PREFIX CONDA_DEFAULT_ENV CONDA_SHLVL CONDA_PROMPT_MODIFIER CONDA_EXE CONDA_PYTHON_EXE _CE_CONDA _CE_M
sbatch --export=ALL,MODELS="stock_qwen8b=Qwen/Qwen3-Embedding-8B paper=checkpoints/mv3_qwen8b_paper_ep2 a1=checkpoints/mv3_qwen8b_a1_ep2 docs2_arm1=checkpoints/mv3_qwen8b_docs2_ep2 docs2_arm2=checkpoints/mv3_qwen8b_docs2sum_ep2" meld_eval.slurm
sbatch docs2_docstring_eval.slurm
squeue -u $USER
```

MELD takes a few minutes (the Dec 1 job did three models in 81 seconds). The
docstring eval encodes a ~133k-document corpus for each of three models, so
allow roughly 1–2 hours.

A free bonus: MELD re-scores the A1 arm under label `a1`, while Dec 1's run for
the same model is still in `results/meld/docstrings.json`. Those two should
match almost exactly — a reproducibility check that costs nothing.

```
cd /gpfs/scrubbed/$USER/mathlib-ft
ls -la results/meld
tail -30 logs/meld_eval_*.out
tail -40 logs/mv3_docstring_eval_docs2_*.out
```

---

## Step 8 — Collect everything in one command

Writes the `runinfo.json` sidecars, then prints jobs and GPU-hours, the
pre-flight log, the `[extra]` counts, the main benchmark with the **dev-set
identity check**, the MELD tables under both protocols, all three paired tests,
and the docstring eval.

```
cd /gpfs/scrubbed/$USER/mathlib-ft
bash repo/finetune/MathLibDocstrings/collect.sh mv3_qwen8b_a1_ep2 mv3_qwen8b_docs2_ep2 mv3_qwen8b_docs2sum_ep2
bash repo/finetune/MathlibDocs2/collect_all.sh 2>&1 | tee logs/collect_all.log
```

**Paste the whole output of that last command back to Claude.** That is
everything needed for the summary and the experiment write-up.

The one thing to read yourself before anything else: the **dev-set identity
table**. If `concepts_total`, `train`, `dev`, `n_dev_used` and `corpus_size` are
not identical across all three runs, the arms are not comparable and the
main-benchmark deltas mean nothing — that finding outranks every other number
in the report.

---

## Step 9 — Archive

Copies metrics, runinfo and logs to the backed-up project folder. Only ever
copies; never deletes. **Weights stay on scratch** — they are too big to
archive, which is why step 2 matters.

```
cd /gpfs/scrubbed/$USER/mathlib-ft
mkdir -p /gpfs/projects/mathai/math2vec/experiments/$USER/MathlibDocs2
cp -v logs/preflight.log /gpfs/projects/mathai/math2vec/experiments/$USER/MathlibDocs2/
cp -v logs/collect_all.log /gpfs/projects/mathai/math2vec/experiments/$USER/MathlibDocs2/
cp -rv results/meld /gpfs/projects/mathai/math2vec/experiments/$USER/MathlibDocs2/
cp -v docstring_eval_docs2.json /gpfs/projects/mathai/math2vec/experiments/$USER/MathlibDocs2/
cp -v checkpoints/mv3_qwen8b_docs2_ep2/metrics.json /gpfs/projects/mathai/math2vec/experiments/$USER/MathlibDocs2/metrics_docs2_arm1.json
cp -v checkpoints/mv3_qwen8b_docs2sum_ep2/metrics.json /gpfs/projects/mathai/math2vec/experiments/$USER/MathlibDocs2/metrics_docs2_arm2.json
cp -v checkpoints/mv3_qwen8b_a1_ep2/metrics.json /gpfs/projects/mathai/math2vec/experiments/$USER/MathlibDocs2/metrics_a1_baseline.json
ls -lR /gpfs/projects/mathai/math2vec/experiments/$USER/MathlibDocs2
```

---

## Cost and time

GPU-hours at **$0.90** each. The training estimates are calibrated on job
486429, which trained 122,181 concepts in 15,274 steps and 7.12 GPU-hours
(1.68 s/step).

| Step | Why that many steps | GPU-h | Cost |
|---|---|---|---|
| Smoke (Arm 1) | 0.6B model, 2k rows, 1 epoch | ~0.3 | ~$0.27 |
| **Arm 1** | 25,631 new concepts → ~145k fit → 18,158 steps | **~8.5** | ~$7.65 |
| **Arm 2** | 2,745 new concepts → ~125k fit → 15,582 steps | **~7.3** | ~$6.57 |
| MELD, 5 models | no training; 1,081 short statements | ~0.2 | ~$0.18 |
| Docstring eval, 3 models | no training; ~133k-doc corpus × 3 | ~1.5 | ~$1.35 |
| **Total** | | **~17.8** | **~$16** |

The Arm 1 estimate is insensitive to the dev-module drop rate: 8.39 GPU-h at a
15% drop, 8.61 at 0%. Baseline reuse saves a further ~7.1 GPU-hours (~$6.40).

**Wall clock:** the arms run concurrently, so about **9 hours** for both, then
~2 hours of evals. Roughly half a day, most of it unattended.

---

## What this experiment can and cannot show

- The **main NL → Lean benchmark cannot see the definitions at all** — they are
  new concepts, absent from the dev corpus. Expect it to move very little, and
  do not read a small drop as a failure. That is the same blind spot that made
  A1 look like a regression (−0.8 points) while it was in fact worth +7.7 on
  docstring-style retrieval and +7.0 on MELD.
- The **docstring eval** uses A1's docstrings, which both arms inherit
  unchanged, so it does not measure the new definitions either.
- **MELD carries the verdict.** It is the only eval here whose register
  (cross-subfield prose) matches what the new data adds.
- **Arm 1 vs Arm 2** is the informative contrast: Arm 2 adds only the 4,433
  summary bullets, Arm 1 adds those plus 25,459 definition docstrings. If Arm 1
  beats Arm 2, the definitions earned their 26,520 records.
- One seed, one run per arm, and per-domain MELD numbers are noise at 30 queries
  per domain. Do not quote them.
