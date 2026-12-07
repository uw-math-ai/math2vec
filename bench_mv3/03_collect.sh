#!/bin/bash
# Step 3 -- run on a login node after every job has finished.
#   bash bench_mv3/03_collect.sh
# Writes bench_mv3/results_all.json (small) -- that one file is all I need back.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$HERE/config.sh"
"$ENV_FT/bin/python" "$HERE/lib/collect.py" --bench "$HERE" --out "$OUT" --proj "$PROJ" \
  --models "$HERE/models.tsv" --mirb_tasks "$MIRB_TASKS" --dest "$HERE/results_all.json"
ls -la "$HERE/results_all.json"
