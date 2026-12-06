#!/bin/bash
# ---------------------------------------------------------------------------
# Docs-only experiment: decide, per model, whether MELD rescores it from its
# checkpoint or takes its archived per-query JSON, and (with --submit) submit
# ONE meld_eval.slurm job for every model whose checkpoint exists.
#
#   bash repo/finetune/DocsOnly/meld_models.sh            # print the plan only
#   bash repo/finetune/DocsOnly/meld_models.sh --submit   # print it and sbatch
#
# Results go to results/meld_docsonly/ so Dec 3's results/meld/ stays the
# reference that rescored models are checked against (docsonly_report.py).
# Login node. Safe to re-run.
# ---------------------------------------------------------------------------
set -uo pipefail
WORK=/gpfs/scrubbed/$USER/mathlib-ft
cd "$WORK" || { echo "FATAL: no $WORK"; exit 2; }
ARCH=/gpfs/projects/mathai/math2vec/experiments/$USER

# label:run  -- labels match Dec 3's results/meld/*.json so ranks can be compared
SPECS="paper:mv3_qwen8b_paper_ep2 a1:mv3_qwen8b_a1_ep2 docs2_arm1:mv3_qwen8b_docs2_ep2 docs2_arm2:mv3_qwen8b_docs2sum_ep2 docsonly:mv3_qwen8b_docsonly_ep2 a1only:mv3_qwen8b_a1only_ep2"

MODELS="stock_qwen8b=Qwen/Qwen3-Embedding-8B"
printf "%-12s %-26s %s\n" label run source
printf "%-12s %-26s %s\n" stock_qwen8b Qwen/Qwen3-Embedding-8B "rescore (HF cache)"
MISSING_NEW=0
for spec in $SPECS; do
  label=${spec%%:*}; run=${spec##*:}
  if [ -f "checkpoints/$run/config.json" ]; then
    MODELS="$MODELS $label=checkpoints/$run"
    src="rescore (checkpoints/$run)"
  else
    src="ARCHIVE:"
    for f in results/meld/$label.json "$ARCH/MathlibDocs2/meld/$label.json"; do
      if [ -f "$f" ]; then src="archive ($f)"; break; fi
    done
    case "$label" in
      docsonly) src="NOT TRAINED -- no checkpoint"; MISSING_NEW=1 ;;
      a1only)   src="not trained (optional) -- skipped" ;;
      *) [ "$src" = "ARCHIVE:" ] && src="MISSING: no checkpoint and no archived JSON" ;;
    esac
  fi
  printf "%-12s %-26s %s\n" "$label" "$run" "$src"
done
echo
echo "MODELS=$MODELS"

if [ "${1:-}" = "--submit" ]; then
  if [ $MISSING_NEW -ne 0 ]; then
    echo "STOP: checkpoints/mv3_qwen8b_docsonly_ep2 has no config.json -- training has not finished."
    exit 1
  fi
  if [ ! -f data/meld/adversarial_theorem_pairs_2.json ] || [ ! -f data/meld/distractors_all.json ]; then
    echo "STOP: data/meld is missing its two files; see step 7 of the runbook to download them."
    exit 1
  fi
  unset CONDA_PREFIX CONDA_DEFAULT_ENV CONDA_SHLVL CONDA_PROMPT_MODIFIER CONDA_EXE CONDA_PYTHON_EXE _CE_CONDA _CE_M
  mkdir -p results/meld_docsonly
  sbatch --export="ALL,MODELS=$MODELS,OUT_DIR=results/meld_docsonly" meld_eval.slurm   # staged copy, as on Dec 1 / Dec 3
fi
