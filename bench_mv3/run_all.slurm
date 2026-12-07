#!/bin/bash
# Everything in one job: setup -> every model in models.tsv, one after another -> collect.
#
#   sbatch bench_mv3/run_all.slurm
#   # or interactively:
#   salloc --account=mathai --partition=gpu-h200 --gpus=1 --cpus-per-task=8 --mem=128G --time=24:00:00
#   bash bench_mv3/run_all.slurm
#
# Re-runnable: a model whose earlier run finished with every step exit=0 is skipped,
# so if the job hits its time limit just submit it again.
#SBATCH --job-name=m2v_bench_all
#SBATCH --account=mathai
#SBATCH --partition=gpu-h200
#SBATCH --qos=normal
#SBATCH --gpus=1
#SBATCH --cpus-per-task=8
#SBATCH --mem=128G
#SBATCH --time=24:00:00
#SBATCH --output=bench_mv3_all_%j.out

set -uo pipefail
# sbatch copies this file to a spool dir, so locate the bundle from the submit dir.
SD="${SLURM_SUBMIT_DIR:-$PWD}"
if [ -f "$SD/bench_mv3/config.sh" ]; then HERE="$SD/bench_mv3"
elif [ -f "$SD/config.sh" ]; then HERE="$SD"
else HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; fi
source "$HERE/config.sh"
unset CONDA_PREFIX CONDA_DEFAULT_ENV CONDA_SHLVL CONDA_EXE CONDA_PYTHON_EXE 2>/dev/null
echo "bundle: $HERE   host: $(hostname)   start: $(date)"

# ---- setup (needs internet; skipped quietly if this node has none and setup already ran) ----
if curl -s -m 10 -o /dev/null https://huggingface.co; then
  bash "$HERE/01_setup_login.sh"
else
  echo "no internet on $(hostname)"
  [ -d "$SRC/frenzy" ] && [ -d "$SRC/meld" ] || {
    echo "Setup has never run. Run 'bash bench_mv3/01_setup_login.sh' on a login node, then resubmit."; exit 1; }
  export HF_HUB_OFFLINE=1 HF_DATASETS_OFFLINE=1
fi

# ---- every model, sequentially ----
mapfile -t LABELS < <(grep -v '^#' "$HERE/models.tsv" | awk -F'\t' 'NF>=2 {print $1}')
for i in "${!LABELS[@]}"; do
  st="$OUT/${LABELS[$i]}/status.tsv"
  if [ -s "$st" ] && ! awk -F'\t' '$2 != 0 {bad=1} END {exit !bad}' "$st"; then
    echo "skip ${LABELS[$i]} (already complete)"; continue
  fi
  SLURM_ARRAY_TASK_ID=$i BENCH_HERE="$HERE" bash "$HERE/02_bench.slurm"
done

# ---- collect ----
bash "$HERE/03_collect.sh"
echo "all done: $(date)"
