#!/bin/bash
#SBATCH --job-name=cached_multisource
#SBATCH --qos=normal
#SBATCH --gpus=1
#SBATCH --cpus-per-task=4
#SBATCH --mem=64G
#SBATCH --time=24:00:00
#SBATCH -o logs/%x_%j.out

# Same recipe as run_cached_mnrl_qwen4b_r10k.slurm (Qwen3-Embedding-8B, Cached MNRL,
# FrenzyMath r200k base + module-grouped dev eval, batch 16, len 128; EPOCHS below),
# plus extra training-only sources in their native formats. Each batch of 16 is
# drawn from a single source; sources are interleaved in proportion to size.
#
# One-time setup in /gpfs/scrubbed/$USER/mathlib-ft (next to train_qwen_mnrl_v2.py):
#   cp <repo>/finetune/train_qwen_mnrl_multisource.py .
#   mkdir -p data/multisource && cp <repo>/dataset/megen/formal_nobinders_train.jsonl \
#       <repo>/dataset/merelypoolscrape/leanpool_iffs.jsonl \
#       <repo>/dataset/formal_informal_pairs/iff_docstrings.jsonl data/multisource/
#   # data that lives on other branches:
#   git -C <repo> show origin/trainingdata-mathlibdocstring:dataset/MathLibDocstrings/MathLibDocstrings_v4.19.0.jsonl > data/multisource/MathLibDocstrings_v4.19.0.jsonl
#
#   # eval holdout (login node; needs the bench data and the HF cache):
#   cp <repo>/finetune/holdout.py .
#   python holdout.py build --out holdout.jsonl --bench_dir /gpfs/scrubbed/$USER/megen-pipeline/data/bench
#   # add Putnam / textbook evals when available: --extra putnam=PATH:field1,field2[:namefield]
#
# Every training row (all sources, base included) that matches an eval item by name, exact
# text or 5-gram containment is dropped; holdout_hits.jsonl in the output dir samples the hits.
# The job refuses to start without holdout.jsonl unless HOLDOUT=none.
#
# A missing local data file stops the job (comment its SPECS line out to skip a source). Check the mix without a GPU first:
#   python train_qwen_mnrl_multisource.py --dry_run --max_rows 200000 --wrap_query --source ...
#
# --multiview (v3-style): each FrenzyMath train concept has views {informal_description,
# informal_name} (NL) and {signature, type} (Lean); per epoch it gives ONE pair of two
# distinct views drawn at random, so NL->Lean, Lean->NL, NL<->NL and Lean<->Lean all occur.
# Instruction follows the anchor (NL: --instruction, Lean: --reverse_instruction), as v3.
# Run length (dry run of the SPECS below, 2026-12-05, before the holdout): with --multiview the
# base already holds EPOCHS fresh draws and every other source is repeated EPOCHS times, so the
# whole run is ONE trainer pass of ~307k steps at EPOCHS=2 (~154k at EPOCHS=1). Shares of steps:
# theorem_search 54.5%, herald 20.7%, fineleancorpus 11.6%, base 7.2%, numina 4.2%, rest 1.7%.
# At the ~1.4 steps/s measured for Qwen3-Embedding-8B / batch 16
# (cluster_results/train_logs/mv3_megen_387636.out) that is ~61 h of training, plus ~1 h of
# baseline eval, ~1 h of post-train eval and a data rebuild per job. The dry run prints the
# exact step count and hours; check it before submitting. Cap sources (@N) to shorten it.
#
# The normal QOS caps a job at 24 h, so chain THREE jobs. Checkpoints every 2000 steps;
# --resume continues from the latest one. afternotok starts the next job only if the previous
# one did not finish (e.g. it timed out); --kill-on-invalid-dep cancels the rest once one succeeds:
#   J1=$(sbatch --parsable run_cached_mnrl_multisource.slurm)
#   J2=$(sbatch --parsable --dependency=afternotok:$J1 --kill-on-invalid-dep=yes --export=ALL,SKIP_BASELINE=1 run_cached_mnrl_multisource.slurm)
#   J3=$(sbatch --parsable --dependency=afternotok:$J2 --kill-on-invalid-dep=yes --export=ALL,SKIP_BASELINE=1 run_cached_mnrl_multisource.slurm)
# Afterwards confirm checkpoints/$RUN/metrics.json exists: without it the run did not finish,
# and any checkpoint-N is a model partway through training.
#
# LR schedule: constant after WARMUP=700 steps by default, the paper recipe (run_v3.slurm,
# v3 scheduler='warmupconstant'). The first multisource run used linear decay with 200 warmup;
# reproduce it with --export=ALL,LR_SCHEDULER=linear,WARMUP=200.
#
# Overrides: sbatch --export=ALL,RUN=my_run,MODEL=Qwen/Qwen3-Embedding-4B,MIXING=round_robin run_cached_mnrl_multisource.slurm

set -euo pipefail

cd /gpfs/scrubbed/$USER/mathlib-ft
# Same conda env as the other mathlib-ft jobs; works even if sbatch ran from an active env.
if [ -n "${CONDA_PREFIX:-}" ]; then
  unset CONDA_PREFIX CONDA_DEFAULT_ENV CONDA_SHLVL CONDA_PROMPT_MODIFIER CONDA_EXE CONDA_PYTHON_EXE _CE_CONDA _CE_M
fi
module load conda/Miniforge3-25.3.1-3
set +u; conda activate "${CONDA_ENV:-/gpfs/scrubbed/$USER/conda-envs/mathlib-ft}"; set -u
mkdir -p logs

export HF_HOME=/gpfs/scrubbed/$USER/hf_cache
export HF_DATASETS_CACHE=$HF_HOME/datasets
export TRANSFORMERS_CACHE=$HF_HOME/transformers
export HUGGINGFACE_HUB_CACHE=$HF_HOME/hub
export TORCH_HOME=$HF_HOME/torch
export XDG_CACHE_HOME=$HF_HOME
export TMPDIR=/gpfs/scrubbed/$USER/tmp
export TOKENIZERS_PARALLELISM=false
export PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
# Compute nodes may have no internet: every HF dataset and the model must already be in
# $HF_HOME (run the pre-cache step on the login node first).
export HF_HUB_OFFLINE=1 HF_DATASETS_OFFLINE=1

mkdir -p "$HF_HOME" "$HF_DATASETS_CACHE" "$TRANSFORMERS_CACHE" "$HUGGINGFACE_HUB_CACHE" "$TORCH_HOME" "$TMPDIR"

MODEL=${MODEL:-Qwen/Qwen3-Embedding-8B}
DATA_DIR=${DATA_DIR:-data/multisource}
MIXING=${MIXING:-proportional}
EPOCHS=${EPOCHS:-2}   # paper recipe (run_v3.slurm on main) trains 2 epochs
# _v2: header stripping, Herald short-name holdout, paper LR schedule. A new name so --resume
# never continues a checkpoint of the first run (different data and LR schedule state).
RUN=${RUN:-cached_mnrl_multisource_qwen8b_r200k_ep${EPOCHS}_v2}
LR_SCHEDULER=${LR_SCHEDULER:-constant_with_warmup}
WARMUP=${WARMUP:-700}
HOLDOUT=${HOLDOUT:-holdout.jsonl}
HOLDOUT_ARGS=()
if [ "$HOLDOUT" != none ]; then
  [ -s "$HOLDOUT" ] || { echo "[error] $HOLDOUT missing: build it (see header) or set HOLDOUT=none" >&2; exit 1; }
  HOLDOUT_ARGS=(--holdout "$HOLDOUT")
fi

# NAME=FILE[@CAP]. No caps: every source is used in full (add @N to cap one).
SPECS=(
  "formal_nobinders=formal_nobinders_train.jsonl"
  "mathlib_docstrings=MathLibDocstrings_v4.19.0.jsonl"
  "leanpool=leanpool_iffs.jsonl"
  "iff_docstrings=iff_docstrings.jsonl"
  # "implies=implies_pairs.jsonl"   # one-way implications; also needs --allow_implies
  # Hugging Face sources (downloaded into $HF_HOME on first use). Full sizes:
  # Herald 580k, FineLeanCorpus v1 286k, theorem-search 1.34M (all public).
  "herald=hf:FrenzyMath/Herald_statements"
  "fineleancorpus=hf:m-a-p/FineLeanCorpus"
  # NuminaMath-LEAN: 104k competition problems -> Lean statements (84k autoformalised).
  # Listed after FineLeanCorpus so --cross_source_dedup keeps the FineLeanCorpus copy.
  "numina=hf:AI-MO/NuminaMath-LEAN"
  "theorem_search=hf:uw-math-ai/theorem-search-dataset"
)

SOURCE_ARGS=()
for spec in "${SPECS[@]}"; do
  name=${spec%%=*}; rest=${spec#*=}; file=${rest%@*}
  cap=""; [[ "$rest" == *@* ]] && cap="@${rest##*@}"
  if [[ "$file" == hf:* ]]; then
    SOURCE_ARGS+=(--source "$name=$file$cap")
  elif [ -s "$DATA_DIR/$file" ]; then
    SOURCE_ARGS+=(--source "$name=$DATA_DIR/$file$cap")
  else
    echo "[error] $name: $DATA_DIR/$file not found (see setup at the top)" >&2
    exit 1
  fi
done

echo "MODEL=$MODEL RUN=$RUN EPOCHS=$EPOCHS MIXING=$MIXING HOLDOUT=$HOLDOUT LR_SCHEDULER=$LR_SCHEDULER WARMUP=$WARMUP"
echo "SOURCES: ${SOURCE_ARGS[*]:-none (base only)}"

python train_qwen_mnrl_multisource.py \
  --device cuda \
  --model_name "$MODEL" \
  --wrap_query \
  --max_rows 200000 \
  --multiview \
  --no_hard_negatives \
  --cross_source_dedup \
  ${HOLDOUT_ARGS[@]+"${HOLDOUT_ARGS[@]}"} \
  --epochs "$EPOCHS" \
  --batch_size 16 \
  --max_seq_len 128 \
  --lr_scheduler "$LR_SCHEDULER" \
  --warmup_steps "$WARMUP" \
  --eval_batch_size 8 \
  --mixing "$MIXING" \
  --resume \
  ${SKIP_BASELINE:+--skip_baseline} \
  ${SOURCE_ARGS[@]+"${SOURCE_ARGS[@]}"} \
  --output_dir checkpoints/$RUN \
  --checkpoint_dir checkpoints/ckpt_$RUN


# cached_mnrl_multisource_{model}_r{# base rows}_ep{# epochs}
