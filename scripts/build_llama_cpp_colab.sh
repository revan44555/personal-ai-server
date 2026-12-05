#!/usr/bin/env bash
# Reproducible CUDA build of llama.cpp's llama-server for a Colab GPU.
#
# Environment inputs:
#   LLAMA_CPP_REF   full 40-character commit SHA to build (required)
#   ROOT            working root (default /content)
#   CUDA_ARCH       CUDA architecture without a dot, e.g. 75 (default: detected from nvidia-smi)
#   PERSIST_BIN_DIR if set, the finished bin/ directory is copied there together with build-info.json
set -euo pipefail

ROOT="${ROOT:-/content}"
SRC="$ROOT/llama.cpp"
BUILD="$SRC/build"
PERSIST_BIN_DIR="${PERSIST_BIN_DIR:-}"
LLAMA_CPP_REPO="${LLAMA_CPP_REPO:-https://github.com/ggml-org/llama.cpp.git}"
LLAMA_CPP_REF="${LLAMA_CPP_REF:?LLAMA_CPP_REF must be set to a full llama.cpp commit SHA}"

if [[ ! "$LLAMA_CPP_REF" =~ ^[0-9a-f]{40}$ ]]; then
  echo "LLAMA_CPP_REF must be a full 40-character commit SHA, got: $LLAMA_CPP_REF" >&2
  exit 1
fi

for tool in nvidia-smi nvcc cmake git; do
  command -v "$tool" >/dev/null 2>&1 || { echo "$tool not found." >&2; exit 1; }
done
nvidia-smi
nvcc --version

GPU_CC="$(nvidia-smi --query-gpu=compute_cap --format=csv,noheader | head -n1 | tr -d '. ')"
CUDA_ARCH="${CUDA_ARCH:-$GPU_CC}"
if [ "$CUDA_ARCH" != "$GPU_CC" ]; then
  echo "CUDA_ARCH=$CUDA_ARCH does not match this GPU (compute capability $GPU_CC). Build on the target GPU." >&2
  exit 1
fi
CUDA_VERSION="$(nvcc --version | sed -n 's/.*release \([0-9.]*\).*/\1/p')"

# CMake's FindCUDAToolkit may miss Linux CUDA driver stubs in lib/stubs.
# llama.cpp links CUDA::cuda_driver unless GGML_CUDA_NO_VMM is enabled.
NVCC_PATH="$(readlink -f "$(command -v nvcc)")"
CUDA_ROOT="$(dirname "$(dirname "$NVCC_PATH")")"
CUDA_DRIVER_STUB="$(find "$CUDA_ROOT" -name libcuda.so -path '*/stubs/*' -print -quit 2>/dev/null || true)"
if [ -z "$CUDA_DRIVER_STUB" ] || [ ! -r "$CUDA_DRIVER_STUB" ]; then
  echo "CUDA driver link stub (libcuda.so) was not found under $CUDA_ROOT." >&2
  echo "Expected a Toolkit path such as targets/x86_64-linux/lib/stubs/libcuda.so." >&2
  echo "Refusing to disable CUDA VMM or link against an unverified driver library." >&2
  exit 1
fi
echo "Using CUDA driver link stub: $CUDA_DRIVER_STUB"

if [ ! -d "$SRC/.git" ]; then
  if [ -e "$SRC" ] && [ -n "$(find "$SRC" -mindepth 1 -maxdepth 1 -print -quit)" ]; then
    echo "Source path exists but is not a Git checkout: $SRC" >&2
    echo "Move or remove that directory before running the build." >&2
    exit 1
  fi
  mkdir -p "$SRC"
  git -C "$SRC" init -q
  git -C "$SRC" remote add origin "$LLAMA_CPP_REPO"
fi

git -C "$SRC" fetch --depth 1 origin "$LLAMA_CPP_REF"
git -C "$SRC" checkout --detach FETCH_HEAD
ACTUAL_COMMIT="$(git -C "$SRC" rev-parse HEAD)"
if [ "$ACTUAL_COMMIT" != "$LLAMA_CPP_REF" ]; then
  echo "Checked out $ACTUAL_COMMIT instead of $LLAMA_CPP_REF" >&2
  exit 1
fi
echo "Building llama.cpp $ACTUAL_COMMIT for sm_$CUDA_ARCH (CUDA $CUDA_VERSION)"

cmake -S "$SRC" -B "$BUILD" \
  -DGGML_CUDA=ON \
  -DCMAKE_CUDA_ARCHITECTURES="$CUDA_ARCH" \
  -DCMAKE_BUILD_TYPE=Release \
  -DCUDA_cuda_driver_LIBRARY="$CUDA_DRIVER_STUB" \
  -DLLAMA_BUILD_SERVER=ON

cmake --build "$BUILD" --config Release --target llama-server -j2

test -x "$BUILD/bin/llama-server"
"$BUILD/bin/llama-server" --version

if [ -n "$PERSIST_BIN_DIR" ]; then
  mkdir -p "$PERSIST_BIN_DIR"
  # Remove the marker first so an interrupted copy can never look complete.
  rm -f "$PERSIST_BIN_DIR/build-info.json"
  cp -a "$BUILD/bin/." "$PERSIST_BIN_DIR/"
  test -x "$PERSIST_BIN_DIR/llama-server"
  cat > "$PERSIST_BIN_DIR/build-info.json" << JSON
{
  "llama_cpp_commit": "$ACTUAL_COMMIT",
  "cuda_arch": "$CUDA_ARCH",
  "gpu_compute_cap": "$GPU_CC",
  "cuda_version": "$CUDA_VERSION",
  "built_at_utc": "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
}
JSON
  echo "Persisted runtime to $PERSIST_BIN_DIR"
  du -sh "$PERSIST_BIN_DIR"
fi
