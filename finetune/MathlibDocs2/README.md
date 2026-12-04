# MathlibDocs2 fine-tuning experiment

Adds Mathlib's **definition docstrings** (25,459) and **"Main results" summary
bullets** (4,433) to the FrenzyMath + MathLibDocstrings recipe as
**training-only** data, in two arms that differ by exactly one source, and
compares all three models on MELD.

Target: Tillicum (UW Hyak), NVIDIA H200, Slurm.

**Status: complete.** Arm 1 raised MELD Recall@1 from 46.3 to **54.4**
(p = 0.0005); Arm 2 moved it −0.37 (p = 1.0000).

| Arm | RUN | EXTRA | Trains on |
|---|---|---|---|
| Baseline (reused, job `486429`) | `mv3_qwen8b_a1_ep2` | `MathLibDocstrings_v4.19.0.jsonl` | FrenzyMath + A1 |
| **Arm 1** | `mv3_qwen8b_docs2_ep2` | `extra_arm1_a1_defs_summaries.jsonl` | FrenzyMath + A1 + **definitions** + summaries |
| **Arm 2** | `mv3_qwen8b_docs2sum_ep2` | `extra_arm2_a1_summaries.jsonl` | FrenzyMath + A1 + summaries |

All three start from stock `Qwen/Qwen3-Embedding-8B`, use the identical recipe,
and share a byte-identical dev set. **Arm 1 minus Arm 2 is the definition
docstrings** — that is what makes the two-arm design worth its extra 7.3
GPU-hours. ~7.8 h and ~$7 per arm.

> **New to this experiment?** Read `experiments/MathlibDocs2/README.md` first —
> it explains what the arms are, what entered training, and how to read the
> results. This file is the operational how-to.
> **Running it step by step?** Use `RUNBOOK.md`, which is copy-pasteable with
> `$USER` as the only variable.

## Run order

```bash
# 0. bootstrap on a login node (editing / installs / data movement only)
cd /gpfs/scrubbed/$USER/mathlib-ft
git -C repo fetch origin && git -C repo checkout mathlibdocs2-experiment
cp repo/dataset/MathlibDocs2/extra_arm*.jsonl data/
cp repo/dataset/MathLibDocstrings/MathLibDocstrings_v4.19.0.jsonl data/
sha256sum -c repo/dataset/MathlibDocs2/SHA256SUMS

# 1. validate the EXTRA files with the trainer's own parser (seconds, no GPU)
python3 -I repo/finetune/MathlibDocs2/validate_extra.py \
  train_qwen_mnrl_multiview_v3_tg.py \
  data/extra_arm1_a1_defs_summaries.jsonl data/extra_arm2_a1_summaries.jsonl

# 2. pre-flight: register, overlap, MIRB (login node, ~5-15 min, no GPU)
python repo/finetune/MathlibDocs2/preflight.py 2>&1 | tee logs/preflight.log

# 3. smoke test -- debug QOS, ~15-25 min, proves the EXTRA path end to end
cp repo/finetune/MathlibDocs2/smoke.slurm .
sbatch --export=ALL,EXTRA=data/extra_arm1_a1_defs_summaries.jsonl smoke.slurm

# 4. the arms -- ~7.3-7.9 GPU-hours each, submit both, they run concurrently.
#    Arm 1 gets a longer wall clock than run.slurm's 12 h default for headroom.
sbatch --time=14:00:00 --export=ALL,RUN=mv3_qwen8b_docs2_ep2,EXTRA=data/extra_arm1_a1_defs_summaries.jsonl run.slurm
sbatch --export=ALL,RUN=mv3_qwen8b_docs2sum_ep2,EXTRA=data/extra_arm2_a1_summaries.jsonl run.slurm
```

`run.slurm` comes from `finetune/MathLibDocstrings/` and is **not modified by
this experiment** — see "Known wrinkles" for the two things that means you have
to do by hand.

If `--account=mathai` is rejected, take the account from
`sacctmgr -nP show assoc user=$USER format=account,qos` and add
`--account=<account>`. No script sets `--partition`; Tillicum assigns it.

## Files

| File | QOS | What it does |
|---|---|---|
| `RUNBOOK.md` | — | the 9-step copy-paste procedure, `$USER` the only variable |
| `build_mathlibdocs2.py` | none (CPU) | the extractor: builds the dataset from a Mathlib checkout |
| `extract_a1.py` | none (CPU) | re-extracts A1 so the arm files can carry it unchanged |
| `validate_extra.py` | none (CPU) | runs the trainer's own `extract_record` over an EXTRA file; must say PASS |
| `preflight.py` | none (login node) | (a) register, (b) overlap, (c) MIRB guard; exit 0 = clear, 1 = STOP, 2 = could not run |
| `smoke.slurm` | `debug` | 0.6B / 2k rows / 1 epoch sanity check; `EXTRA` selects the file |
| `docs2_docstring_eval.slurm` | `normal` | docstring eval over all three models in one job; `MODELS` parameterised |
| `collect_all.sh` | none (login node) | assembles every results table in one command; read-only |

Two Slurm scripts here duplicate ones in `finetune/MathLibDocstrings/`. That is
deliberate: the originals hardcode their model lists
(`smoke.slurm` pins `--extra_train_jsonl`, `docstring_eval.slurm` passes exactly
two models), and this experiment needs three models and a parameterised EXTRA.
Editing the originals would change the A1 experiment's recorded procedure, so
these are purely additive copies.

## How EXTRA is folded in

`--extra_train_jsonl` is applied **after** the module-level train/dev split
(seed 42), so the dev set and eval corpus are byte-identical with and without
it. Per `add_extra_train_records`:

- `concept_id` in dev → dropped (dev-target leak)
- `module_name` is a dev module → dropped (module-level leak)
- `concept_id` already in train → its English views are appended to that concept
- otherwise → new training-only concept

Counts print as a line starting `[extra]` and land in `metrics.json` under
`counts.extra_train`. Expect, for Arm 1: 45,267 read, 27,149 new training-only
concepts, 40,753 kept (90.0%). For Arm 2: 22,381 read, 6,433 new, 20,037 kept.

The arm files add their summary bullets to existing A1 records through
`views.nl_rephrasings`, a list the trainer's `extract_record` already reads into
`nl_views`. It never touches `views_by_name`, which is what evaluation uses, so
a bullet can only ever be training signal.

## Getting the results after the jobs finish

```bash
cd /gpfs/scrubbed/$USER/mathlib-ft

# 1. are they done?  (both arms share the job name mv3_qwen8b)
sacct -u $USER --format=JobID,JobName%24,State,Elapsed -X
grep -l "RUN=mv3_qwen8b_docs2_ep2" logs/*.out

# 2. MELD -- all six models in one job, ~2 min of GPU
sbatch --export=ALL,MODELS="stock_qwen8b=Qwen/Qwen3-Embedding-8B \
paper=checkpoints/mv3_qwen8b_paper_ep2 \
a1=checkpoints/mv3_qwen8b_a1_ep2 \
docs2_arm1=checkpoints/mv3_qwen8b_docs2_ep2 \
docs2_arm2=checkpoints/mv3_qwen8b_docs2sum_ep2" \
  meld_eval.slurm      # copied in from finetune/MathLibDocstrings/

# 3. docstring eval -- all three models in one job, ~2.9 GPU-hours
cp repo/finetune/MathlibDocs2/docs2_docstring_eval.slurm .
sbatch docs2_docstring_eval.slurm

# 4. every table at once (login node, no GPU, read-only, re-runnable)
bash repo/finetune/MathlibDocs2/collect_all.sh 2>&1 | tee logs/collect_all.log

# 5. archive to the backed-up project folder -- step 9 of RUNBOOK.md
```

`collect_all.sh` prints the **dev-set identity table** first: all three runs must
show the same `concepts_total` / `train` / `dev` / `n_dev_used` / `corpus_size`.
If they do not, the arms are not comparable and no delta below it means
anything. That is the one check worth reading before you believe any number.

## Reading the results

**MELD carries the verdict**, and the primary config is
`wrap=instruct|corpus=full|direction=fwd` — it matches how the models were
trained (`--wrap_query`, no `--wrap_doc`). `meld_compare.py` prints the paired
McNemar test and a bootstrap CI; those are the result, not the headline delta.
MELD has 270 queries, so one R@1 point is 2.7 queries, and the per-domain
breakdown is 30 queries per row — noise. Do not quote it.

The main NL → Lean benchmark **cannot see the definitions at all**: they are new
concepts and are absent from the dev corpus. A small drop there is the cost of
the register trade, not a failure. The docstring eval uses A1's docstrings,
which both arms inherit unchanged, so it does not measure the new data either.

## Known wrinkles

**`run.slurm` fails if conda is active in your shell.** `sbatch` exports the
submitting environment, so `CONDA_PREFIX` arrives set, Lmod refuses the module
with "Conda is already active", and `set -e` kills the job in ~3 seconds. This
is what killed MELD job `544761`. `meld_eval.slurm` and both Slurm scripts in
this directory clear it themselves; `run.slurm` does not, and this experiment
does not modify it. So clear it yourself before every `sbatch run.slurm`:

```bash
unset CONDA_PREFIX CONDA_DEFAULT_ENV CONDA_SHLVL CONDA_PROMPT_MODIFIER \
      CONDA_EXE CONDA_PYTHON_EXE _CE_CONDA _CE_M
```

**`run.slurm` keeps `--job-name=mv3_qwen8b`**, so both arms log to
`logs/mv3_qwen8b_<jobid>.out` and cannot be told apart by filename. Resolve the
right log by grepping for the `RUN=` line the script echoes, or override the
name on submission.

**`run.slurm` requests `--time=12:00:00`.** Arm 1's pre-run estimate was 8.5 h,
which left thin headroom, so the runbook passes `--time=14:00:00` on Arm 1's
sbatch line rather than editing the script. It actually finished in 7:49:48.

**Stale checkpoint names.** The baseline checkpoint on scratch is
`mv3_qwen8b_a1_ep2`, not `..._docstrings_ep2`: it was trained before the
A1 → MathLibDocstrings rename. Likewise the A1 data file was staged under its
old name `a1_kept_concepts_v4.19.0.jsonl`. Do not "correct" either path — copy
the file in under the name the scripts expect.

## Notes

- Scratch (`/gpfs/scrubbed`) is **not backed up** and is purged after 60 days
  without modification. Weights are not archived (`checkpoints/` is 1.5 TB and
  `/gpfs` runs near full); copy `metrics.json`, `results/meld/`, the Slurm logs
  and `collect_all.log` to
  `/gpfs/projects/mathai/math2vec/experiments/$USER/MathlibDocs2/` when done.
- `preflight.py` reports MIRB contamination but deliberately does **not** filter
  it. `hcju/leansearch_bench` is a corpus over all of Mathlib, not a held-out
  query set: 57.4% of the base training concepts are already in it. Filtering
  one arm of a controlled comparison would break the comparison without making
  MIRB clean. `--filter_mirb` is an explicit opt-in; `--skip_mirb` skips the
  126k-row download.
- Env is Python 3.12: `numpy==2.0.2` / `scipy==1.13.1` have no 3.13 wheels.
- `Qwen3-Embedding-0.6B` is cached alongside the 8B because the smoke test needs
  it and compute nodes may have no internet.
