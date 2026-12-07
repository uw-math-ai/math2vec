#!/bin/bash
# Train the two MathLeap models on the easy-negative mix (500 negatives + 4500 FineLeanCorpus positives).
# From /gpfs/scrubbed/$USER/math2vec, build the mix once on the login node, then submit:
#   HF_HOME=/gpfs/scrubbed/$USER/hf_cache /gpfs/scrubbed/$USER/conda-envs/mathlib-ft/bin/python finetune/build_easy_negative_mix.py
#   sbatch bench_mv3/train_easy_negatives.slurm
#SBATCH --job-name=ml_easyneg
#SBATCH --account=mathai
#SBATCH --partition=gpu-h200
#SBATCH --qos=normal
#SBATCH --gpus=1
#SBATCH --cpus-per-task=8
#SBATCH --mem=128G
#SBATCH --time=12:00:00
#SBATCH --array=0-1
#SBATCH -o %x_%A_%a.out

set -euo pipefail

MODELS=(MathLeap-Qwen-8B MathLeap-Octen-8B)
MODEL=${MODELS[$SLURM_ARRAY_TASK_ID]}
RUN=checkpoints/${MODEL}_easyneg_${SLURM_ARRAY_JOB_ID}

export HF_HOME=/gpfs/scrubbed/$USER/hf_cache
export HF_HUB_OFFLINE=1
export TOKENIZERS_PARALLELISM=false
export PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
cd /gpfs/scrubbed/$USER/math2vec/finetune

# 4500/18 and 500/2 are both 250 batches, so each row is used once per epoch: 1000 steps in 2 epochs.
/gpfs/scrubbed/$USER/conda-envs/mathlib-ft/bin/python -u train_qwen_mnrl_multiview_v3_tg.py \
    --device cuda --disable_cudnn_sdp \
    --model_name uw-math-ai/$MODEL \
    --local_jsonl data/MathlibViews.jsonl \
    --extra_train_jsonl data/easy_neg_mix.v3.jsonl --train_extra_only \
    --n_hard_negs 1 --hard_neg_batch_size 2 --batch_size 18 \
    --epochs 2 --warmup_steps 100 --max_seq_len 128 --wrap_query \
    --eval_batch_size 8 --pair_loss_batch_size 16 \
    --skip_pair_type_eval --skip_pair_type_loss_eval \
    --output_dir $RUN --checkpoint_dir ${RUN}_ckpt

[ -f $RUN/config.json ]
cd /gpfs/scrubbed/$USER/math2vec
LABEL=${MODEL}_easyneg
MODEL=$PWD/finetune/$RUN LABEL=$LABEL bash bench_mv3/quick_bench.slurm
