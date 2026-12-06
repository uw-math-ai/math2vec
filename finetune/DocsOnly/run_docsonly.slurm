#!/bin/bash
# ---------------------------------------------------------------------------
# DOCS-ONLY RUN: finetune/MathLibDocstrings/run.slurm, line for line, except
#   1. it calls the trainer COPY finetune/DocsOnly/train_qwen_mnrl_multiview_v3_tg_docsonly.py
#      with --drop_base_train (train on the EXTRA file's English only), and
#   2. it clears a conda env inherited from the submitting shell before the
#      module load (the guard meld_eval.slurm already has; run.slurm does not).
# Same account, QOS, GPU, env, offline caches, output paths and recipe.
#
# Staged into the workspace root with the trainer copy (RUNBOOK step 1), as
# run.slurm and the trainer were for A1 and MathlibDocs2, then from there:
#   sbatch -J mv3_qwen8b_docsonly_ep2 \
#     --export=ALL,RUN=mv3_qwen8b_docsonly_ep2,EXTRA=data/extra_arm1_a1_defs_summaries.jsonl \
#     run_docsonly.slurm
#
# EXTRA is required: without it there is nothing to train on.
# Estimate: ~4.6 GPU-h docs-only, ~3.9 GPU-h A1-only (see RUNBOOK.md, Cost).
# ---------------------------------------------------------------------------
#SBATCH --job-name=mv3_qwen8b
#SBATCH --account=mathai
#SBATCH --qos=normal
#SBATCH --gpus=1
#SBATCH --cpus-per-task=4
#SBATCH --mem=64G
#SBATCH --time=12:00:00
#SBATCH -o logs/%x_%j.out

set -euo pipefail

cd /gpfs/scrubbed/$USER/mathlib-ft
if [ -n "${CONDA_PREFIX:-}" ]; then
  echo "conda was active in the submitting shell; clearing it for a clean load"
  unset CONDA_PREFIX CONDA_DEFAULT_ENV CONDA_SHLVL CONDA_PROMPT_MODIFIER CONDA_EXE
  unset CONDA_PYTHON_EXE _CE_CONDA _CE_M
fi
module load conda/Miniforge3-25.3.1-3
set +u; conda activate /gpfs/scrubbed/$USER/conda-envs/mathlib-ft; set -u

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
EXTRA=${EXTRA:-}
RUN=${RUN:-mv3_qwen8b_docsonly_ep2}
MODEL=${MODEL:-Qwen/Qwen3-Embedding-8B}
TRAINER=train_qwen_mnrl_multiview_v3_tg_docsonly.py   # staged copy, checked against repo/ by preflight.sh
if [ -z "$EXTRA" ]; then echo "FATAL: EXTRA is required for a docs-only run" >&2; exit 1; fi
EXTRA_ARGS=(--extra_train_jsonl "$EXTRA" --drop_base_train)

echo "=== node $(hostname) | job $SLURM_JOB_ID | $(date) ==="
echo "DATA=$DATA EXTRA=${EXTRA:-none} RUN=$RUN MODEL=$MODEL"
echo "TRAINER=$TRAINER (repo $(git -C repo rev-parse --short HEAD))"
if ! cmp -s "$TRAINER" repo/finetune/DocsOnly/$TRAINER; then echo "FATAL: staged $TRAINER differs from repo copy; re-run RUNBOOK step 1" >&2; exit 1; fi
nvidia-smi --query-gpu=name,memory.total --format=csv,noheader

# Paper recipe: batch 16, max len 128, 2 epochs, 700 warmup steps, constant LR.
# --n_hard_negs 1000 disables the hard-negative loader (as in run.slurm).
python "$TRAINER" \
  --device cuda \
  --local_jsonl "$DATA" \
  "${EXTRA_ARGS[@]}" \
  --model_name "$MODEL" \
  --wrap_query \
  --epochs 2 \
  --batch_size 16 \
  --max_seq_len 128 \
  --warmup_steps 700 \
  --n_hard_negs 1000 \
  --eval_batch_size 8 \
  --pair_loss_batch_size 16 \
  --output_dir checkpoints/$RUN \
  --checkpoint_dir checkpoints/ckpt_$RUN

echo "=== finished $(date) ==="
echo "metrics: checkpoints/$RUN/metrics.json"
