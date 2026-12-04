#!/bin/zsh
# Queue 3: new small open-weight models, one at a time, on the Mac (16 GB, little free disk).
# For each model: pull it (only if it is not installed), ask it whether it thinks by default, run
# PR gap analysis, Mind Map + impact and test-case generation with the same settings as the earlier
# runs (a model that thinks by default is run with --think off, because thinking on was 11-16x
# slower for qwen3:4b), then remove it again, but only if this script pulled it.
# Safe to start again after a crash or power cut: finished result files are skipped.
#   zsh scripts/ecommerce_mac_queue3.sh
export PATH="/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin:$PATH"
cd "$(dirname "$0")/.."
PY="${PY:-python3}"
OUT=docs/eval-results
URL=http://127.0.0.1:11434
MONGO='mongodb://127.0.0.1:27099/?directConnection=true'
NOTE="corpus v2, native Ollama 0.31.1 on Apple M4 (Metal), 16 GB"
HB=$OUT/.ui-heartbeat
LBL=in.adlerqa.wardeniq-bench3
MODELS=(${=QUEUE3_MODELS:-qwen3.5:9b gemma4:e4b ministral-3:8b lfm3:1.7b gemma4:12b})
say() { echo "[$(date +%T)] $*"; }
ui_active() { [ -f "$HB" ] && [ $(( $(date +%s) - $(stat -f %m "$HB") )) -lt 900 ]; }
wait_ui() { while ui_active; do sleep 30; done; }
done_file() { grep -q '"status": "finished"' "$1" 2>/dev/null; }

docker info >/dev/null 2>&1 || { say "starting Docker"; open -a Docker; for i in $(seq 1 60); do docker info >/dev/null 2>&1 && break; sleep 3; done; }
docker ps --format '{{.Names}}' | grep -q '^wardeniq-eval-mongo$' || docker run -d --rm --name wardeniq-eval-mongo -p 127.0.0.1:27099:27017 mongo:7 >/dev/null 2>&1
for i in $(seq 1 120); do
  l=$(sysctl -n vm.loadavg | awk '{print $2}'); [ "$(echo "$l < 3" | bc)" = 1 ] && break; sleep 5
done
say "load=$l; queue3 starting: $MODELS"

# size in GB of a model from the Ollama registry (0 when unknown)
size_gb() { local n=${1%%:*} t=${1#*:}; curl -s -m 20 -H 'Accept: application/vnd.docker.distribution.manifest.v2+json' \
  https://registry.ollama.ai/v2/library/$n/manifests/$t | python3 -c 'import json,sys
try: print(int(sum(l["size"] for l in json.load(sys.stdin)["layers"])/1e9)+1)
except Exception: print(0)'; }

run_model() {
  local M=$1 S=${1//:/-} PULLED=0 THINK SUF="" TH=() F
  if ! ollama list | awk 'NR>1{print $1}' | grep -qx "$M"; then
    local need=$(( $(size_gb $M) + 3 )) free=$(df -g / | awk 'NR==2{print $4}')
    [ "$free" -ge "$need" ] || { say "SKIP $M: needs about ${need} GB free, only ${free} GB"; return; }
    say "pulling $M"; ollama pull $M >/dev/null 2>&1 || { say "SKIP $M: pull failed"; return; }
    PULLED=1
  fi
  THINK=$(zsh scripts/bench/think_probe.sh $M); say "$M thinking probe: $THINK"
  if [ "$THINK" = thinks ]; then SUF="-think-off"; TH=(--think off); fi
  F=$OUT/ecommerce-corpus-v1-pr-coverage-$S-m4$SUF.json
  done_file $F && say "skip PR $M" || { wait_ui; say "$M PR coverage $TH"
    $PY scripts/eval_pr_coverage.py --model $M --ollama-url $URL --repeats 1 --call-timeout 1800 $TH \
      --capture-replies --note "$NOTE$SUF" --out $F 2>&1 | grep -E "^\[pr-eval\]|Traceback|Error" | tail -4; }
  F=$OUT/ecommerce-code-analysis-$S-m4$SUF.json
  done_file $F && say "skip code-analysis $M" || { wait_ui; say "$M code analysis $TH"
    $PY scripts/eval_code_analysis.py --model $M --suite both --ollama-url $URL --repeats 1 --call-timeout 1800 $TH \
      --capture-replies --note "$NOTE$SUF" --out $F 2>&1 | grep -E "^\[code-eval\]|Traceback|Error" | tail -4; }
  F=$OUT/ecommerce-corpus-v2-generation-$S-m4$SUF.json
  done_file $F && say "skip generation $M" || { wait_ui; say "$M generation $TH"
    $PY scripts/eval_generation.py --corpus ecommerce --model $M --ollama-url $URL --repeats 1 --call-timeout 3600 $TH \
      --capture-replies --mongo-uri "$MONGO" --note "$NOTE$SUF" --out $F 2>&1 | grep -E "^\[eval\]|Traceback|Error" | tail -5; }
  [ $PULLED = 1 ] && { ollama rm $M >/dev/null 2>&1; say "removed $M (it was pulled by this queue)"; }
}

for M in $MODELS; do run_model $M; done
say "QUEUE3 DONE"
launchctl bootout "gui/$(id -u)/$LBL" 2>/dev/null
rm -f "$HOME/Library/LaunchAgents/$LBL.plist"
