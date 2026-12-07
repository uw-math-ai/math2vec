#!/bin/bash
# One array task = one model x every benchmark. Submit via 02_submit.sh.
#SBATCH --job-name=m2v_bench
#SBATCH --qos=normal
#SBATCH --gpus=1
#SBATCH --cpus-per-task=8
#SBATCH --mem=128G
#SBATCH --time=12:00:00

set -uo pipefail
HERE="${BENCH_HERE:?submit with 02_submit.sh}"
source "$HERE/config.sh"

if [ -n "${MODEL_LABEL:-}" ] && [ -n "${MODEL_REF:-}" ]; then   # one named model (bench_one.slurm)
  LABEL=$MODEL_LABEL; MODEL=$MODEL_REF
else
  line=$(grep -v '^#' "$HERE/models.tsv" | awk -F'\t' 'NF>=2' | sed -n "$((SLURM_ARRAY_TASK_ID + 1))p")
  LABEL=$(printf '%s' "$line" | cut -f1)
  MODEL=$(printf '%s' "$line" | cut -f2)
fi
[ -n "$LABEL" ] && [ -n "$MODEL" ] || { echo "no model for task $SLURM_ARRAY_TASK_ID"; exit 1; }

MOUT=$OUT/$LABEL
mkdir -p "$MOUT"
STATUS=$MOUT/status.tsv
STEPS="${STEPS:-meld frenzymath mirb gemma}"
has() { [[ " $STEPS " == *" $1 "* ]]; }
touch "$STATUS"
for st in $STEPS; do sed -i "/^${st}\(_[a-z]*\)\?\t/d" "$STATUS"; done

export HF_HOME=$HF_HOME_DIR
export HF_HUB_DISABLE_XET=1
export TOKENIZERS_PARALLELISM=false
export PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
export TMPDIR=$USER_SCR/tmp; mkdir -p "$TMPDIR"
PY="$ENV_FT/bin/python"

echo "model: $LABEL <- $MODEL   host: $(hostname)   start: $(date)"
nvidia-smi --query-gpu=name,memory.total --format=csv,noheader || true

step() {  # $1 name, rest = command. Records status + wall time; never aborts the job.
  local name=$1; shift
  local t0=$(date +%s)
  echo; echo "=================== $name ==================="
  "$@" > "$MOUT/$name.log" 2>&1
  local rc=$?
  tail -n 25 "$MOUT/$name.log"
  printf '%s\t%s\t%s\n' "$name" "$rc" "$(( $(date +%s) - t0 ))" >> "$STATUS"
  echo "[$name] exit=$rc"
}

# ---- 1. MELD: same script and settings as the meld-eval-a1-arms runbook ----
has meld && step meld "$PY" "$SRC/meld/finetune/MathLibDocstrings/meld_eval.py" \
  --models "$LABEL=$MODEL" --trainer "$TRAINER" \
  --meld_pairs "$MELD_PAIRS" --meld_distractors "$MELD_DISTRACTORS" \
  --out_dir "$MOUT/meld" --device cuda --batch_size 16

# ---- 2. FrenzyMath: test queries vs train+val+test corpus, both Lean fields, both directions ----
has frenzymath && for field in type signature; do
  step "frenzymath_$field" "$PY" "$SRC/frenzy/benchmarking/src/frenzymath_benchmark.py" \
    --model-name "$MODEL" --lean-field "$field" \
    --directions informal_to_lean,lean_to_informal \
    --query-split test --corpus-splits train,val,test \
    --batch-size 16 --device cuda --dtype bfloat16 \
    --results-dir "$MOUT/frenzymath" --run-label "${LABEL}_${field}" \
    --embedding-cache-dir "$MOUT/frenzymath/_cache"
done

# ---- 3. MIRB (Leo's fork of MTEB), same loader as mirb/run_mirb.slurm ----
mirb_run() (
  cd "$MIRB_DIR" && MODEL_REF="$MODEL" MIRB_TASKS_ENV="$MIRB_TASKS" MIRB_OUT="$MOUT/mirb" \
  LD_LIBRARY_PATH="$ENV_MIRB/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" \
  "$ENV_MIRB/bin/python" - <<'EOF'
import glob, os
# Import mteb (and with it pyarrow) BEFORE torch: torch pulls in the system libstdc++,
# which is too old for this env's pyarrow (GLIBCXX_3.4.31 not found).
import mteb
import torch
# H200 + this env's torch: the cuDNN attention kernel fails ("No valid execution plans built").
torch.backends.cuda.enable_cudnn_sdp(False)
torch.backends.cudnn.enabled = False
from load_safetensors_model import load_embedding_model

out_root = os.environ["MIRB_OUT"]
tasks = [x.strip() for x in os.environ["MIRB_TASKS_ENV"].split(",") if x.strip()]
done = [t for t in tasks if glob.glob(os.path.join(out_root, t, "**", f"{t}.json"), recursive=True)]
for t in done:
    print("task:", t, "already has results -- skipped", flush=True)
todo = [t for t in tasks if t not in done]
if todo:
    model, tag = load_embedding_model(os.environ["MODEL_REF"])
    print("resolved model tag:", tag, flush=True)
for t in todo:
    print("task:", t, flush=True)
    try:
        mteb.MTEB(tasks=mteb.get_tasks(tasks=[t])).run(
            model, output_folder=os.path.join(out_root, t),
            encode_kwargs={"batch_size": 16})
    except Exception as e:  # keep going so one bad task does not lose the rest
        print(f"TASK FAILED {t}: {type(e).__name__}: {e}", flush=True)
EOF
)
has mirb && step mirb mirb_run

# ---- 4. Gemma-judged retrieval (>=1 / >=2 / =3 slices) ----
if has gemma; then
  if [ -n "$GEMMA_CMD" ]; then
    cmd=${GEMMA_CMD//\{MODEL\}/$MODEL}; cmd=${cmd//\{OUT\}/$MOUT}
    step gemma bash -c "$cmd"
  elif [ -r "$GEMMA_SOURCE" ] && [ -r "$GEMMA_JUDGED" ]; then
    step gemma "$PY" "$HERE/lib/gemma_eval.py" --model "$MODEL" --label "$LABEL" \
      --trainer "$TRAINER" --source "$GEMMA_SOURCE" --judged "$GEMMA_JUDGED" \
      --out "$MOUT/gemma.json" --device cuda --batch_size 16 --max_seq_len 512
  else
    echo "gemma: cannot read $GEMMA_SOURCE or $GEMMA_JUDGED -- skipped"
  fi
fi

# drop the large embedding caches; results and logs stay
rm -rf "$MOUT/frenzymath/_cache" 2>/dev/null
find "$MOUT/frenzymath" -name '*.npy' -delete 2>/dev/null
echo; echo "done: $(date)"; cat "$STATUS"
