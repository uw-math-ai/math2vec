# Runbook — MELD evaluation of the MathLibDocstrings arms

Scores three models on **MELD** (`uw-math-ai/MELD-dataset`) and answers one
question: **does adding MathLibDocstrings to the FrenzyMath training data help the
model recognise that two statements of the same fact, written in two subfields'
dialects, are equivalent?**

No training. Paste each block into a fresh terminal in order. The only thing to
substitute is your NetID in step 0.

---

## What is being compared

| row | model | why it is here |
|---|---|---|
| control | stock `Qwen/Qwen3-Embedding-8B` | off-the-shelf starting point |
| original | `mv3_qwen8b_paper_ep2` (job 486428) | FrenzyMath only — **the fair comparison** |
| + MathLibDocstrings | `mv3_qwen8b_docstrings_ep2` (job 486429) | FrenzyMath + MathLibDocstrings |

The base-only arm is the right baseline because it shares the +docstrings arm's
exact recipe, seed and dev split — the two differ by one dataset and nothing
else. The released `uw-math-ai/Math2Vec-Embedding-8B` was trained on a different
recipe, so a delta against it would confound the dataset with everything else;
add it as a fourth row only as a curiosity (see step 4).

### Three things to know before you start

1. **There is no stored MELD result in this repo for any checkpoint.** Every
   branch was checked: no MELD data, no MELD eval script, no MELD numbers. So
   the base-only arm is **re-scored** here rather than quoted. That is not a
   retrain — MELD is 1,081 short statements, about a minute of GPU per model
   after load — and it is what makes the paired test below possible.
2. **The published stock-Qwen numbers (R@1 17.0, R@5 47.8, mean rank 16.1) come
   from the paper, not from this repo**, and the protocol behind them is not
   recorded anywhere here. So `meld_eval.py` scores every model under all eight
   plausible protocols and `meld_compare.py` reports which one comes closest to
   those numbers. Our three-model comparison is internally valid regardless,
   because all three are scored identically.
3. **The archive holds metrics and logs, not weights.** `collect.sh --archive`
   deliberately leaves the 8B checkpoints on scratch. Scratch is purged after 60
   days; the runs finished 2026-11-18, so they should still be there — step 1
   checks. If a checkpoint is gone it cannot be restored, only retrained
   (~8–10 GPU-hours per arm).

---

## Step 0 — Log in

Opens a session on a Tillicum login node. Success: a shell prompt on a `login`
host.

```bash
ssh YOUR_NETID@tillicum.hyak.uw.edu
```

> Login nodes are for editing, installs and data movement only. Nothing below
> touches a GPU until step 4, which is the one `sbatch`.

---

## Step 1 — Workspace, branch, and confirm the checkpoints exist

Pulls the new branch into the existing workspace, stages the MELD scripts, and
checks both checkpoints are still on scratch. Success: `=== CHECKPOINTS ===`
lists two directories each containing `config.json`, and you see
`BOTH CHECKPOINTS PRESENT`.

```bash
cd /gpfs/scrubbed/$USER/mathlib-ft && \
git -C repo fetch origin meld-eval-a1-arms && \
git -C repo checkout meld-eval-a1-arms && \
git -C repo pull --ff-only && \
cp repo/finetune/MathLibDocstrings/meld_eval.slurm . && \
mkdir -p logs data/meld results/meld && \
echo "repo at $(git -C repo rev-parse --short HEAD) on $(git -C repo rev-parse --abbrev-ref HEAD)" && \
echo "=== CHECKPOINTS ===" && \
for c in checkpoints/mv3_qwen8b_paper_ep2 checkpoints/mv3_qwen8b_docstrings_ep2; do
  if [ -f "$c/config.json" ]; then
    echo "OK   $c  ($(du -sh "$c" | cut -f1))"
  else
    echo "MISSING  $c"
  fi
done && \
if [ -f checkpoints/mv3_qwen8b_paper_ep2/config.json ] && \
   [ -f checkpoints/mv3_qwen8b_docstrings_ep2/config.json ]; then
  echo "BOTH CHECKPOINTS PRESENT"
else
  echo "AT LEAST ONE CHECKPOINT IS GONE -- see 'If a checkpoint is missing' below"
fi
```

### If a checkpoint is missing

The archive has no weights, so there is nothing to restore. Confirm what the
archive does hold, then decide:

```bash
ls -la /gpfs/projects/mathai/math2vec/experiments/$USER/MathLibDocstrings/*/
```

You will see `metrics.json`, `runinfo.json` and the run log — no model files.
Options, in order of cost:

- **Only the stock control is wanted** → run step 4 with
  `MODELS="stock_qwen8b=Qwen/Qwen3-Embedding-8B"` and skip the arm comparison.
- **An arm must come back** → resubmit that arm's training from
  `finetune/MathLibDocstrings/run.slurm` (~8–10 GPU-hours). Ask before spending
  that; it is 20× the cost of this whole evaluation.

---

## Step 2 — Download MELD (login node, no GPU)

Fetches the two MELD JSON files into the workspace so the compute node never
needs the network. Success: both files listed, and
`270 pairs / 541 distractors`.

```bash
cd /gpfs/scrubbed/$USER/mathlib-ft && \
module load conda/Miniforge3-25.3.1-3 && \
set +u; conda activate /gpfs/scrubbed/$USER/conda-envs/mathlib-ft; set -u && \
export HF_HOME=/gpfs/scrubbed/$USER/hf_cache && \
huggingface-cli download uw-math-ai/MELD-dataset \
  adversarial_theorem_pairs_2.json distractors_all.json \
  --repo-type dataset --local-dir data/meld && \
ls -la data/meld && \
python3 -c "
import json
d=json.load(open('data/meld/adversarial_theorem_pairs_2.json'))
x=json.load(open('data/meld/distractors_all.json'))
print(f\"{len(d['pairs'])} pairs / {sum(len(v) for v in x.values())} distractors / {len(x)} framings\")
p=d['pairs'][0]
print('example pair', p['id'], '|', p['domain'], '|', p['topic'])
print('  ', p['entry_1']['framing'], '->', p['entry_1']['statement'][:90])
print('  ', p['entry_2']['framing'], '->', p['entry_2']['statement'][:90])
"
```

---

## Step 3 — Confirm the stock model is cached

The control row needs `Qwen/Qwen3-Embedding-8B` on disk; it was cached for the
training runs. Success: `cached` and a size of roughly 30 GB.

```bash
cd /gpfs/scrubbed/$USER/mathlib-ft && \
export HF_HOME=/gpfs/scrubbed/$USER/hf_cache && \
if [ -d "$HF_HOME/hub/models--Qwen--Qwen3-Embedding-8B" ]; then
  echo "cached: $(du -sh $HF_HOME/hub/models--Qwen--Qwen3-Embedding-8B | cut -f1)"
else
  echo "not cached -- downloading now (login node, ~30 GB)"
  huggingface-cli download Qwen/Qwen3-Embedding-8B
fi
```

---

## Step 4 — Submit the job (**this is the only GPU spend**)

One job, one GPU, scores all three models under one protocol. Success: a job id
is printed and `squeue` shows the job `PD` (queued) or `R` (running).

```bash
cd /gpfs/scrubbed/$USER/mathlib-ft && \
sbatch meld_eval.slurm && \
squeue -u $USER -o "%.10i %.12j %.8T %.10M %.6D %R"
```

Variants, if wanted:

```bash
# control only (if an arm's checkpoint is gone)
sbatch --export=ALL,MODELS="stock_qwen8b=Qwen/Qwen3-Embedding-8B" meld_eval.slurm

# add the released model as a fourth row (different recipe -- read as a curiosity)
sbatch --export=ALL,MODELS="stock_qwen8b=Qwen/Qwen3-Embedding-8B \
paper=checkpoints/mv3_qwen8b_paper_ep2 \
docstrings=checkpoints/mv3_qwen8b_docstrings_ep2 \
released=uw-math-ai/Math2Vec-Embedding-8B" meld_eval.slurm

# stop truncating at the training length (MELD statements are long LaTeX)
sbatch --export=ALL,MAX_SEQ_LEN=512 meld_eval.slurm

# if the 'mathai' account is rejected, use the account from `sacctmgr`
sbatch --account=<account> meld_eval.slurm
```

> `MAX_SEQ_LEN` defaults to **128** to match the training recipe. The job log
> prints what fraction of statements that truncates. If it is high, rerun with
> `MAX_SEQ_LEN=512` and compare — truncation is applied identically to all three
> models, so the comparison stays fair either way, but a heavily truncated run
> says less about the models.

---

## Step 5 — Monitor

Watch the queue, then the log. Success: `State=COMPLETED, ExitCode=0:0` and
three JSON files in `results/meld/`.

```bash
# queue state
squeue -u $USER -o "%.10i %.12j %.8T %.10M %.20R"

# live log (newest meld_eval log); Ctrl-C to stop watching, the job keeps running
tail -f $(ls -t /gpfs/scrubbed/$USER/mathlib-ft/logs/meld_eval_*.out | head -1)

# when it is no longer in squeue, check how it ended
sacct -u $USER --name=meld_eval --format=JobID,JobName,State,ExitCode,Elapsed,AllocTRES%40 | tail -5
```

What a healthy log looks like: `pre-flight checks passed`, then a
`MELD: 270 pairs, 541 distractors` line, then per model a `[tokens]` truncation
line and eight config lines with `<-- PRIMARY` on one of them.

---

## Step 6 — Print the table and the paired test (login node, no GPU)

Prints the comparison table, the protocol check, and the paired significance
test. Success: a Markdown table with three model rows plus a delta row, then a
McNemar p-value and a bootstrap CI.

```bash
cd /gpfs/scrubbed/$USER/mathlib-ft && \
python3 repo/finetune/MathLibDocstrings/meld_compare.py \
  --results results/meld --markdown 2>&1 | tee logs/meld_compare.txt
```

### How to read it

- **The delta row is not the answer.** MELD has 270 queries, so one R@1 point is
  2.7 queries. The **bootstrap 95% CI** and the **McNemar p** decide whether a
  delta is real. If the CI contains 0, the honest conclusion is "no detectable
  change", however large the point estimate looks.
- **The protocol check** shows all eight configs for the control against the
  published stock numbers. If every config is far off, the paper used a protocol
  we cannot reconstruct — which does not weaken the three-model comparison,
  since all three were scored identically.
- **Expect MELD to be hard.** Positives share few tokens by construction and
  distractors are lexically close but false. Low absolute numbers are the
  benchmark working as designed, not a broken run.
- **Remember what MathLibDocstrings did to the main benchmark**: it cost ~0.8
  points of in-register Recall@1 while gaining 7.7 points on docstring-register
  queries (`experiments/MathLibDocstrings/README.md`, §9.7–9.8). MELD is a third
  register again — cross-subfield prose. A flat MELD result is a genuine finding,
  not a failed run.

---

## Step 7 — Archive the results

Copies the result JSONs, the printed table and the job log to the shared project
folder. Success: the files are listed under the archive path. Copy only — nothing
is deleted or overwritten outside your own folders.

```bash
cd /gpfs/scrubbed/$USER/mathlib-ft && \
DEST=/gpfs/projects/mathai/math2vec/experiments/$USER/MathLibDocstrings/meld && \
mkdir -p "$DEST" && \
cp -v results/meld/*.json "$DEST"/ && \
cp -v logs/meld_compare.txt "$DEST"/ 2>/dev/null; \
cp -v $(ls -t logs/meld_eval_*.out | head -1) "$DEST"/ && \
ls -la "$DEST"
```

---

## Cost and time

| item | GPUs | wall clock | GPU-hours |
|---|---|---|---|
| Steps 1–3 (login node: branch, MELD download, cache check) | 0 | ~2 min | **0** |
| Step 4 job — 3 × 8B models on 1,081 statements | 1 | 20–30 min | **~0.4–0.5** |
| Steps 6–7 (login node: table, test, archive) | 0 | ~1 min | **0** |
| **total** | | | **~0.5 GPU-hours** |

Most of that is loading three 8B checkpoints from GPFS; the encoding itself is
about a minute per model. The `--time=01:30:00` request is deliberate headroom —
Slurm bills elapsed time, not the request.

For scale: each training arm was **8–10 GPU-hours**, so this whole evaluation
costs about **5%** of one arm. If a checkpoint has been purged, retraining it
costs ~20× this entire runbook — which is why step 1 checks before anything is
submitted.

---

## Files this adds

| file | role |
|---|---|
| `finetune/MathLibDocstrings/meld_eval.py` | GPU: scores models on MELD, writes per-query ranks |
| `finetune/MathLibDocstrings/meld_compare.py` | CPU: table, protocol check, McNemar + bootstrap |
| `finetune/MathLibDocstrings/meld_eval.slurm` | one job, models passed via `MODELS` |
| `finetune/MathLibDocstrings/RUNBOOK_MELD.md` | this file |

Results (`results/meld/*.json`) stay on scratch and in the project archive. They
are not committed.
