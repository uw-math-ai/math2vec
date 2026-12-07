#!/bin/bash
# Step 2 -- run on a login node. Submits one GPU job per model in models.tsv.
#   bash bench_mv3/02_submit.sh
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$HERE/config.sh"
mkdir -p "$OUT/logs"
n=$(grep -v '^#' "$HERE/models.tsv" | awk -F'\t' 'NF>=2' | wc -l)
[ "$n" -gt 0 ] || { echo "no models in models.tsv"; exit 1; }
# Clear conda state from this shell so the job never trips Lmod's "Conda is already active".
env -u CONDA_PREFIX -u CONDA_DEFAULT_ENV -u CONDA_SHLVL -u CONDA_EXE -u CONDA_PYTHON_EXE \
  sbatch --account="$SLURM_ACCOUNT" --partition="$SLURM_PARTITION" \
  --array=0-$((n - 1)) --output="$OUT/logs/bench_%A_%a.out" \
  --export=ALL,BENCH_HERE="$HERE" "$HERE/02_bench.slurm"
echo "Submitted $n model jobs. Watch with:  squeue -u $USER"
echo "When all are done:  bash $BENCH/03_collect.sh"
