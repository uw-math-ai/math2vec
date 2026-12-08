#!/bin/bash
# ---------------------------------------------------------------------------
# Docstring-style retrieval for the MathlibDocs2 arms. No training. One GPU.
#
# Why this file exists alongside finetune/MathLibDocstrings/docstring_eval.slurm:
# that one passes exactly two models (--models "$PAPER" "$DOCSTRINGS_MODEL").
# This experiment has three (the A1 baseline plus two arms), so MODELS is a
# variable here, scored in one job instead of two. It also clears a stale conda
# env before the module load, which the older script does not.
#
#   sbatch docs2_docstring_eval.slurm
#   sbatch --export=ALL,MODELS="checkpoints/a checkpoints/b" docs2_docstring_eval.slurm
#
# MODEL ORDER MATTERS. docstring_eval.py replays settings from the FIRST
# model's metrics.json, and its automatic COMPARISON/VERDICT block compares the
# first two models only. Put the baseline first and Arm 1 second; every model's
# numbers still land in the table and the JSON.
# ---------------------------------------------------------------------------
#SBATCH --job-name=mv3_docstring_eval_docs2
#SBATCH --account=mathai
#SBATCH --qos=normal
#SBATCH --gpus=1
#SBATCH --cpus-per-task=4
#SBATCH --mem=64G
#SBATCH --time=04:00:00
#SBATCH -o logs/%x_%j.out

set -euo pipefail

cd /gpfs/scrubbed/$USER/mathlib-ft

# See the note in finetune/MathlibDocs2/smoke.slurm: a conda env active in the
# submitting shell makes Lmod refuse the module and set -e kills the job in
# seconds. That is what happened to MELD job 544761.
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
mkdir -p "$TMPDIR" logs

MODELS=${MODELS:-"checkpoints/mv3_qwen8b_a1_ep2 \
checkpoints/mv3_qwen8b_docs2_ep2 \
checkpoints/mv3_qwen8b_docs2sum_ep2"}
OUT=${OUT:-docstring_eval_docs2.json}

echo "=== node $(hostname) | job $SLURM_JOB_ID | $(date) ==="
echo "MODELS=$MODELS"
echo "OUT=$OUT"
nvidia-smi --query-gpu=name,memory.total --format=csv,noheader

# Fail before loading an 8B model rather than halfway through.
for p in $MODELS; do
  if [ ! -d "$p" ]; then
    echo "FATAL: checkpoint $p not found on disk." >&2
    echo "  Scratch is purged after 60 days and the archive holds only metrics" >&2
    echo "  and logs, never weights. If it is gone the arm must be retrained." >&2
    exit 1
  fi
  if [ ! -f "$p/config.json" ]; then
    echo "FATAL: $p exists but has no config.json -- not a checkpoint." >&2
    exit 1
  fi
done
FIRST=${MODELS%% *}
if [ ! -f "$FIRST/metrics.json" ]; then
  echo "FATAL: $FIRST/metrics.json missing -- needed to replay the split settings." >&2
  exit 1
fi
echo "pre-flight checks passed"

python repo/finetune/MathLibDocstrings/docstring_eval.py \
  --models $MODELS \
  --base data/MathlibViews.jsonl \
  --docstrings data/MathLibDocstrings_v4.19.0.jsonl \
  --trainer train_qwen_mnrl_multiview_v3_tg.py \
  --device cuda \
  --out "$OUT"

echo "=== finished $(date) ==="
echo "results: $OUT"
