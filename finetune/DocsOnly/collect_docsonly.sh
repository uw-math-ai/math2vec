#!/bin/bash
# ---------------------------------------------------------------------------
# Docs-only experiment: print everything the summary needs, in one command.
# Login node, no GPU. Safe to re-run; only reads (plus collect.sh's
# runinfo.json sidecars next to the new checkpoints).
#
#   bash repo/finetune/DocsOnly/collect_docsonly.sh 2>&1 | tee logs/collect_docsonly.log
#
# Then paste the whole output back to Claude.
# No `set -e`: a missing piece prints MISSING and the rest still comes through.
# ---------------------------------------------------------------------------
set -uo pipefail

WORK=/gpfs/scrubbed/$USER/mathlib-ft
REPO=$WORK/repo
D=$REPO/finetune/DocsOnly
SINCE=${SINCE:-$(date -d '10 days ago' +%Y-%m-%d 2>/dev/null || date -v-10d +%Y-%m-%d)}
NEW_RUNS="mv3_qwen8b_docsonly_ep2 mv3_qwen8b_a1only_ep2"
JOBS_RE='mv3_qwen8b_docsonly_ep2|mv3_qwen8b_a1only_ep2|meld_eval|mv3_docstring_eval_docs2'

cd "$WORK" || { echo "FATAL: no $WORK"; exit 2; }
hr()  { echo; echo "================================================================"; echo "$*"; echo "================================================================"; }

echo "Docs-only collection -- $(date)"
echo "host $(hostname) | repo $(git -C "$REPO" rev-parse --short HEAD 2>/dev/null) on $(git -C "$REPO" rev-parse --abbrev-ref HEAD 2>/dev/null)"

hr "1. JOBS AND GPU-HOURS (sacct since $SINCE)"
sacct -u "$USER" -X -P --starttime "$SINCE" -o JobID,JobName,State,Elapsed,ElapsedRaw,AllocTRES,Start,End 2>/dev/null \
  | awk -F'|' -v re="$JOBS_RE" 'NR==1 || $2 ~ re' | column -t -s'|' || echo "sacct unavailable"
echo
sacct -u "$USER" -X -n -P --starttime "$SINCE" -o JobID,JobName,State,ElapsedRaw,AllocTRES 2>/dev/null \
  | awk -F'|' -v re="$JOBS_RE" '
      $2 ~ re { g=1; if (match($5, /gres\/gpu=[0-9]+/)) g=substr($5, RSTART+9, RLENGTH-9)+0
                h=$4/3600*g; tot+=h; printf "  %-12s %-28s %-10s %6.2f GPU-h\n", $1, $2, $3, h }
      END { printf "\n  TOTAL %.2f GPU-hours (~$%.2f at $0.90/GPU-h)\n", tot, tot*0.90 }'
echo "  NOTE: meld_eval / mv3_docstring_eval_docs2 in this window may include older jobs; check the dates."

hr "2. PRE-FLIGHT SUMMARY"
if [ -f logs/preflight_docsonly.log ]; then
  grep -E 'PASS|STOP|WARN|^\s+\[(identity|extra|docsonly)\]' logs/preflight_docsonly.log
else
  echo "MISSING logs/preflight_docsonly.log"
fi

hr "3. TRAINING LOGS: [extra] / [docsonly] lines, step count, errors"
for RUN in $NEW_RUNS; do
  echo "---- $RUN"
  LOG=$(ls -t logs/${RUN}_*.out 2>/dev/null | head -1)
  if [ -z "$LOG" ]; then echo "  no log (not submitted)"; continue; fi
  echo "  log: $LOG"
  grep -E '^\[(extra|docsonly)\]|^Base dataset:|^\[lr schedule\]|^Training time|^FT Recall@1' "$LOG" | sed 's/^/  /'
  grep -iE 'Traceback|CUDA out of memory|nan loss|CANCELLED|DUE TO' "$LOG" | head -5 | sed 's/^/  ERR: /'
done

hr "4. runinfo.json sidecars (collect.sh) for the new runs"
for RUN in $NEW_RUNS; do
  [ -d "checkpoints/$RUN" ] && bash "$REPO/finetune/MathLibDocstrings/collect.sh" "$RUN" 2>&1 \
    | grep -E 'RUN:|state=|metrics.json|WARNING' | sed 's/^/  /'
done

hr "5. report.py: dev-set identity across runs (metrics.json on scratch)"
RUNDIRS=""
for RUN in mv3_qwen8b_paper_ep2 mv3_qwen8b_a1_ep2 mv3_qwen8b_docs2_ep2 mv3_qwen8b_docs2sum_ep2 $NEW_RUNS; do
  [ -f "checkpoints/$RUN/metrics.json" ] && RUNDIRS="$RUNDIRS checkpoints/$RUN"
done
# shellcheck disable=SC2086
[ -n "$RUNDIRS" ] && python3 "$REPO/finetune/MathLibDocstrings/report.py" $RUNDIRS \
  | awk '/=== Dev-set identity check/{on=1} /=== \[extra\] counts/{on=0} on'
echo "(the named tables below are the ones to read; report.py's own cross-run table labels runs by role)"

hr "6. NAMED REPORT: main benchmark, MELD, paired tests, docstring eval"
python3 "$D/docsonly_report.py"

hr "7. DISK"
df -h /gpfs/scrubbed 2>/dev/null | tail -1
du -sh checkpoints/mv3_qwen8b_docsonly_ep2 checkpoints/ckpt_mv3_qwen8b_docsonly_ep2 \
       checkpoints/mv3_qwen8b_a1only_ep2 checkpoints/ckpt_mv3_qwen8b_a1only_ep2 2>/dev/null

hr "END -- paste this whole output back to Claude"
