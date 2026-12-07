#!/bin/bash
# Re-run chosen benchmarks for every model in models.tsv, then re-collect.
# Default: MIRB (with the cuDNN fix) and the Gemma-judged retrieval.
#   sbatch bench_mv3/rerun.slurm
#   sbatch --export=ALL,STEPS=gemma bench_mv3/rerun.slurm     # just one
# Results from steps not named here are kept.
#SBATCH --job-name=m2v_rerun
#SBATCH --account=mathai
#SBATCH --partition=gpu-h200
#SBATCH --qos=normal
#SBATCH --gpus=1
#SBATCH --cpus-per-task=8
#SBATCH --mem=128G
#SBATCH --time=12:00:00
#SBATCH --output=bench_mv3_rerun_%j.out

set -uo pipefail
SD="${SLURM_SUBMIT_DIR:-$PWD}"
if [ -f "$SD/bench_mv3/config.sh" ]; then HERE="$SD/bench_mv3"
elif [ -f "$SD/config.sh" ]; then HERE="$SD"
else HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; fi
source "$HERE/config.sh"
unset CONDA_PREFIX CONDA_DEFAULT_ENV CONDA_SHLVL CONDA_EXE CONDA_PYTHON_EXE 2>/dev/null

STEPS="${STEPS:-mirb gemma}"
echo "steps: $STEPS"
mapfile -t LABELS < <(grep -v '^#' "$HERE/models.tsv" | awk -F'\t' 'NF>=2 {print $1}')
mapfile -t REFS < <(grep -v '^#' "$HERE/models.tsv" | awk -F'\t' 'NF>=2 {print $2}')
for i in "${!LABELS[@]}"; do
  # a local checkpoint still being trained (e.g. by submit_mathleap_finelean.sh) is benchmarked by its own job
  if [[ "${REFS[$i]}" == /* ]] && [ ! -f "${REFS[$i]}/config.json" ]; then echo "skip ${LABELS[$i]}: ${REFS[$i]} not saved yet"; continue; fi
  STEPS="$STEPS" SLURM_ARRAY_TASK_ID=$i BENCH_HERE="$HERE" bash "$HERE/02_bench.slurm"
  grep -h -E "TASK FAILED|gemma[>=]" "$OUT/${LABELS[$i]}"/{mirb,gemma}.log 2>/dev/null | head -8
done
bash "$HERE/03_collect.sh"
