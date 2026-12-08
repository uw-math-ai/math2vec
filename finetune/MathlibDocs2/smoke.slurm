#!/bin/bash
# ---------------------------------------------------------------------------
# SMOKE TEST for MathlibDocs2. debug QOS, 1 GPU, ~15-25 min.
# Proves one arm's EXTRA file loads through --extra_train_jsonl end to end
# before spending ~16 GPU-hours on the two real arms.
#
# Why this file exists alongside finetune/MathLibDocstrings/smoke.slurm: that
# one hardcodes the A1 file. This one takes EXTRA as a variable, so the same
# script can smoke either arm, and it clears a stale conda env before the
# module load (see the note below).
#
# ITS METRICS ARE MEANINGLESS: 0.6B model, 2k base rows, 1 epoch. Read the
# [extra] counts and the PASS/FAIL lines, nothing else. The [extra] counts are
# the point: they pin down how many records really enter training, which is
# what the GPU-hour estimate is built from.
#
#   sbatch --export=ALL,EXTRA=data/extra_arm1_a1_defs_summaries.jsonl smoke.slurm
#   sbatch --account=<account> --export=ALL,EXTRA=... smoke.slurm   # if rejected
# ---------------------------------------------------------------------------
#SBATCH --job-name=mv3_smoke_docs2
#SBATCH --account=mathai
#SBATCH --qos=debug
#SBATCH --gpus=1
#SBATCH --cpus-per-task=4
#SBATCH --mem=64G
#SBATCH --time=00:50:00
#SBATCH -o logs/%x_%j.out

set -euo pipefail

cd /gpfs/scrubbed/$USER/mathlib-ft

# sbatch exports the submitting shell's environment, so if conda was active
# when you ran sbatch, CONDA_PREFIX arrives set, Lmod refuses the module with
# "Conda is already active", and set -e kills the job in about 3 seconds.
# That is what happened to MELD job 544761. Clear it and start clean.
if [ -n "${CONDA_PREFIX:-}" ]; then
  echo "conda was active in the submitting shell; clearing it for a clean load"
  unset CONDA_PREFIX CONDA_DEFAULT_ENV CONDA_SHLVL CONDA_PROMPT_MODIFIER CONDA_EXE
  unset CONDA_PYTHON_EXE _CE_CONDA _CE_M
fi
module load conda/Miniforge3-25.3.1-3
set +u; conda activate /gpfs/scrubbed/$USER/conda-envs/mathlib-ft; set -u
echo "python: $(command -v python)"

export HF_HOME=/gpfs/scrubbed/$USER/hf_cache
export HF_DATASETS_CACHE=$HF_HOME/datasets
export TRANSFORMERS_CACHE=$HF_HOME/transformers
export HUGGINGFACE_HUB_CACHE=$HF_HOME/hub
export TORCH_HOME=$HF_HOME/torch
export XDG_CACHE_HOME=$HF_HOME
export TMPDIR=/gpfs/scrubbed/$USER/tmp
export TOKENIZERS_PARALLELISM=false
mkdir -p "$HF_HOME" "$HF_DATASETS_CACHE" "$TRANSFORMERS_CACHE" \
         "$HUGGINGFACE_HUB_CACHE" "$TORCH_HOME" "$TMPDIR" logs

DATA=${DATA:-data/MathlibViews.jsonl}
EXTRA=${EXTRA:-data/extra_arm1_a1_defs_summaries.jsonl}
RUN=${RUN:-smoke_docs2}
LOG=logs/${SLURM_JOB_NAME}_${SLURM_JOB_ID}.out

echo "=== node $(hostname) | job $SLURM_JOB_ID | $(date) ==="
echo "DATA=$DATA EXTRA=$EXTRA RUN=$RUN"
nvidia-smi --query-gpu=name,memory.total --format=csv,noheader

if [ ! -f "$EXTRA" ]; then
  echo "FATAL: EXTRA file $EXTRA not found. Copy the arm files into data/ first." >&2
  exit 1
fi

# Paper-recipe flags; only model, rows and epochs are reduced.
python train_qwen_mnrl_multiview_v3_tg.py \
  --device cuda \
  --local_jsonl "$DATA" \
  --extra_train_jsonl "$EXTRA" \
  --model_name Qwen/Qwen3-Embedding-0.6B \
  --max_rows 2000 \
  --epochs 1 \
  --wrap_query \
  --batch_size 16 \
  --max_seq_len 128 \
  --warmup_steps 700 \
  --n_hard_negs 1000 \
  --eval_batch_size 8 \
  --pair_loss_batch_size 16 \
  --output_dir checkpoints/$RUN \
  --checkpoint_dir checkpoints/ckpt_$RUN

echo
echo "=== SMOKE CHECKS ==="
if grep -q '^\[extra\]' "$LOG"; then
  echo "PASS: [extra] line present"; grep -m1 '^\[extra\]' "$LOG"
else
  echo "FAIL: no [extra] line -- extra data was not loaded"
fi
if [ -f "checkpoints/$RUN/metrics.json" ]; then
  echo "PASS: metrics.json written"
  python -c "import json;d=json.load(open('checkpoints/$RUN/metrics.json'));print('counts.extra_train =',json.dumps(d['counts']['extra_train'],indent=2))"
else
  echo "FAIL: no metrics.json"
fi
echo
echo "NOTE: --max_rows 2000 means the base split here is tiny, so merged/new"
echo "counts are NOT the real-run numbers. What matters is that extra_in equals"
echo "the arm file's record count and that nothing errored."
echo "=== finished $(date) ==="
