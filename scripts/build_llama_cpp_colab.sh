#!/usr/bin/env bash
set -euo pipefail

# Google Colab / NVIDIA T4 build. T4 compute capability = 7.5.
ROOT="${ROOT:-/content}"
SRC="$ROOT/llama.cpp"
BUILD="$SRC/build"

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
