#!/usr/bin/env bash
set -euo pipefail

# Reproducible Google Colab / NVIDIA T4 build.
# T4 compute capability = 7.5. The verified runtime was llama.cpp commit 45b8962.
ROOT="${ROOT:-/content}"
SRC="$ROOT/llama.cpp"
BUILD="$SRC/build"
PERSIST_BIN_DIR="${PERSIST_BIN_DIR:-}"
LLAMA_CPP_REF="${LLAMA_CPP_REF:-45b8962622cd60fd84454822e4ceb8744eb6a875}"

command -v nvidia-smi >/dev/null 2>&1 || { echo "nvidia-smi not found; no NVIDIA runtime visible." >&2; exit 1; }
nvidia-smi
command -v nvcc >/dev/null 2>&1 || { echo "nvcc not found; CUDA toolkit/compiler unavailable." >&2; exit 1; }
nvcc --version
command -v cmake >/dev/null 2>&1 || { echo "cmake not found." >&2; exit 1; }
command -v git >/dev/null 2>&1 || { echo "git not found." >&2; exit 1; }

if [ ! -d "$SRC/.git" ]; then
  if [ -e "$SRC" ] && [ -n "$(find "$SRC" -mindepth 1 -maxdepth 1 -print -quit)" ]; then
    echo "Source path exists but is not a Git checkout: $SRC" >&2
    echo "Move or remove that directory before running the fallback build." >&2
    exit 1
  fi
  mkdir -p "$SRC"
  git -C "$SRC" init
  git -C "$SRC" remote add origin https://github.com/ggml-org/llama.cpp.git
fi

git -C "$SRC" fetch --depth 1 origin "$LLAMA_CPP_REF"
git -C "$SRC" checkout --detach FETCH_HEAD
echo "Building llama.cpp ref: $(git -C "$SRC" rev-parse --short HEAD)"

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
