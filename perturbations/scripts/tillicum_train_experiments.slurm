#!/bin/bash
# ─────────────────────────────────────────────────────────────────────────────
# scripts/tillicum_train_experiments.slurm — train-only experiments on the
# certified Mathlib run. No Lean, so one GPU (8 CPUs) is enough: about $0.90/h.
#
# Both experiments mix plain and instruction queries in training
# (--plain_query_frac) and evaluate both ways, plus the expert-review pairs.
#
#   WIGGLE_EXP=symmetric   retrain on the existing export (training/), the same
#                          data as checkpoints/mathlib_partial, so the only change
#                          is the plain-query mixing.
#   WIGGLE_EXP=holdout     re-export to training-holdout/ with WIGGLE_HOLDOUT
#                          removed from train (dev keeps them, same dev anchors),
#                          then train the same way. Read the held-out rows of
#                          by_positive_perturbation / by_negative_perturbation.
#
# Usage (from perturbations/):
#     WIGGLE_EXP=symmetric sbatch scripts/tillicum_train_experiments.slurm
#     WIGGLE_EXP=holdout   sbatch scripts/tillicum_train_experiments.slurm
#
#     # plumbing check first (tiny model, no retention data, ~10 min, debug QOS):
#     WIGGLE_EXP=holdout WIGGLE_SMOKE=1 sbatch --qos=debug --time=00:30:00 \
#         scripts/tillicum_train_experiments.slurm
#
# Knobs:
#     WIGGLE_MATHLIB_OUT     certified run (default data/mathlib-20k)
#     WIGGLE_PLAIN_FRAC      fraction of queries without the instruction (default 0.5)
#     WIGGLE_HOLDOUT         default "contrapose definitional_unfold drop_hypothesis":
#                            two positives (one logical, one definitional) and one
#                            negative
#     WIGGLE_RETAIN_ROWS     informal→Lean pairs mixed in (default 200000, as before)
#     WIGGLE_TRAIN_ARGS      extra args for train_perturbation_mnrl.py
#     WIGGLE_SMOKE=1         all-MiniLM-L6-v2, no retention data; checks the plumbing only
# ─────────────────────────────────────────────────────────────────────────────

#SBATCH --job-name=wiggle-exp
#SBATCH --account=mathai
#SBATCH --qos=normal
#SBATCH --gpus=1
#SBATCH --cpus-per-task=8
#SBATCH --mem=180G
#SBATCH --time=06:00:00
#SBATCH -o %x_%j.out

set -eo pipefail

find_project_root() {
    local d
    for d in "${WIGGLE_PROJECT:-}" \
             "${SLURM_SUBMIT_DIR:-}" \
             "${SLURM_SUBMIT_DIR:-}/perturbations" \
             "$(dirname "${BASH_SOURCE[0]}")/.."; do
        if [[ -n "$d" && -f "$d/Wiggle.lean" ]]; then
            (cd "$d" && pwd)
            return 0
        fi
    done
    return 1
}

if ! PROJECT_ROOT="$(find_project_root)"; then
    echo "error: cannot find Wiggle.lean; submit from perturbations/ or set WIGGLE_PROJECT" >&2
    exit 2
fi
cd "$PROJECT_ROOT"
FINETUNE_DIR="$(cd "$PROJECT_ROOT/../finetune" && pwd)"

# shellcheck source=tillicum_env.sh
source scripts/tillicum_env.sh
if ! wiggle_activate; then
    echo "error: could not activate $WIGGLE_ENV; run scripts/tillicum_setup.sh first" >&2
    exit 2
fi
export HF_HUB_OFFLINE=1 HF_DATASETS_OFFLINE=1 TOKENIZERS_PARALLELISM=false

EXP="${WIGGLE_EXP:-}"
OUT="${WIGGLE_MATHLIB_OUT:-data/mathlib-20k}"
PLAIN_FRAC="${WIGGLE_PLAIN_FRAC:-0.5}"
HOLDOUT="${WIGGLE_HOLDOUT:-contrapose definitional_unfold drop_hypothesis}"
PAIRS_CSV="$PROJECT_ROOT/Math Statement Benchmark - Expert Review - Formal-Informal.csv"

case "$EXP" in
    symmetric)
        DATA="$OUT/training"
        if [[ ! -s "$DATA/train.jsonl" || ! -s "$DATA/dev.jsonl" ]]; then
            echo "error: $DATA/train.jsonl or dev.jsonl missing; the partial training job writes them" >&2
            exit 2
        fi
        ;;
    holdout)
        DATA="$OUT/training-holdout"
        ;;
    *)
        echo "error: set WIGGLE_EXP=symmetric or WIGGLE_EXP=holdout" >&2
        exit 2
        ;;
esac

BASE_MODEL="${WIGGLE_BASE_MODEL:-Qwen/Qwen3-Embedding-8B}"
RETAIN="${WIGGLE_RETAIN_ROWS:-200000}"
RUN_NAME="mathlib_$EXP"
EXTRA=()
if [[ "${WIGGLE_SMOKE:-0}" == 1 ]]; then
    BASE_MODEL=sentence-transformers/all-MiniLM-L6-v2
    RETAIN=0
    RUN_NAME="smoke_$EXP"
    EXTRA=(--loss plain --batch_size 16)
fi
CKPT="$TILLICUM_BASE/checkpoints/$RUN_NAME"
read -r -a TRAIN_ARGS <<< "${WIGGLE_TRAIN_ARGS:-}"

echo "──────────────────────────────────────────────────────────────────────"
echo " Training experiment: $EXP"
echo " job id     : ${SLURM_JOB_ID:-<none>}"
echo " data       : $PROJECT_ROOT/$DATA"
echo " base model : $BASE_MODEL"
echo " checkpoint : $CKPT"
echo " plain frac : $PLAIN_FRAC"
[[ "$EXP" == holdout ]] && echo " held out   : $HOLDOUT"
[[ "${WIGGLE_SMOKE:-0}" == 1 ]] && echo " SMOKE TEST : plumbing only, scores mean nothing"
echo "──────────────────────────────────────────────────────────────────────"

if [[ "$EXP" == holdout ]]; then
    echo; echo "══ export (held out: $HOLDOUT)"
    read -r -a HOLDOUT_ARR <<< "$HOLDOUT"
    python -u pipeline/export_training_data.py --run "$OUT" --out "$DATA" \
        --holdout "${HOLDOUT_ARR[@]}"
fi

BASE_PATH="$(python - "$BASE_MODEL" <<'EOF'
import sys
from huggingface_hub import snapshot_download
name = sys.argv[1]
try:
    import mteb
    revision = mteb.get_model_meta(name).revision
except Exception:
    revision = None
try:
    print(snapshot_download(name, revision=revision, local_files_only=True))
except Exception:
    print(snapshot_download(name, local_files_only=True))
EOF
)"

echo; echo "══ train  base=$BASE_PATH"
# No mid-training checkpoints: each holds the optimizer state (tens of GB for
# the 8B model) and two of them at once filled the project quota.
rm -rf "$CKPT/steps"
mkdir -p "$CKPT"
(cd "$FINETUNE_DIR" && python -u train_perturbation_mnrl.py \
    --train_jsonl "$PROJECT_ROOT/$DATA/train.jsonl" \
    --dev_jsonl "$PROJECT_ROOT/$DATA/dev.jsonl" \
    --model_name "$BASE_PATH" \
    --device cuda \
    --wrap_query \
    --plain_query_frac "$PLAIN_FRAC" \
    --pairs_csv "$PAIRS_CSV" \
    --retention_rows "$RETAIN" \
    --epochs 1 \
    --output_dir "$CKPT" \
    --checkpoint_dir "" \
    "${EXTRA[@]}" \
    "${TRAIN_ARGS[@]}")

mkdir -p "$DATA/results-$RUN_NAME"
cp "$CKPT/metrics.json" "$DATA/results-$RUN_NAME/metrics.json"
echo
echo "metrics: $PROJECT_ROOT/$DATA/results-$RUN_NAME/metrics.json"
