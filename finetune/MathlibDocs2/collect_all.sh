#!/bin/bash
# ---------------------------------------------------------------------------
# MathlibDocs2: print everything the write-up needs, in one command.
# Login node, no GPU. Safe to re-run; only ever reads, plus the runinfo.json
# sidecars collect.sh writes next to each checkpoint.
#
#   bash repo/finetune/MathlibDocs2/collect_all.sh 2>&1 | tee logs/collect_all.log
#
# Then paste the whole output back to Claude.
#
# Deliberately does NOT use `set -e`: a missing piece should print MISSING and
# let the rest of the report through, not abort it.
# ---------------------------------------------------------------------------
set -uo pipefail

WORK=/gpfs/scrubbed/$USER/mathlib-ft
REPO=$WORK/repo
D=$REPO/finetune/MathLibDocstrings
D2=$REPO/finetune/MathlibDocs2

BASELINE=${BASELINE:-mv3_qwen8b_a1_ep2}
ARM1=${ARM1:-mv3_qwen8b_docs2_ep2}
ARM2=${ARM2:-mv3_qwen8b_docs2sum_ep2}
SINCE=${SINCE:-$(date -d '14 days ago' +%Y-%m-%d 2>/dev/null || date -v-14d +%Y-%m-%d)}

cd "$WORK" || { echo "FATAL: no $WORK"; exit 2; }

hr()  { echo; echo "================================================================"; echo "$*"; echo "================================================================"; }
sub() { echo; echo "---- $* ----"; }
have() { [ -e "$1" ]; }

echo "MathlibDocs2 collection -- $(date)"
echo "user $USER | host $(hostname) | workspace $WORK"
echo "baseline=$BASELINE arm1=$ARM1 arm2=$ARM2"
echo "repo: $(git -C "$REPO" rev-parse --short HEAD 2>/dev/null) on $(git -C "$REPO" rev-parse --abbrev-ref HEAD 2>/dev/null)"

# ---------------------------------------------------------------------------
hr "1. JOBS AND GPU-HOURS (sacct since $SINCE)"
sacct -u "$USER" -X -P --starttime "$SINCE" \
  -o JobID,JobName,State,Elapsed,ElapsedRaw,AllocTRES,Start,End 2>/dev/null \
  | awk -F'|' 'NR==1 || /mv3_qwen8b|mv3_smoke_docs2|meld_eval|mv3_docstring_eval/' \
  | column -t -s'|' || echo "sacct unavailable"

sub "GPU-hours for those jobs"
sacct -u "$USER" -X -n -P --starttime "$SINCE" -o JobID,JobName,State,ElapsedRaw,AllocTRES 2>/dev/null \
  | awk -F'|' '
      /mv3_qwen8b|mv3_smoke_docs2|meld_eval|mv3_docstring_eval/ {
        g=1; if (match($5, /gres\/gpu=[0-9]+/)) { s=substr($5, RSTART+9, RLENGTH-9); g=s+0 }
        h=$4/3600*g; tot+=h;
        printf "  %-14s %-20s %-10s %6.2f GPU-h\n", $1, $2, $3, h }
      END { printf "\n  TOTAL %.2f GPU-hours  (~$%.2f at $0.90/GPU-h)\n", tot, tot*0.90 }' \
  || echo "  could not total"
echo "  NOTE: the window may include unrelated jobs of yours with these names."

# ---------------------------------------------------------------------------
hr "2. PRE-FLIGHT (checks (a) register, (b) overlap, (c) MIRB guard)"
if have logs/preflight.log; then
  cat logs/preflight.log
else
  echo "MISSING logs/preflight.log -- re-run step 3 of the runbook with | tee logs/preflight.log"
fi

# ---------------------------------------------------------------------------
hr "3. RECORDS THAT ENTERED TRAINING ([extra] lines from the trainer)"
for RUN in "$BASELINE" "$ARM1" "$ARM2"; do
  sub "$RUN"
  LOG=$(grep -l "RUN=$RUN\( \|$\)" logs/*.out 2>/dev/null | xargs -r ls -t 2>/dev/null | head -1)
  if [ -z "${LOG:-}" ]; then
    echo "  no log in logs/ contains 'RUN=$RUN'"
  else
    echo "  log: $LOG"
    grep -m1 '^\[extra\]' "$LOG" | sed 's/^/  /' || echo "  (no [extra] line -- ran without EXTRA)"
    grep -m1 'Fit records' "$LOG" | sed 's/^/  /'
    grep -m1 'Train concepts:' "$LOG" | sed 's/^/  /'
  fi
  if have "checkpoints/$RUN/metrics.json"; then
    python3 -c "
import json,sys
d=json.load(open('checkpoints/$RUN/metrics.json'))
c=d.get('counts',{})
print('  counts.extra_train =', json.dumps(c.get('extra_train',{})))
print('  counts =', json.dumps({k:v for k,v in c.items() if k!='extra_train'}))
" 2>/dev/null || echo "  (could not read metrics.json)"
  else
    echo "  MISSING checkpoints/$RUN/metrics.json"
  fi
done

# ---------------------------------------------------------------------------
hr "4. MAIN BENCHMARK + DEV-SET IDENTITY (report.py)"
RUNDIRS=""
for RUN in "$BASELINE" "$ARM1" "$ARM2"; do
  have "checkpoints/$RUN/metrics.json" && RUNDIRS="$RUNDIRS checkpoints/$RUN"
done
if [ -n "$RUNDIRS" ]; then
  echo "running: python3 $D/report.py$RUNDIRS --markdown"
  # shellcheck disable=SC2086
  python3 "$D/report.py" $RUNDIRS --markdown
else
  echo "MISSING: no metrics.json for any run yet"
fi
echo
echo ">>> READ THE DEV-SET IDENTITY TABLE ABOVE. If concepts_total / train / dev /"
echo ">>> n_dev_used / corpus_size are not identical across all three runs, the"
echo ">>> arms are NOT comparable and the main-benchmark deltas mean nothing."

# ---------------------------------------------------------------------------
hr "5. MELD"
if have results/meld; then
  sub "files"
  ls -la results/meld
  for CFG in "wrap=instruct|corpus=full|direction=fwd" "wrap=plain|corpus=full|direction=fwd"; do
    sub "config $CFG -- full table"
    python3 "$D/meld_compare.py" --results results/meld --config "$CFG" \
      --control stock_qwen8b --original paper --treatment a1 --markdown 2>&1 | sed 's/^/  /'
  done
  sub "paired tests (primary config)"
  for PAIR in "a1:docs2_arm1" "a1:docs2_arm2" "docs2_arm1:docs2_arm2"; do
    BASE=${PAIR%%:*}; TREAT=${PAIR##*:}
    echo
    echo "  ===== $TREAT  vs  $BASE ====="
    python3 "$D/meld_compare.py" --results results/meld \
      --control stock_qwen8b --original "$BASE" --treatment "$TREAT" 2>&1 | sed 's/^/    /'
  done
else
  echo "MISSING results/meld -- the MELD job has not run"
fi

# ---------------------------------------------------------------------------
hr "6. DOCSTRING EVAL"
if have docstring_eval_docs2.json; then
  python3 -c "
import json
d=json.load(open('docstring_eval_docs2.json'))
r=d.get('results',{})
print(f\"{'model':<34}{'style':<12}{'R@1':>9}{'R@5':>9}{'R@10':>9}{'MRR@10':>9}\")
print('-'*82)
for name, blocks in r.items():
    for style,key in (('docstring','docstring_query'),('base-NL','base_nl_query')):
        m=blocks.get(key,{})
        if not m: continue
        print(f\"{name[:33]:<34}{style:<12}{m.get('recall@1',0):>9.4f}{m.get('recall@5',0):>9.4f}\"
              f\"{m.get('recall@10',0):>9.4f}{m.get('mrr@10',0):>9.4f}\")
    print()
print('n_queries:', {k: v.get('docstring_query',{}).get('n_queries') for k,v in r.items()})
" 2>&1 || echo "  could not parse docstring_eval_docs2.json"
  echo
  echo "  NOTE: this eval uses A1's docstrings on dev theorems. Both arms inherit"
  echo "  A1 unchanged, so it does NOT measure the new definitions (they are new"
  echo "  concepts and are not in the dev corpus). MELD carries the verdict."
else
  echo "MISSING docstring_eval_docs2.json -- that eval has not run"
fi

# ---------------------------------------------------------------------------
hr "7. MathlibQR"
echo "No MathlibQR eval script exists on any branch of this repo (checked"
echo "2026-12-03). Nothing to run. The build already EXCLUDED MathlibQR's 200"
echo "targets and the 3,701 blueprint declarations, so if someone writes that"
echo "eval later these arms are clean for it."

# ---------------------------------------------------------------------------
hr "8. ANOMALIES AND WARNINGS"
sub "errors / OOM / cancellations in logs"
grep -iE 'Traceback|CUDA out of memory|CANCELLED|DUE TO (TIME|NODE)|error' logs/*.out 2>/dev/null \
  | grep -viE 'error_|0 errors' | head -25 || echo "  none found"
sub "job states that are not COMPLETED"
sacct -u "$USER" -X -P -n --starttime "$SINCE" -o JobID,JobName,State 2>/dev/null \
  | awk -F'|' '/mv3_qwen8b|mv3_smoke_docs2|meld_eval|mv3_docstring_eval/ && $3!="COMPLETED"' \
  | column -t -s'|' || echo "  all COMPLETED"
sub "disk"
df -h /gpfs/scrubbed 2>/dev/null | tail -1
du -sh checkpoints 2>/dev/null

hr "END -- paste this whole output back to Claude"
