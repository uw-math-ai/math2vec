#!/bin/bash
# Step 1 -- run on a LOGIN node (needs internet, no GPU).
#   bash bench_mv3/01_setup_login.sh
# Fetches the benchmark code from GitHub, pre-downloads the models and the
# FrenzyMath dataset, checks train/test overlap, and searches the cluster for
# the Gemma-judged benchmark. Safe to re-run.
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$HERE/config.sh"
mkdir -p "$SRC" "$SETUP_OUT" "$OUT"
export HF_HOME=$HF_HOME_DIR
PY="$ENV_FT/bin/python"
ok() { echo "  OK   $*"; }
bad() { echo "  FAIL $*"; }

echo "== 0. environment"
[ -x "$PY" ] && ok "train env python: $PY" || bad "missing $PY (edit ENV_FT in config.sh)"
[ -x "$ENV_MIRB/bin/python" ] && ok "MIRB env python" || bad "missing $ENV_MIRB/bin/python"
[ -f "$TRAINER" ] && ok "trainer: $TRAINER" || bad "missing $TRAINER (edit REPO in config.sh)"
[ -f "$MELD_PAIRS" ] && [ -f "$MELD_DISTRACTORS" ] && ok "MELD json files" || bad "MELD json files missing"
[ -f "$MIRB_DIR/load_safetensors_model.py" ] && ok "MIRB loader" || bad "missing $MIRB_DIR/load_safetensors_model.py"

echo "== 1. benchmark code from GitHub"
fetch_branch() {  # $1 branch  $2 dest
  if [ -d "$2/.git" ]; then git -C "$2" pull -q --ff-only && ok "$1 (updated)";
  else git clone -q --depth 1 -b "$1" https://github.com/uw-math-ai/math2vec "$2" && ok "$1"; fi
}
fetch_branch benchmarking_MTEB_on_frenzy_math "$SRC/frenzy"
fetch_branch meld-eval-a1-arms "$SRC/meld"

echo "== 2. models into $HF_HOME (skips any already cached; ~16 GB per 8B model)"
grep -v '^#' "$HERE/models.tsv" | awk -F'\t' 'NF>=2 {print $2}' | while read -r ref; do
  if [ -d "$ref" ]; then
    [ -f "$ref/config.json" ] && ok "local checkpoint $ref" || bad "no config.json in $ref"
  else
    "$PY" -c "from huggingface_hub import snapshot_download as s; s('$ref')" >/dev/null 2>&1 \
      && ok "$ref" || bad "$ref (download failed -- private/gated or wrong id?)"
  fi
done

echo "== 3. FrenzyMath dataset"
"$PY" -c "import datasets; d=datasets.load_dataset('saharshb/mathlib-informal-split'); print('  ', {k: len(v) for k, v in d.items()})" \
  && ok "saharshb/mathlib-informal-split" || bad "FrenzyMath dataset"

echo "== 4. train/test overlap (is FrenzyMath test in-domain for our fine-tunes?)"
"$PY" "$HERE/lib/overlap_check.py" --out "$SETUP_OUT/frenzymath_overlap.json" $TRAIN_JSONLS \
  && ok "wrote $SETUP_OUT/frenzymath_overlap.json" || bad "overlap check"

echo "== 5. search for the Gemma-judged benchmark (read-only, ~1-3 min)"
bash "$HERE/lib/find_gemma.sh" > "$SETUP_OUT/gemma_search.txt" 2>&1
ok "wrote $SETUP_OUT/gemma_search.txt ($(grep -c . "$SETUP_OUT/gemma_search.txt") lines)"
sed -n '1,40p' "$SETUP_OUT/gemma_search.txt"

echo
echo "Setup done. Any FAIL above needs fixing before step 2:"
echo "  bash $BENCH/02_submit.sh"
