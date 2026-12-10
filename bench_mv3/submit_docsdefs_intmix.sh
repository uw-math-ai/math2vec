#!/bin/bash
# Login node, from /gpfs/scrubbed/$USER/math2vec:
#   bash bench_mv3/submit_docsdefs_intmix.sh                        # scan /gpfs/scrubbed/math-ai, train if found
#   bash bench_mv3/submit_docsdefs_intmix.sh --roots /gpfs/scrubbed # scan elsewhere (args go to find_best_model.py)
#   REBUILD=1 bash bench_mv3/submit_docsdefs_intmix.sh              # if Docs+Defs is not found, rebuild it first
#   DRY=1 bash bench_mv3/submit_docsdefs_intmix.sh                  # scan and print, submit nothing
set -euo pipefail
REPO=/gpfs/scrubbed/$USER/math2vec
cd "$REPO"

if python3 -I bench_mv3/find_best_model.py "$@"; then
  MODEL_PATH=$(head -n1 bench_mv3/best_model.txt)
  echo; echo "Docs+Defs checkpoint: $MODEL_PATH"
  if [ -n "${DRY:-}" ]; then echo "DRY=1: not submitting"; exit 0; fi
  sbatch --export=ALL,MODEL_PATH="$MODEL_PATH" bench_mv3/train_intermediate_docsdefs.slurm
  exit 0
fi

if [ -z "${REBUILD:-}" ]; then
  echo; echo "Docs+Defs not found. Widen --roots, pass --pick PATH, or rerun with REBUILD=1."
  exit 2
fi

# Rebuild path: get the arm-1 training file from GitHub (PR #25) and check it.
ARM1=extra_arm1_a1_defs_summaries.jsonl
git fetch origin mathlibdocs2-experiment
git show FETCH_HEAD:dataset/MathlibDocs2/$ARM1 > finetune/data/$ARM1
want=$(git show FETCH_HEAD:dataset/MathlibDocs2/SHA256SUMS | awk -v f=$ARM1 '$2==f {print $1}')
got=$(sha256sum finetune/data/$ARM1 | awk '{print $1}')
[ "$want" = "$got" ] || { echo "sha256 mismatch for $ARM1"; exit 1; }
[ -s finetune/data/MathlibViews.jsonl ] || { echo "finetune/data/MathlibViews.jsonl missing"; exit 1; }
if [ -n "${DRY:-}" ]; then echo "DRY=1: arm-1 data checked; not downloading weights or submitting"; exit 0; fi
# The compute nodes are offline: the stock model must already be in the HF cache.
HF_HOME=/gpfs/scrubbed/$USER/hf_cache /gpfs/scrubbed/$USER/conda-envs/mathlib-ft/bin/python -c \
  "from huggingface_hub import snapshot_download; snapshot_download('Qwen/Qwen3-Embedding-8B')"
jid=$(sbatch --parsable bench_mv3/rebuild_docsdefs.slurm)
echo "rebuild job: $jid"
sbatch --dependency=afterok:$jid \
  --export=ALL,MODEL_PATH=checkpoints/mv3_qwen8b_docs2_ep2_rebuild bench_mv3/train_intermediate_docsdefs.slurm
