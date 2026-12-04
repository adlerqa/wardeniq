#!/usr/bin/env bash
# Run ON THE MAC against a pod's Ollama (through tunnel.sh). Same four steps and the same
# settings as the Mac runs, one model at a time so the timings stay clean.
# Usage: bash run_models.sh [--check] MODEL[@THINK] [MODEL[@THINK] ...]
#   THINK is off, low, medium or high (see --think in the runners), for example
#   qwen3.8:27b@off gpt-oss:20b@low. Without @THINK nothing is sent (the model's own behaviour).
#   --check   only verify the tunnel, the models and the embedder; run nothing
# Env: OLLAMA_URL (default http://127.0.0.1:21434)  TAG (default l40s)  NOTE
set -u -o pipefail
cd "$(dirname "$0")/../.."
PY="${PY:-python3}"
URL="${OLLAMA_URL:-http://127.0.0.1:21434}"
TAG="${TAG:-l40s}"
OUT=docs/eval-results
MONGO='mongodb://127.0.0.1:27099/?directConnection=true'
CHECK=0; [ "${1:-}" = "--check" ] && { CHECK=1; shift; }
[ $# -gt 0 ] || { echo "give at least one model"; exit 2; }

ver=$(curl -fsS "$URL/api/version" | sed -E 's/.*"version":"([^"]*)".*/\1/') || { echo "[pod] cannot reach $URL - is the tunnel up?"; exit 1; }
echo "[pod] ollama $ver at $URL"
tags=$(curl -fsS "$URL/api/tags") || exit 1
ok=1
for spec in "$@" nomic-embed-text; do
  m=${spec%@*}
  case "$tags" in *"\"$m"*|*"\"$m:latest"*) echo "[pod] have $m";; *) echo "[pod] MISSING $m"; ok=0;; esac
done
[ $ok -eq 1 ] || { echo "[pod] pull the missing models on the pod first"; exit 1; }
[ $CHECK -eq 1 ] && { echo "[pod] check passed"; exit 0; }
docker ps --format '{{.Names}}' | grep -q wardeniq-eval-mongo \
  || { echo "[pod] the eval MongoDB (wardeniq-eval-mongo on 27099) is not running"; exit 1; }
NOTE="${NOTE:-corpus v2, Ollama $ver on RunPod L40S (48 GB), driven from the Mac over an SSH tunnel}"

for SPEC in "$@"; do
  M=${SPEC%@*}; THINK=default; [[ "$SPEC" == *@* ]] && THINK=${SPEC#*@}
  S=${M//:/-}; [ "$THINK" = default ] || S="$S-think-$THINK"
  echo "[$(date +%T)] $M (think=$THINK) pr-coverage"
  $PY scripts/eval_pr_coverage.py --model "$M" --ollama-url "$URL" --repeats 1 --call-timeout 1800 --think "$THINK" \
    --capture-replies --note "$NOTE" --out "$OUT/ecommerce-corpus-v1-pr-coverage-$S-$TAG.json" 2>&1 | grep -v -E "RuntimeWarning|scores = " | tail -6
  echo "[$(date +%T)] $M code-analysis"
  $PY scripts/eval_code_analysis.py --model "$M" --suite both --ollama-url "$URL" --repeats 1 --call-timeout 1800 --think "$THINK" \
    --capture-replies --note "$NOTE" --out "$OUT/ecommerce-code-analysis-$S-$TAG.json" 2>&1 | grep -v -E "RuntimeWarning|scores = " | tail -6
  echo "[$(date +%T)] $M generation"
  $PY scripts/eval_generation.py --corpus ecommerce --model "$M" --ollama-url "$URL" --repeats 1 --call-timeout 3600 --think "$THINK" \
    --capture-replies --mongo-uri "$MONGO" --note "$NOTE" --out "$OUT/ecommerce-corpus-v2-generation-$S-$TAG.json" 2>&1 | grep -E "^\[eval\]" | tail -6
  echo "[$(date +%T)] $M done"
done
echo "[$(date +%T)] ALL DONE - terminate the pod now"
