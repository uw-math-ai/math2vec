#!/bin/bash
#SBATCH --job-name=cached_baseonly
#SBATCH --qos=normal
#SBATCH --gpus=1
#SBATCH --cpus-per-task=4
#SBATCH --mem=64G
#SBATCH --time=06:00:00
#SBATCH -o logs/%x_%j.out

# Base-only CONTROL for run_cached_mnrl_multisource.slurm.
# Identical trainer, flags, holdout, multiview, schedule and epochs -- the ONLY change is
# that no --source is passed, so training is the FrenzyMath r200k base alone
# (159,261 concepts x 2 epochs = 318,522 rows = ~19.9k steps total, about the paper arm's step count).
#
# Reading the result (MELD R@1, primary config). Compare against a multisource run with the SAME
# LR_SCHEDULER / WARMUP; the first multisource run (~28) used linear decay with 200 warmup.
#   ~ multisource  -> the extra sources are not what costs MELD; look at the items below.
#   ~39 (paper arm) and above multisource -> the extra sources cost MELD (they are ~93% of its steps).
#   below the paper arm -> this trainer's base differs from the paper arm in more than the trainer:
#       * base data: FrenzyMath r200k, 4 views (informal_description, informal_name, signature,
#         type), vs the paper's MathlibViews (133,621 concepts, more NL views incl. rephrasings,
#         so far more NL<->NL pairs, which is what MELD measures);
#       * ~19.9k vs 14,790 steps; the eval holdout; the NO_DUPLICATES sampler;
#       * the LR schedule, unless LR_SCHEDULER=constant_with_warmup and WARMUP=700 (the defaults).
#     It does NOT show the trainer alone is at fault: that needs the paper's data in this trainer.
#
# ~3.8 h training at 1.47 it/s + ~0.5-1 h post-train eval. The stock-model baseline eval is
# skipped by default (it is already in the multisource run's metrics); SKIP_BASELINE= to run it.
# --resume is on, so if it ever times out just resubmit the same command.
#
#   sbatch run_cached_mnrl_baseonly.slurm
#   (runs alongside the multisource chain if the account allows 2 GPU jobs; else it just queues)
#
# Then MELD:
#   sbatch --job-name=meld_baseonly --time=00:40:00 \
#     --export=ALL,MODELS="baseonly=checkpoints/cached_mnrl_baseonly_qwen8b_r200k_ep2_v2" submit_meld_iffonly.slurm
#   python3 meld_compare.py --results results/meld --treatment baseonly --markdown

set -euo pipefail

cd /gpfs/scrubbed/$USER/mathlib-ft
if [ -n "${CONDA_PREFIX:-}" ]; then
  unset CONDA_PREFIX CONDA_DEFAULT_ENV CONDA_SHLVL CONDA_PROMPT_MODIFIER CONDA_EXE CONDA_PYTHON_EXE _CE_CONDA _CE_M
fi
module load conda/Miniforge3-25.3.1-3
set +u; conda activate "${CONDA_ENV:-/gpfs/scrubbed/$USER/conda-envs/mathlib-ft}"; set -u
mkdir -p logs

export HF_HOME=/gpfs/scrubbed/$USER/hf_cache
export HF_DATASETS_CACHE=$HF_HOME/datasets
export TRANSFORMERS_CACHE=$HF_HOME/transformers
export HUGGINGFACE_HUB_CACHE=$HF_HOME/hub
export TORCH_HOME=$HF_HOME/torch
export XDG_CACHE_HOME=$HF_HOME
export TMPDIR=/gpfs/scrubbed/$USER/tmp
export TOKENIZERS_PARALLELISM=false
export PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
export HF_HUB_OFFLINE=1 HF_DATASETS_OFFLINE=1
mkdir -p "$HF_HOME" "$HF_DATASETS_CACHE" "$TRANSFORMERS_CACHE" "$HUGGINGFACE_HUB_CACHE" "$TORCH_HOME" "$TMPDIR"

MODEL=${MODEL:-Qwen/Qwen3-Embedding-8B}
EPOCHS=${EPOCHS:-2}
# _v2: see run_cached_mnrl_multisource.slurm; never resumes a checkpoint of the first version.
RUN=${RUN:-cached_mnrl_baseonly_qwen8b_r200k_ep${EPOCHS}_v2}
SKIP_BASELINE=${SKIP_BASELINE-1}
# Paper recipe by default (constant LR after 700 warmup). LR_SCHEDULER=linear,WARMUP=200 matches
# the first multisource run instead.
LR_SCHEDULER=${LR_SCHEDULER:-constant_with_warmup}
WARMUP=${WARMUP:-700}
HOLDOUT=${HOLDOUT:-holdout.jsonl}
HOLDOUT_ARGS=()
if [ "$HOLDOUT" != none ]; then
  [ -s "$HOLDOUT" ] || { echo "[error] $HOLDOUT missing (same file as the multisource run) or set HOLDOUT=none" >&2; exit 1; }
  HOLDOUT_ARGS=(--holdout "$HOLDOUT")
fi

echo "MODEL=$MODEL RUN=$RUN EPOCHS=$EPOCHS HOLDOUT=$HOLDOUT SKIP_BASELINE=${SKIP_BASELINE:-0} LR_SCHEDULER=$LR_SCHEDULER WARMUP=$WARMUP"
echo "SOURCES: none (base only -- control for run_cached_mnrl_multisource.slurm)"

# Same flags as the multisource run, minus the --source list.
python train_qwen_mnrl_multisource.py \
  --device cuda \
  --model_name "$MODEL" \
  --wrap_query \
  --max_rows 200000 \
  --multiview \
  --no_hard_negatives \
  --cross_source_dedup \
  ${HOLDOUT_ARGS[@]+"${HOLDOUT_ARGS[@]}"} \
  --epochs "$EPOCHS" \
  --batch_size 16 \
  --max_seq_len 128 \
  --lr_scheduler "$LR_SCHEDULER" \
  --warmup_steps "$WARMUP" \
  --eval_batch_size 8 \
  --mixing proportional \
  --resume \
  ${SKIP_BASELINE:+--skip_baseline} \
  --output_dir checkpoints/$RUN \
  --checkpoint_dir checkpoints/ckpt_$RUN
