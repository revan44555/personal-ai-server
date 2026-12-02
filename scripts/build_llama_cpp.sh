#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$ROOT/llama.cpp"
BUILD="$SRC/build"

if ! command -v cmake >/dev/null 2>&1; then
  echo "cmake is required but was not found." >&2
  exit 1
fi
if ! command -v nvcc >/dev/null 2>&1; then
  echo "CUDA compiler (nvcc) is unavailable. Enable a CUDA GPU accelerator in Kaggle." >&2
  exit 1
fi

if [ ! -d "$SRC/.git" ]; then
  git clone --depth 1 https://github.com/ggml-org/llama.cpp.git "$SRC"
else
  git -C "$SRC" pull --ff-only
fi

cmake -S "$SRC" -B "$BUILD" \
  -DGGML_CUDA=ON \
  -DCMAKE_BUILD_TYPE=Release \
  -DLLAMA_BUILD_SERVER=ON

cmake --build "$BUILD" --config Release --target llama-server -j2

test -x "$BUILD/bin/llama-server"
"$BUILD/bin/llama-server" --version
