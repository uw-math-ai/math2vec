#!/bin/bash
#SBATCH --job-name=mv3_full_finelean
#SBATCH --account=mathai
#SBATCH --partition=gpu-h200
#SBATCH --qos=normal
#SBATCH --gpus=1
#SBATCH --cpus-per-task=8
#SBATCH --mem=128G
#SBATCH --time=24:00:00
#SBATCH -o %x_%j.out

# Submit from the repository root after running finetune/stage_full_fineleancorpus.py.
source ~/.bashrc
set -e
module load conda
conda activate /gpfs/projects/mathai/math2vec/envs/math2vec
export HF_HOME="/gpfs/scrubbed/$USER/hf_cache"
export HF_HUB_OFFLINE=1
export PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True

run="finetune/checkpoints/mv3_full_finelean_${SLURM_JOB_ID}"
time python -u finetune/train_qwen_mnrl_multiview_v3_tg.py --device cuda \
    --model_name Qwen/Qwen3-Embedding-8B --local_jsonl finetune/data/MathlibViews.jsonl \
    --extra_train_jsonl finetune/data/FineLeanCorpus.v3.jsonl \
    --wrap_query --epochs 2 --batch_size 16 --max_seq_len 128 --warmup_steps 700 \
    --n_hard_negs 1000 --eval_batch_size 8 --pair_loss_batch_size 16 \
    --output_dir "$run" --checkpoint_dir "${run}_ckpt"
