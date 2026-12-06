#!/bin/bash
#SBATCH --job-name=m2v_quick
#SBATCH --account=mathai
#SBATCH --partition=gpu-h200
#SBATCH --qos=normal
#SBATCH --gpus=1
#SBATCH --cpus-per-task=8
#SBATCH --mem=96G
#SBATCH --time=03:00:00
#SBATCH -o %x_%j.out

source "${BENCH_HERE:-$SLURM_SUBMIT_DIR/bench_mv3}/config.sh"
export HF_HOME=$HF_HOME_DIR TOKENIZERS_PARALLELISM=false PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True

for field in type signature; do
  $ENV_FT/bin/python $SRC/frenzy/benchmarking/src/frenzymath_benchmark.py \
    --model-name "$MODEL" --lean-field $field \
    --directions informal_to_lean,lean_to_informal \
    --query-split test --corpus-splits train,val,test \
    --max-query-items ${N_QUERIES:-1000} --query-shuffle \
    --batch-size 16 --device cuda --dtype bfloat16 \
    --results-dir $OUT/quick/$LABEL --run-label ${LABEL}_$field
done
