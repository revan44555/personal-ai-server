#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MODEL_PATH="${MODEL_PATH:-/kaggle/input/personal-ai-models/gemma-4-E4B-it-Q4_K_M.gguf}"
SERVER="$ROOT/llama.cpp/build/bin/llama-server"
PORT="${PORT:-8000}"
CTX_SIZE="${CTX_SIZE:-8192}"

if [ ! -x "$SERVER" ]; then
  echo "llama-server is missing. Run scripts/build_llama_cpp.sh first." >&2
  exit 1
fi
if [ ! -f "$MODEL_PATH" ]; then
  echo "Model not found: $MODEL_PATH. Attach the Kaggle Dataset and verify MODEL_PATH." >&2
  exit 1
fi

# Gemma 4 needs llama.cpp's Jinja chat-template handling.
# Intentionally bind to loopback only. Do not change to 0.0.0.0 or add a tunnel.
exec "$SERVER" \
  --model "$MODEL_PATH" \
  --host 127.0.0.1 \
  --port "$PORT" \
  --ctx-size "$CTX_SIZE" \
  --n-gpu-layers all \
  --parallel 1 \
  --jinja
