#!/usr/bin/env bash
# Run ON THE MAC against a pod's Ollama (through tunnel.sh): the two extra repeats (seeds 43 and 44)
# of PR gap analysis and Mind Map + change impact for the models that also ran on the Mac.
# Quality numbers (hallucination, precision, recall) do not depend on the hardware, so these repeats
# give the spread without 3 hours of Mac time. Speeds from this file are GPU speeds, not laptop speeds.
# Usage: bash run_repeats.sh MODEL [MODEL ...]      Env: OLLAMA_URL (default http://127.0.0.1:21434)
set -u -o pipefail
cd "$(dirname "$0")/../.."
PY="${PY:-python3}"
URL="${OLLAMA_URL:-http://127.0.0.1:21434}"
OUT=docs/eval-results
[ $# -gt 0 ] || { echo "give at least one model"; exit 2; }
ver=$(curl -fsS "$URL/api/version" | sed -E 's/.*"version":"([^"]*)".*/\1/') || { echo "[pod] cannot reach $URL - is the tunnel up?"; exit 1; }
NOTE="corpus v2, Ollama $ver on RunPod L40S (48 GB) over an SSH tunnel; extra repeats, seeds 43 and 44"
for M in "$@"; do
  S=${M//:/-}
  echo "[$(date +%T)] $M pr-coverage repeats"
  $PY scripts/eval_pr_coverage.py --model "$M" --ollama-url "$URL" --repeats 2 --seed 43 --call-timeout 1800 --capture-replies \
    --note "$NOTE" --out "$OUT/ecommerce-corpus-v1-pr-coverage-$S-l40s-repeats.json" 2>&1 | grep -v -E "RuntimeWarning|scores = " | tail -4
  echo "[$(date +%T)] $M code-analysis repeats"
  $PY scripts/eval_code_analysis.py --model "$M" --suite both --ollama-url "$URL" --repeats 2 --seed 43 --call-timeout 1800 --capture-replies \
    --note "$NOTE" --out "$OUT/ecommerce-code-analysis-$S-l40s-repeats.json" 2>&1 | grep -v -E "RuntimeWarning|scores = " | tail -4
done
echo "[$(date +%T)] REPEATS DONE"
