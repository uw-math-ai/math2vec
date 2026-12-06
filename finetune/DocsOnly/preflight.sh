#!/bin/bash
# ---------------------------------------------------------------------------
# Docs-only experiment -- LOGIN-NODE PRE-FLIGHT. CPU only, no GPU, ~5-10 min.
#
#   cd /gpfs/scrubbed/$USER/mathlib-ft
#   bash repo/finetune/DocsOnly/preflight.sh 2>&1 | tee logs/preflight_docsonly.log
#
# Checks, each with a stop rule (the summary at the end says PASS or STOP):
#   1. sha256 of the Arm 1 file and the A1 file
#   2. validate_extra.py PASS on both (the trainer's own record parser)
#   3. --build_only dry run, docs-only and A1-only: identity, [extra], [docsonly]
#      must equal the counts reproduced locally on 2026-12-05
#   4. free space on /gpfs/scrubbed >= 100 GB
# Exits non-zero if anything says STOP. Activates conda only inside this script,
# so your shell is unchanged (still run the unset line before sbatch).
# ---------------------------------------------------------------------------
set -uo pipefail

WORK=/gpfs/scrubbed/$USER/mathlib-ft
cd "$WORK" || { echo "FATAL: no $WORK"; exit 2; }
D=repo/finetune/DocsOnly
TRAINER=train_qwen_mnrl_multiview_v3_tg_docsonly.py   # the staged copy run_docsonly.slurm runs
ARM1=data/extra_arm1_a1_defs_summaries.jsonl
A1=data/MathLibDocstrings_v4.19.0.jsonl
ARM1_SHA=83fe5e35e7ac65db351fac8584e0d73962825ed63c14eb27591a730fd632c4c5
A1_SHA=da823e1476c4b1b6dee9ba1efeaa320768ab5605f2b61796001828dc917345d3
# MathlibViews.jsonl as served by uw-math-ai/Math2Vec-embedding-dataset (checked 2026-12-05).
# A mismatch is a WARN, not a STOP: the identity check in step 3 is what decides.
BASE_SHA=35429d95df22cb4abe4fbaef276eac9f6e4da229e906d0b5f9c12f11b66a38a5
MIN_FREE_GB=100

FAIL=0; WARN=0
stop() { echo "  STOP: $*"; FAIL=1; }
ok()   { echo "  PASS: $*"; }
warn() { echo "  WARN: $*"; WARN=1; }

echo "Docs-only pre-flight -- $(date) -- repo $(git -C repo rev-parse --short HEAD) on $(git -C repo rev-parse --abbrev-ref HEAD)"

module load conda/Miniforge3-25.3.1-3
set +u; conda activate /gpfs/scrubbed/$USER/conda-envs/mathlib-ft; set -u
export HF_HOME=/gpfs/scrubbed/$USER/hf_cache
export TMPDIR=/gpfs/scrubbed/$USER/tmp
mkdir -p "$TMPDIR" logs

echo; echo "#### 0. STAGED FILES (workspace root) == repo copies"
for f in "$TRAINER" run_docsonly.slurm; do
  if cmp -s "$f" "$D/$f"; then ok "$f matches $D/$f"; else stop "$f missing or differs from $D/$f (re-run RUNBOOK step 1)"; fi
done
for f in meld_eval.slurm:repo/finetune/MathLibDocstrings docs2_docstring_eval.slurm:repo/finetune/MathlibDocs2; do
  n=${f%%:*}; src=${f##*:}
  if cmp -s "$n" "$src/$n"; then ok "$n matches $src/$n"; else stop "$n missing or differs from $src/$n (re-run RUNBOOK step 1)"; fi
done

echo; echo "#### 1. CHECKSUMS"
for pair in "$ARM1 $ARM1_SHA" "$A1 $A1_SHA"; do
  set -- $pair
  if [ ! -f "$1" ]; then stop "$1 missing"; continue; fi
  got=$(sha256sum "$1" | cut -d' ' -f1)
  if [ "$got" = "$2" ]; then ok "$1 $got"; else stop "$1 sha256 $got, expected $2"; fi
done
if [ -f data/MathlibViews.jsonl ]; then
  got=$(sha256sum data/MathlibViews.jsonl | cut -d' ' -f1)
  if [ "$got" = "$BASE_SHA" ]; then ok "data/MathlibViews.jsonl $got"
  else warn "data/MathlibViews.jsonl sha256 $got differs from the HF copy; step 3 decides"; fi
else
  stop "data/MathlibViews.jsonl missing"
fi

echo; echo "#### 2. validate_extra.py (trainer's own parser)"
out=$(python3 -I repo/finetune/MathlibDocs2/validate_extra.py "$TRAINER" "$ARM1" "$A1" 2>&1)
echo "$out" | sed 's/^/  /'
n_pass=$(echo "$out" | grep -c 'RESULT: PASS')
if [ "$n_pass" = "2" ]; then ok "both files parse"; else stop "validate_extra did not PASS both files"; fi

echo; echo "#### 3. --build_only dry runs (no model load)"
EXP_ID="[identity] concepts_total=133621 train=118334 dev=15287 n_dev_used=15287 corpus_size=133621"
EXP_ARM1_EXTRA="[extra] extra_in=45267, drop_dev_id=1593, drop_dev_module=2921, merged_into_train=13604, nl_views_added=14166, new_train_only=27149"
EXP_ARM1_DOCS="[docsonly] train_concepts=40753 train_pairs=40753 base_anchor_strings_in_train=0 dropped_base_only_concepts=104730"
EXP_A1_EXTRA="[extra] extra_in=18747, drop_dev_id=1497, drop_dev_module=399, merged_into_train=13004, nl_views_added=13004, new_train_only=3847"
EXP_A1_DOCS="[docsonly] train_concepts=16851 train_pairs=16851 base_anchor_strings_in_train=0 dropped_base_only_concepts=105330"

dry() {  # name extra exp_extra exp_docs
  local name=$1 extra=$2 exp_extra=$3 exp_docs=$4 log=logs/buildonly_$1.log
  echo "  -- $name ($extra) -> $log"
  python "$TRAINER" --local_jsonl data/MathlibViews.jsonl --extra_train_jsonl "$extra" \
    --drop_base_train --build_only --wrap_query --epochs 2 --batch_size 16 \
    --max_seq_len 128 --warmup_steps 700 --n_hard_negs 1000 \
    --output_dir "$TMPDIR/buildonly_$name" --checkpoint_dir "$TMPDIR/buildonly_ckpt_$name" \
    > "$log" 2>&1
  local rc=$?
  grep -E '^\[(identity|extra|docsonly)\]' "$log" | sed 's/^/     /'
  [ $rc -eq 0 ] || { stop "$name: trainer exited $rc (tail $log)"; tail -5 "$log" | sed 's/^/     /'; return; }
  grep -qxF "$EXP_ID" "$log"     && ok "$name identity block"  || stop "$name identity block differs from: $EXP_ID"
  grep -qxF "$exp_extra" "$log"  && ok "$name [extra] line"    || stop "$name [extra] differs from: $exp_extra"
  grep -qxF "$exp_docs" "$log"   && ok "$name [docsonly] line" || stop "$name [docsonly] differs from: $exp_docs"
}
dry docsonly "$ARM1" "$EXP_ARM1_EXTRA" "$EXP_ARM1_DOCS"
dry a1only   "$A1"   "$EXP_A1_EXTRA"   "$EXP_A1_DOCS"
rm -rf "$TMPDIR"/buildonly_*

echo; echo "#### 4. DISK"
df -h /gpfs/scrubbed /gpfs/projects 2>/dev/null | sed 's/^/  /'
command -v hyakstorage >/dev/null 2>&1 && hyakstorage 2>/dev/null | sed 's/^/  /'
free_gb=$(df -BG --output=avail /gpfs/scrubbed 2>/dev/null | tail -1 | tr -dc '0-9')
if [ -z "$free_gb" ]; then warn "could not read free space on /gpfs/scrubbed"
elif [ "$free_gb" -ge "$MIN_FREE_GB" ]; then ok "/gpfs/scrubbed has ${free_gb} GB free (need >= $MIN_FREE_GB)"
else stop "/gpfs/scrubbed has only ${free_gb} GB free (need >= $MIN_FREE_GB: ~15 GB final + intermediate checkpoints per run)"; fi
du -sh checkpoints 2>/dev/null | sed 's/^/  checkpoints: /'

echo; echo "################ SUMMARY ################"
if [ $FAIL -ne 0 ]; then
  echo "PRE-FLIGHT: STOP -- do not submit. Paste this whole log back to Claude."
  exit 1
fi
[ $WARN -ne 0 ] && echo "PRE-FLIGHT: PASS with warnings (read them above)" || echo "PRE-FLIGHT: PASS -- safe to submit"
