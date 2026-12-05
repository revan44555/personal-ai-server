#!/usr/bin/env bash
# Reproducible CUDA build for Colab/Kaggle. Set LLAMA_CPP_REF to a full commit SHA.
set -euo pipefail
ROOT="${ROOT:-/content}"
SRC="$ROOT/llama.cpp"
BUILD="$SRC/build"
PERSIST_BIN_DIR="${PERSIST_BIN_DIR:-}"
LLAMA_CPP_REPO="${LLAMA_CPP_REPO:-https://github.com/ggml-org/llama.cpp.git}"
LLAMA_CPP_REF="${LLAMA_CPP_REF:?LLAMA_CPP_REF must be a full commit SHA}"
[[ "$LLAMA_CPP_REF" =~ ^[0-9a-f]{40}$ ]] || { echo "Invalid LLAMA_CPP_REF: $LLAMA_CPP_REF" >&2; exit 1; }
for tool in nvidia-smi nvcc cmake git; do command -v "$tool" >/dev/null || { echo "$tool not found" >&2; exit 1; }; done

GPU_ARCHS="$(nvidia-smi --query-gpu=compute_cap --format=csv,noheader | tr -d '. ' | sort -u | paste -sd ';' -)"
[[ -n "$GPU_ARCHS" ]] || { echo "No NVIDIA GPU detected" >&2; exit 1; }
CUDA_ARCHS="${CUDA_ARCHS:-${CUDA_ARCH:-$GPU_ARCHS}}"
IFS=';' read -r -a requested <<< "$CUDA_ARCHS"
for arch in "${requested[@]}"; do
  [[ "$arch" =~ ^[0-9]{2,3}$ ]] || { echo "Invalid CUDA architecture: $arch" >&2; exit 1; }
  case ";$GPU_ARCHS;" in *";$arch;"*) ;; *) echo "Requested sm_$arch is not present; detected: $GPU_ARCHS" >&2; exit 1;; esac
done
CUDA_VERSION="$(nvcc --version | sed -n 's/.*release \([0-9.]*\).*/\1/p')"
NVCC_PATH="$(readlink -f "$(command -v nvcc)")"
CUDA_ROOT="$(dirname "$(dirname "$NVCC_PATH")")"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/cuda_driver_library.sh"
CUDA_DRIVER_LIBRARY="$(resolve_cuda_driver_library "$CUDA_ROOT")"
CUDA_DRIVER_RUNTIME_DIR="$(resolve_cuda_driver_runtime_dir "$CUDA_ROOT")"
export LD_LIBRARY_PATH="$CUDA_DRIVER_RUNTIME_DIR${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
echo "CUDA link library: $CUDA_DRIVER_LIBRARY"
echo "CUDA runtime library directory: $CUDA_DRIVER_RUNTIME_DIR"
if [[ ! -d "$SRC/.git" ]]; then
  [[ ! -e "$SRC" || -z "$(find "$SRC" -mindepth 1 -maxdepth 1 -print -quit)" ]] || {
    echo "Source path exists but is not a Git checkout: $SRC" >&2; exit 1;
  }
  mkdir -p "$SRC"; git -C "$SRC" init -q; git -C "$SRC" remote add origin "$LLAMA_CPP_REPO"
fi
git -C "$SRC" fetch --depth 1 origin "$LLAMA_CPP_REF"
git -C "$SRC" checkout --detach FETCH_HEAD
ACTUAL_COMMIT="$(git -C "$SRC" rev-parse HEAD)"
[[ "$ACTUAL_COMMIT" == "$LLAMA_CPP_REF" ]] || { echo "Commit mismatch" >&2; exit 1; }
# Never reuse a CMake cache built for another toolkit, GPU architecture or source revision.
rm -rf "$BUILD"
cmake -S "$SRC" -B "$BUILD" \
  -DGGML_CUDA=ON -DGGML_NATIVE=OFF \
  -DCMAKE_CUDA_ARCHITECTURES="$CUDA_ARCHS" \
  -DCMAKE_BUILD_TYPE=Release \
  -DCUDA_cuda_driver_LIBRARY="$CUDA_DRIVER_LIBRARY" \
  -DLLAMA_BUILD_SERVER=ON
JOBS="${BUILD_JOBS:-2}"
cmake --build "$BUILD" --config Release --target llama-server -j"$JOBS"
SERVER="$BUILD/bin/llama-server"
test -x "$SERVER"
"$SERVER" --version
if command -v ldd >/dev/null; then
  LDD_OUT="$(LD_LIBRARY_PATH="$CUDA_DRIVER_RUNTIME_DIR${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" ldd "$SERVER" 2>&1 || true)"
  if grep -q "not found" <<< "$LDD_OUT"; then echo "$LDD_OUT" >&2; exit 1; fi
fi
if [[ -n "$PERSIST_BIN_DIR" ]]; then
  mkdir -p "$(dirname "$PERSIST_BIN_DIR")"
  rm -rf "$PERSIST_BIN_DIR"
  mkdir -p "$PERSIST_BIN_DIR"
  cp -a "$BUILD/bin/." "$PERSIST_BIN_DIR/"
  test -x "$PERSIST_BIN_DIR/llama-server"
  python - "$PERSIST_BIN_DIR" "$ACTUAL_COMMIT" "$CUDA_ARCHS" "$CUDA_VERSION" <<'PY'
import hashlib, json, pathlib, sys, datetime
root=pathlib.Path(sys.argv[1]); commit=sys.argv[2]; archs=sys.argv[3].split(";"); cuda=sys.argv[4]
required=["llama-server","libllama-server-impl.so","libllama-common.so.1","libmtmd.so.1","libllama.so.1","libggml.so.1","libggml-base.so.1","libggml-cpu.so.1","libggml-cuda.so.1"]
hashes={n:hashlib.sha256((root/n).read_bytes()).hexdigest() for n in required}
info={"llama_cpp_commit":commit,"cuda_arch":archs[0],"cuda_architectures":archs,"cuda_version":cuda,
      "built_at_utc":datetime.datetime.now(datetime.timezone.utc).isoformat(),"sha256":hashes}
tmp=root/"build-info.json.tmp"; tmp.write_text(json.dumps(info,indent=2)+"\n"); tmp.replace(root/"build-info.json")
PY
  echo "Persisted validated runtime to $PERSIST_BIN_DIR"
fi
