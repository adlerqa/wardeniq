#!/usr/bin/env bash
# Run ON THE POD (over SSH). Installs Ollama if missing, starts it, pulls the benchmark
# models in parallel, and prints what the result files will record about the runtime.
# Usage: bash pod_setup.sh [model ...]     (default: the five pod models + the embedder)
set -u
MODELS=("$@")
if [ ${#MODELS[@]} -eq 0 ]; then
  MODELS=(gemma4:12b qwen3:30b-a3b-instruct-2507-q4_K_M gemma4:26b gpt-oss:20b qwen3.8:27b)
fi
EMBED=nomic-embed-text

if ! command -v ollama >/dev/null 2>&1; then
  echo "[setup] installing Ollama"
  curl -fsSL https://ollama.com/install.sh | sh || { echo "[setup] install failed"; exit 1; }
fi
if ! curl -fsS http://127.0.0.1:11434/api/version >/dev/null 2>&1; then
  echo "[setup] starting ollama serve"
  OLLAMA_HOST=127.0.0.1:11434 nohup ollama serve >/workspace/ollama.log 2>&1 &
  for _ in $(seq 1 30); do curl -fsS http://127.0.0.1:11434/api/version >/dev/null 2>&1 && break; sleep 1; done
fi
curl -fsS http://127.0.0.1:11434/api/version || { echo "[setup] ollama not answering"; exit 1; }
echo
for m in "${MODELS[@]}" "$EMBED"; do
  ( ollama pull "$m" >"/tmp/pull-${m//[:\/]/_}.log" 2>&1 && echo "[setup] pulled $m" || echo "[setup] FAILED $m" ) &
done
wait
ollama list
nvidia-smi --query-gpu=name,memory.total --format=csv,noheader 2>/dev/null
echo "[setup] done"
