#!/bin/zsh
# Resumable queue for the Mac benchmark runs. Safe to start again after a crash or power cut:
# a step whose result file is already finished is skipped, and an unfinished one is re-run.
# It also starts Docker and the throwaway eval MongoDB if they are not up.
#   zsh scripts/ecommerce_mac_queue.sh [logfile]
export PATH="/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin:$PATH"
cd "$(dirname "$0")/.."
PY="${PY:-python3}"
OUT=docs/eval-results
URL=http://127.0.0.1:11434
MONGO='mongodb://127.0.0.1:27099/?directConnection=true'
NOTE="corpus v2, native Ollama 0.31.1 on Apple M4 (Metal), 16 GB"
HB=docs/eval-results/.ui-heartbeat   # touched every minute while a live session drives the app in the browser
ui_active() { [ -f "$HB" ] && [ $(( $(date +%s) - $(stat -f %m "$HB") )) -lt 900 ]; }
wait_ui() { while ui_active; do sleep 30; done; }
done_file() { grep -q '"status": "finished"' "$1" 2>/dev/null; }
LBL=in.adlerqa.wardeniq-bench2
say() { echo "[$(date +%T)] $*"; }

docker info >/dev/null 2>&1 || { say "starting Docker"; open -a Docker; for i in $(seq 1 60); do docker info >/dev/null 2>&1 && break; sleep 3; done; }
docker ps --format '{{.Names}}' | grep -q '^wardeniq-eval-mongo$' || docker run -d --rm --name wardeniq-eval-mongo -p 127.0.0.1:27099:27017 mongo:7 >/dev/null 2>&1
for i in $(seq 1 120); do                       # let the Mac settle after a boot (Spotlight, Docker)
  l=$(sysctl -n vm.loadavg | awk '{print $2}')
  [ "$(echo "$l < 3" | bc)" = 1 ] && break
  sleep 5
done
say "load=$l; queue starting"

gen() {  # model
  local M=$1 S=${1//:/-} F
  F=$OUT/ecommerce-corpus-v2-generation-$S-m4.json
  done_file $F && { say "skip generation $M (done)"; return; }
  wait_ui; say "$M generation"
  $PY scripts/eval_generation.py --corpus ecommerce --model $M --ollama-url $URL --repeats 1 --call-timeout 3600 \
    --capture-replies --mongo-uri "$MONGO" --note "$NOTE" --out $F 2>&1 | grep -E "^\[eval\]|Traceback|Error" | tail -5
}
think() {  # mode
  local F=$OUT/ecommerce-corpus-v1-pr-coverage-qwen3-4b-m4-think-$1.json
  done_file $F && { say "skip qwen3:4b think=$1 (done)"; return; }
  wait_ui; say "qwen3:4b pr-coverage think=$1"
  $PY scripts/eval_pr_coverage.py --model qwen3:4b --ollama-url $URL --repeats 1 --call-timeout 1800 --think $1 \
    --capture-replies --note "$NOTE; thinking test" --out $F 2>&1 | grep -E "^\[pr-eval\]|Traceback|Error" | tail -4
}
first() {  # model: PR coverage and Mind Map + impact, seed 42, when not yet done
  local M=$1 S=${1//:/-} F
  F=$OUT/ecommerce-corpus-v1-pr-coverage-$S-m4.json
  done_file $F && say "skip PR $M (done)" || { wait_ui; say "$M PR coverage"
    $PY scripts/eval_pr_coverage.py --model $M --ollama-url $URL --repeats 1 --call-timeout 1800 --capture-replies \
      --note "$NOTE" --out $F 2>&1 | grep -E "^\[pr-eval\]|Traceback|Error" | tail -4; }
  F=$OUT/ecommerce-code-analysis-$S-m4.json
  done_file $F && say "skip code-analysis $M (done)" || { wait_ui; say "$M code analysis"
    $PY scripts/eval_code_analysis.py --model $M --suite both --ollama-url $URL --repeats 1 --call-timeout 1800 \
      --capture-replies --note "$NOTE" --out $F 2>&1 | grep -E "^\[code-eval\]|Traceback|Error" | tail -4; }
}
repeats() {  # model
  local M=$1 S=${1//:/-} F
  F=$OUT/ecommerce-corpus-v1-pr-coverage-$S-m4-repeats.json
  done_file $F && say "skip PR repeats $M (done)" || { wait_ui; say "$M PR coverage repeats (seeds 43,44)"
    $PY scripts/eval_pr_coverage.py --model $M --ollama-url $URL --repeats 2 --seed 43 --call-timeout 1800 --capture-replies \
      --note "$NOTE; extra repeats, seeds 43 and 44" --out $F 2>&1 | grep -E "^\[pr-eval\]|Traceback|Error" | tail -6; }
  F=$OUT/ecommerce-code-analysis-$S-m4-repeats.json
  done_file $F && say "skip code-analysis repeats $M (done)" || { wait_ui; say "$M code-analysis repeats (seeds 43,44)"
    $PY scripts/eval_code_analysis.py --model $M --suite both --ollama-url $URL --repeats 2 --seed 43 --call-timeout 1800 \
      --capture-replies --note "$NOTE; extra repeats, seeds 43 and 44" --out $F 2>&1 | grep -E "^\[code-eval\]|Traceback|Error" | tail -6; }
}


code_think() {  # model mode: Mind Map + impact with a --think setting
  local M=$1 S=${1//:/-} F
  F=$OUT/ecommerce-code-analysis-$S-m4-think-$2.json
  done_file $F && { say "skip code-analysis $M think=$2 (done)"; return; }
  wait_ui; say "$M code analysis think=$2"
  $PY scripts/eval_code_analysis.py --model $M --suite both --ollama-url $URL --repeats 1 --call-timeout 1800 --think $2 \
    --capture-replies --note "$NOTE; think=$2" --out $F 2>&1 | grep -E "^\[code-eval\]|Traceback|Error" | tail -4
}
gen_think() {  # model mode
  local M=$1 S=${1//:/-} F
  F=$OUT/ecommerce-corpus-v2-generation-$S-m4-think-$2.json
  done_file $F && { say "skip generation $M think=$2 (done)"; return; }
  wait_ui; say "$M generation think=$2"
  $PY scripts/eval_generation.py --corpus ecommerce --model $M --ollama-url $URL --repeats 1 --call-timeout 3600 --think $2 \
    --capture-replies --mongo-uri "$MONGO" --note "$NOTE; think=$2" --out $F 2>&1 | grep -E "^\[eval\]|Traceback|Error" | tail -5
}
code_think qwen3:4b off
gen qwen3:4b-instruct-2507-q4_K_M
gen_think qwen3:4b off
say "QUEUE2 DONE"
launchctl bootout "gui/$(id -u)/$LBL" 2>/dev/null
rm -f "$HOME/Library/LaunchAgents/$LBL.plist"
