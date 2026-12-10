#!/bin/bash
# Train the two MathLeap models on the screened intermediate-negative mix
# (finetune/data/intermediate_mix_1500_15000.v3.jsonl: 15335 rows, 1261 with one hard negative, 14074 without).
# Copy the screened jsonl to /gpfs/scrubbed/$USER/math2vec/finetune/data/ first, then from /gpfs/scrubbed/$USER/math2vec:
#   sbatch bench_mv3/train_intermediate_mix.slurm
#SBATCH --job-name=ml_intmix
#SBATCH --account=mathai
#SBATCH --partition=gpu-h200
#SBATCH --qos=normal
#SBATCH --gpus=1
#SBATCH --cpus-per-task=8
#SBATCH --mem=128G
#SBATCH --time=16:00:00
#SBATCH --array=0-1
#SBATCH -o %x_%A_%a.out

set -euo pipefail

MODELS=(MathLeap-Qwen-8B MathLeap-Octen-8B)
MODEL=${MODELS[$SLURM_ARRAY_TASK_ID]}
RUN=checkpoints/${MODEL}_intmix_${SLURM_ARRAY_JOB_ID}
DATA=data/intermediate_mix_1500_15000.v3.jsonl

export HF_HOME=/gpfs/scrubbed/$USER/hf_cache
export HF_HUB_OFFLINE=1
export TOKENIZERS_PARALLELISM=false
export PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
cd /gpfs/scrubbed/$USER/math2vec/finetune

# Fail fast if the cluster copy is not the screened file.
[ "$(wc -l < $DATA)" -eq 15335 ] || { echo "expected 15335 rows in $DATA"; exit 1; }

# Each step takes one batch from each loader, and an epoch is the shorter loader.
# 1261/2 = 630 hard-negative batches and 14074/22 = 639 plain batches, so both sets
# are used about once per epoch: 630 steps/epoch, 1260 steps in 2 epochs.
/gpfs/scrubbed/$USER/conda-envs/mathlib-ft/bin/python -u train_qwen_mnrl_multiview_v3_tg.py \
    --device cuda --disable_cudnn_sdp \
    --model_name uw-math-ai/$MODEL \
    --local_jsonl data/MathlibViews.jsonl \
    --extra_train_jsonl $DATA --train_extra_only \
    --n_hard_negs 1 --hard_neg_batch_size 2 --batch_size 22 \
    --epochs 2 --warmup_steps 100 --max_seq_len 128 --wrap_query \
    --eval_batch_size 8 --pair_loss_batch_size 16 \
    --skip_pair_type_eval --skip_pair_type_loss_eval \
    --output_dir $RUN --checkpoint_dir ${RUN}_ckpt

[ -f $RUN/config.json ]
cd /gpfs/scrubbed/$USER/math2vec
LABEL=${MODEL}_intmix
MODEL=$PWD/finetune/$RUN LABEL=$LABEL bash bench_mv3/quick_bench.slurm
