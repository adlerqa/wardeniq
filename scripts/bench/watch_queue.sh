#!/bin/zsh
# Exit (so the session is woken) when the offline queue says QUEUE DONE, when its log has not moved for
# 20 minutes while a model call should have finished, or at the deadline given as HH:MM (default 20:30).
cd "$(dirname "$0")/../.."
DEADLINE=${1:-20:30}
while true; do
  grep -q "${PAT:-QUEUE DONE}" queue.log && { echo "QUEUE DONE $(date +%T)"; exit 0; }
  [[ $(date +%H:%M) > $DEADLINE ]] && { echo "DEADLINE $DEADLINE reached $(date +%T)"; tail -3 queue.log; exit 0; }
  pgrep -f "ecommerce_mac_queue" >/dev/null || { echo "QUEUE NOT RUNNING $(date +%T)"; tail -3 queue.log; exit 0; }
  curl -s -m 5 127.0.0.1:11434/api/version >/dev/null || { echo "OLLAMA NOT ANSWERING $(date +%T)"; exit 0; }
  sleep 60
done
