#!/bin/bash
#SBATCH --job-name=ms_eval
#SBATCH --account=mathai
#SBATCH --partition=gpu-h200
#SBATCH --qos=normal
#SBATCH --gpus=1
#SBATCH --cpus-per-task=4
#SBATCH --mem=96G
#SBATCH --time=04:00:00
#SBATCH -o logs/%x_%j.out
# General benchmark (benchmarking/src/main.py, blueprints LaTeX->Lean) + EVI, for several models.
# Run from the directory holding checkpoints/ (mathlib-ft); REPO = a clone of math2vec.
#   sbatch $REPO/benchmarking/multisource/eval/run_eval.slurm
#   sbatch --export=ALL,REPO=...,MODELS="name=path ...",SUITES="general evi" .../run_eval.slurm
# Missing checkpoints are skipped. Tables at the end of the log; JSON in results/general_bench, results/evi.
set -euo pipefail
cd /gpfs/scrubbed/$USER/mathlib-ft
if [ -n "${CONDA_PREFIX:-}" ]; then
  unset CONDA_PREFIX CONDA_DEFAULT_ENV CONDA_SHLVL CONDA_PROMPT_MODIFIER CONDA_EXE CONDA_PYTHON_EXE _CE_CONDA _CE_M
fi
module load conda/Miniforge3-25.3.1-3
conda activate /gpfs/scrubbed/$USER/conda-envs/mathlib-ft
export HF_HOME=/gpfs/scrubbed/$USER/hf_cache HUGGINGFACE_HUB_CACHE=/gpfs/scrubbed/$USER/hf_cache/hub
export HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
mkdir -p logs results/general_bench results/evi

REPO=${REPO:-/gpfs/scrubbed/$USER/math2vec}
E=$REPO/benchmarking/multisource/eval
[ -f "$E/evi_bench.py" ] || { echo "FATAL: $E/evi_bench.py not found (set REPO=)" >&2; exit 1; }
SUITES=${SUITES:-"general evi"}
C=checkpoints
BASE=$C/cached_mnrl_baseonly_qwen8b_r200k_ep2; [ -d ${BASE}_v2 ] && BASE=${BASE}_v2
MODELS=${MODELS:-"stock=Qwen/Qwen3-Embedding-8B multisource=$C/cached_mnrl_multisource_qwen8b_r200k_ep2 baseonly=$BASE paper=$C/mv3_qwen8b_paper_ep2 docsonly=$C/mv3_qwen8b_a1only_ep2_plain"}
echo "REPO=$REPO ($(git -C $REPO rev-parse --short HEAD 2>/dev/null || echo no-git))"
echo "MODELS=$MODELS"; echo "SUITES=$SUITES"

if [[ " $SUITES " == *" general "* ]]; then
  python -c "import faiss" 2>/dev/null || pip install -q faiss-cpu
  echo "=== general benchmark ($(date +%T)) ==="
  MODELS="$MODELS" OUT=results/general_bench python "$E/general_bench.py"
fi

if [[ " $SUITES " == *" evi "* ]]; then
  for spec in $MODELS; do
    name=${spec%%=*}; path=${spec#*=}
    case "$path" in Qwen/*) ;; *) [ -f "$path/config.json" ] || { echo "SKIP evi $name: no $path"; continue; } ;; esac
    echo "=== evi $name <- $path ($(date +%T)) ==="
    python "$E/evi_bench.py" --model "$path" --bf16 --out results/evi/${name}_evi.json
    python "$E/evi_bench.py" --model "$path" --bf16 --evi-file "$E/evi_data/equiv_vs_imp_checked.jsonl" \
      --out results/evi/${name}_evi_checked.json
  done
  python "$E/evi_table.py" results/evi
fi
echo "=== finished $(date) ==="
