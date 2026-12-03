#!/usr/bin/env bash
set -euo pipefail

# Google Colab / NVIDIA T4 build. T4 compute capability = 7.5.
# If PERSIST_BIN_DIR is set, copy the completed executable and shared libraries
# there so a later Colab session can restore them without recompiling.
ROOT="${ROOT:-/content}"
SRC="$ROOT/llama.cpp"
BUILD="$SRC/build"
PERSIST_BIN_DIR="${PERSIST_BIN_DIR:-}"

command -v nvidia-smi >/dev/null 2>&1 || { echo "nvidia-smi not found; no NVIDIA runtime visible." >&2; exit 1; }
nvidia-smi
command -v nvcc >/dev/null 2>&1 || { echo "nvcc not found; CUDA toolkit/compiler unavailable." >&2; exit 1; }
nvcc --version
command -v cmake >/dev/null 2>&1 || { echo "cmake not found." >&2; exit 1; }

if [ ! -d "$SRC/.git" ]; then
  git clone --depth 1 https://github.com/ggml-org/llama.cpp.git "$SRC"
fi

cmake -S "$SRC" -B "$BUILD" \
  -DGGML_CUDA=ON \
  -DCMAKE_CUDA_ARCHITECTURES=75 \
  -DCMAKE_BUILD_TYPE=Release \
  -DLLAMA_BUILD_SERVER=ON

cmake --build "$BUILD" --config Release --target llama-server -j2

test -x "$BUILD/bin/llama-server"
"$BUILD/bin/llama-server" --version

if [ -n "$PERSIST_BIN_DIR" ]; then
  mkdir -p "$PERSIST_BIN_DIR"
  cp -a "$BUILD/bin/." "$PERSIST_BIN_DIR/"
  test -x "$PERSIST_BIN_DIR/llama-server"
  echo "Persisted llama.cpp runtime files to: $PERSIST_BIN_DIR"
  du -sh "$PERSIST_BIN_DIR"
fi
