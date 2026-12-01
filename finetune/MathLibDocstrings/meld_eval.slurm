#!/bin/bash
# ---------------------------------------------------------------------------
# Score models on MELD (uw-math-ai/MELD-dataset): does adding MathLibDocstrings
# to the FrenzyMath training data help the model see through linguistic
# diversity -- two statements of the same fact in two subfields' dialects?
#
# NO TRAINING. MELD is 270 pairs + 541 distractors = 1,081 short statements, so
# the GPU time is almost entirely checkpoint loading. One job scores every
# model in MODELS, so all rows come from one protocol on one GPU.
#
#   sbatch meld_eval.slurm
#   sbatch --export=ALL,MODELS="stock_qwen8b=Qwen/Qwen3-Embedding-8B" meld_eval.slurm
#   sbatch --account=<account> meld_eval.slurm      # if 'mathai' is rejected
#
# MODELS is a space-separated list of label=path. The label names the output
# file (results/meld/<label>.json) and the row in the comparison table.
#
# Expect ~20-30 min wall clock for three 8B models (~0.5 GPU-hours).
# ---------------------------------------------------------------------------
#SBATCH --job-name=meld_eval
#SBATCH --account=mathai
#SBATCH --qos=normal
#SBATCH --gpus=1
#SBATCH --cpus-per-task=4
#SBATCH --mem=64G
#SBATCH --time=01:30:00
#SBATCH -o logs/%x_%j.out

set -euo pipefail

cd /gpfs/scrubbed/$USER/mathlib-ft

# sbatch exports the submitting shell's environment, so if conda was active when
# you ran sbatch, CONDA_PREFIX arrives set and Lmod refuses the module with
# "Conda is already active" -- which set -e turns into an instant job failure.
# Clear it so the job always starts from a clean conda state.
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
mkdir -p "$TMPDIR" logs results/meld

# Three rows: the control, the recipe-matched base-only arm, and the +docstrings
# arm. The base-only arm (486428) is the ONLY fair comparison for the +docstrings
# arm (486429) -- same recipe, same seed, same dev split, one dataset apart.
#
# NOTE the checkpoint is mv3_qwen8b_a1_ep2, not ..._docstrings_ep2: the runs were
# submitted under the old A1 name, BEFORE the A1 -> MathLibDocstrings rename, so
# the directory on scratch still carries it. Do not "correct" this path.
MODELS=${MODELS:-"stock_qwen8b=Qwen/Qwen3-Embedding-8B \
paper=checkpoints/mv3_qwen8b_paper_ep2 \
docstrings=checkpoints/mv3_qwen8b_a1_ep2"}

MELD_DIR=${MELD_DIR:-data/meld}
OUT_DIR=${OUT_DIR:-results/meld}
MAX_SEQ_LEN=${MAX_SEQ_LEN:-128}

echo "=== node $(hostname) | job $SLURM_JOB_ID | $(date) ==="
echo "MODELS=$MODELS"
echo "MELD_DIR=$MELD_DIR OUT_DIR=$OUT_DIR MAX_SEQ_LEN=$MAX_SEQ_LEN"
nvidia-smi --query-gpu=name,memory.total --format=csv,noheader

# Fail early and loudly rather than halfway through a model load.
for f in adversarial_theorem_pairs_2.json distractors_all.json; do
  if [ ! -f "$MELD_DIR/$f" ]; then
    echo "FATAL: $MELD_DIR/$f missing. Run the login-node download step first:" >&2
    echo "  huggingface-cli download uw-math-ai/MELD-dataset $f \\" >&2
    echo "    --repo-type dataset --local-dir $MELD_DIR" >&2
    exit 1
  fi
done
for spec in $MODELS; do
  path=${spec#*=}
  case "$path" in
    */*)
      if [ -d "$path" ] && [ ! -f "$path/config.json" ]; then
        echo "FATAL: $path exists but has no config.json -- not a checkpoint." >&2
        exit 1
      fi
      if [ ! -d "$path" ] && [ "${path#Qwen/}" = "$path" ]; then
        echo "FATAL: checkpoint $path not found on disk." >&2
        echo "  Scratch is purged after 60 days and the archive holds only" >&2
        echo "  metrics/logs, not weights. If it is gone the arm must be retrained." >&2
        exit 1
      fi
      ;;
  esac
done
echo "pre-flight checks passed"

python repo/finetune/MathLibDocstrings/meld_eval.py \
  --models $MODELS \
  --meld_pairs "$MELD_DIR/adversarial_theorem_pairs_2.json" \
  --meld_distractors "$MELD_DIR/distractors_all.json" \
  --out_dir "$OUT_DIR" \
  --trainer train_qwen_mnrl_multiview_v3_tg.py \
  --max_seq_len "$MAX_SEQ_LEN" \
  --device cuda

echo "=== finished $(date) ==="
echo "results: $OUT_DIR/"
ls -la "$OUT_DIR"
echo
echo "Next, on the LOGIN node (no GPU needed):"
echo "  python3 repo/finetune/MathLibDocstrings/meld_compare.py --results $OUT_DIR --markdown"
