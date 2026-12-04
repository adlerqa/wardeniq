#!/bin/zsh
# Does this model think before it answers when nothing is said about thinking?
# Sends one tiny question to the local Ollama and prints "thinks" or "no-think" (or "unknown").
# Why not /api/show capabilities: qwen3:4b-instruct-2507 lists "thinking" there although it answers directly.
#   zsh scripts/bench/think_probe.sh MODEL
M=$1
curl -s -m 300 http://127.0.0.1:11434/api/chat -d "{\"model\":\"$M\",\"stream\":false,\"messages\":[{\"role\":\"user\",\"content\":\"What is 17 times 23? Answer with the number.\"}],\"options\":{\"num_predict\":400}}" \
 | python3 -c 'import json,sys
try:
    m=json.load(sys.stdin).get("message",{})
except Exception:
    print("unknown"); sys.exit()
print("thinks" if (m.get("thinking") or "").strip() else "no-think")'
