#!/bin/bash
# Run every benchmark on ONE model (MODEL_LABEL, MODEL_REF), then re-collect results_all.json.
# Normally started by submit_mathleap_finelean.sh once its training job succeeds.
#SBATCH --job-name=m2v_bench_one
#SBATCH --account=mathai
#SBATCH --partition=gpu-h200
#SBATCH --qos=normal
#SBATCH --gpus=1
#SBATCH --cpus-per-task=8
#SBATCH --mem=128G
#SBATCH --time=24:00:00
#SBATCH -o %x_%j.out

set -uo pipefail
HERE="${BENCH_HERE:?}"
: "${MODEL_LABEL:?}" "${MODEL_REF:?}"
source "$HERE/config.sh"
bash "$HERE/02_bench.slurm"
bash "$HERE/03_collect.sh"
