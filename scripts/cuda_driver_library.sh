#!/usr/bin/env bash
# Resolve CUDA driver link library and real runtime location.
resolve_cuda_driver_library() {
  local cuda_root="${1:?CUDA root is required}"
  local candidate resolved
  local -a candidates=()
  if [[ -n "${CUDA_DRIVER_LIBRARY_PATH:-}" ]]; then candidates+=("$CUDA_DRIVER_LIBRARY_PATH"); fi
  candidates+=("$cuda_root/targets/x86_64-linux/lib/stubs/libcuda.so" "$cuda_root/lib64/stubs/libcuda.so")
  if [[ "${CUDA_DRIVER_SEARCH_SYSTEM:-1}" != "0" ]]; then
    candidates+=("/usr/local/nvidia/lib64/libcuda.so" "/usr/lib/x86_64-linux-gnu/libcuda.so" "/usr/lib64/libcuda.so")
  fi
  candidates+=("$cuda_root/compat/libcuda.so")
  for candidate in "${candidates[@]}"; do
    if [[ -f "$candidate" && -r "$candidate" ]]; then
      resolved="$(readlink -f -- "$candidate" 2>/dev/null || true)"
      [[ -n "$resolved" ]] || resolved="$candidate"
      printf '%s\n' "$resolved"
      return 0
    fi
  done
  echo "CUDA driver link library libcuda.so not found (CUDA root: $cuda_root)." >&2
  return 1
}

resolve_cuda_driver_runtime_dir() {
  local cuda_root="${1:?CUDA root is required}"
  local candidate resolved
  local -a candidates=()
  if [[ -n "${CUDA_DRIVER_RUNTIME_LIBRARY_PATH:-}" ]]; then candidates+=("$CUDA_DRIVER_RUNTIME_LIBRARY_PATH"); fi
  if [[ "${CUDA_DRIVER_SEARCH_SYSTEM:-1}" != "0" ]]; then
    candidates+=("/usr/local/nvidia/lib64/libcuda.so.1" "/usr/lib/x86_64-linux-gnu/libcuda.so.1" "/usr/lib64/libcuda.so.1")
    candidates+=("/usr/local/nvidia/lib64/libcuda.so" "/usr/lib/x86_64-linux-gnu/libcuda.so" "/usr/lib64/libcuda.so")
  fi
  candidates+=("$cuda_root/compat/libcuda.so.1" "$cuda_root/compat/libcuda.so")
  for candidate in "${candidates[@]}"; do
    if [[ -f "$candidate" && -r "$candidate" ]]; then
      resolved="$(readlink -f -- "$candidate" 2>/dev/null || true)"
      [[ -n "$resolved" ]] || resolved="$candidate"
      dirname -- "$resolved"
      return 0
    fi
  done
  echo "CUDA runtime driver library libcuda.so.1 not found (CUDA root: $cuda_root)." >&2
  return 1
}
