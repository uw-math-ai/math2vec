#!/bin/bash
# Continue-train Docs+Defs (MathlibDocs2 Arm 1, run mv3_qwen8b_docs2_ep2, PR #25: best MELD
# model, 54.4 R@1) on the screened intermediate-negative mix. Same recipe as
# train_intermediate_mix.slurm, which does this for the two MathLeap models.
#
# Normally submitted by bench_mv3/submit_docsdefs_intmix.sh. By hand, from /gpfs/scrubbed/$USER/math2vec:
#   python3 -I bench_mv3/find_best_model.py            # writes bench_mv3/best_model.txt
#   sbatch bench_mv3/train_intermediate_docsdefs.slurm
#   # or name the checkpoint yourself:
#   sbatch --export=ALL,MODEL_PATH=/gpfs/scrubbed/<user>/mathlib-ft/checkpoints/mv3_qwen8b_docs2_ep2 bench_mv3/train_intermediate_docsdefs.slurm
#SBATCH --job-name=docsdefs_intmix
#SBATCH --account=mathai
#SBATCH --partition=gpu-h200
#SBATCH --qos=normal
#SBATCH --gpus=1
#SBATCH --cpus-per-task=8
#SBATCH --mem=128G
#SBATCH --time=16:00:00
#SBATCH -o %x_%j.out

set -euo pipefail

REPO=/gpfs/scrubbed/$USER/math2vec
if [ -z "${MODEL_PATH:-}" ]; then
  [ -s "$REPO/bench_mv3/best_model.txt" ] || { echo "No MODEL_PATH and no bench_mv3/best_model.txt: run find_best_model.py first"; exit 1; }
  MODEL_PATH=$(head -n1 "$REPO/bench_mv3/best_model.txt")
fi
# A relative MODEL_PATH is taken relative to finetune/ (where the trainer runs).
case "$MODEL_PATH" in /*) ;; *) MODEL_PATH=$REPO/finetune/$MODEL_PATH ;; esac
[ -f "$MODEL_PATH/config.json" ] && [ -f "$MODEL_PATH/modules.json" ] \
  || { echo "Not a SentenceTransformer checkpoint: $MODEL_PATH"; exit 1; }

NAME=$(basename "$MODEL_PATH")
RUN=checkpoints/${NAME}_intmix_${SLURM_JOB_ID}
DATA=data/intermediate_mix_1500_15000.v3.jsonl

export HF_HOME=/gpfs/scrubbed/$USER/hf_cache
export HF_HUB_OFFLINE=1
export TOKENIZERS_PARALLELISM=false
export PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
unset CONDA_PREFIX CONDA_DEFAULT_ENV CONDA_SHLVL CONDA_EXE CONDA_PYTHON_EXE 2>/dev/null || true
cd $REPO/finetune

echo "=== $(hostname) | job $SLURM_JOB_ID | $(date) ==="
echo "start model: $MODEL_PATH"
echo "output:      $REPO/finetune/$RUN"

# Fail fast if the cluster copy is not the screened file.
[ "$(wc -l < $DATA)" -eq 15335 ] || { echo "expected 15335 rows in $DATA"; exit 1; }

# 1261/2 = 630 hard-negative batches and 14074/22 = 639 plain batches per epoch:
# 630 steps/epoch, 1260 steps in 2 epochs (identical to the MathLeap intmix runs).
# --wrap_query matches how Docs+Defs was trained.
/gpfs/scrubbed/$USER/conda-envs/mathlib-ft/bin/python -u train_qwen_mnrl_multiview_v3_tg.py \
    --device cuda --disable_cudnn_sdp \
    --model_name "$MODEL_PATH" \
    --local_jsonl data/MathlibViews.jsonl \
    --extra_train_jsonl $DATA --train_extra_only \
    --n_hard_negs 1 --hard_neg_batch_size 2 --batch_size 22 \
    --epochs 2 --warmup_steps 100 --max_seq_len 128 --wrap_query \
    --eval_batch_size 8 --pair_loss_batch_size 16 \
    --skip_pair_type_eval --skip_pair_type_loss_eval \
    --output_dir $RUN --checkpoint_dir ${RUN}_ckpt

[ -f $RUN/config.json ]
echo "$REPO/finetune/$RUN" > $REPO/bench_mv3/docsdefs_intmix_model.txt
cd $REPO
MODEL=$PWD/finetune/$RUN LABEL=docsdefs_intmix bash bench_mv3/quick_bench.slurm
echo "=== finished $(date) ==="
echo "Next: MELD-score it against Docs+Defs (see bench_mv3/README.md)."
