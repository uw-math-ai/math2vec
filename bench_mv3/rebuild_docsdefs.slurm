#!/bin/bash
# Fallback only: rebuild Docs+Defs from stock Qwen3-Embedding-8B if its checkpoint is gone
# from scratch. Recipe of finetune/MathLibDocstrings/run.slurm (PR #25, Arm 1):
# MathlibViews + extra_arm1_a1_defs_summaries.jsonl, 2 epochs, batch 16, warmup 700,
# no hard negatives (--n_hard_negs 1000), --wrap_query. ~8 GPU-hours on an H200.
#
# Submitted by submit_docsdefs_intmix.sh with REBUILD=1, which first copies the arm-1 file
# out of the mathlibdocs2-experiment branch and checks its sha256.
#
# Note: this branch's trainer casts the model to bfloat16 on GPU, so the rebuild is the same
# recipe but not bit-identical to the original run. MELD-score it before trusting it as Docs+Defs.
#SBATCH --job-name=docsdefs_rebuild
#SBATCH --account=mathai
#SBATCH --partition=gpu-h200
#SBATCH --qos=normal
#SBATCH --gpus=1
#SBATCH --cpus-per-task=8
#SBATCH --mem=128G
#SBATCH --time=14:00:00
#SBATCH -o %x_%j.out

set -euo pipefail
REPO=/gpfs/scrubbed/$USER/math2vec
RUN=checkpoints/mv3_qwen8b_docs2_ep2_rebuild
EXTRA=data/extra_arm1_a1_defs_summaries.jsonl

export HF_HOME=/gpfs/scrubbed/$USER/hf_cache
export HF_HUB_OFFLINE=1
export TOKENIZERS_PARALLELISM=false
export PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
unset CONDA_PREFIX CONDA_DEFAULT_ENV CONDA_SHLVL CONDA_EXE CONDA_PYTHON_EXE 2>/dev/null || true
cd $REPO/finetune

[ "$(wc -l < $EXTRA)" -eq 45267 ] || { echo "expected 45267 rows in $EXTRA"; exit 1; }

/gpfs/scrubbed/$USER/conda-envs/mathlib-ft/bin/python -u train_qwen_mnrl_multiview_v3_tg.py \
    --device cuda --disable_cudnn_sdp \
    --model_name Qwen/Qwen3-Embedding-8B \
    --local_jsonl data/MathlibViews.jsonl \
    --extra_train_jsonl $EXTRA \
    --wrap_query --epochs 2 --batch_size 16 --max_seq_len 128 \
    --warmup_steps 700 --n_hard_negs 1000 \
    --eval_batch_size 8 --pair_loss_batch_size 16 \
    --output_dir $RUN --checkpoint_dir ${RUN}_ckpt

[ -f $RUN/config.json ]
echo "rebuilt: $REPO/finetune/$RUN"
