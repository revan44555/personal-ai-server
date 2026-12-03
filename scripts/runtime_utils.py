"""Helpers for the Colab Gemma runtime: GPU detection, backup validation and model verification.

Standard library only, so the functions can be unit-tested outside Colab.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

REQUIRED_BIN_FILES = [
    "llama-server",
    "libllama-server-impl.so",
    "libllama-common.so.1",
    "libmtmd.so.1",
    "libllama.so.1",
    "libggml.so.1",
    "libggml-base.so.1",
    "libggml-cpu.so.1",
    "libggml-cuda.so.1",
]

BUILD_INFO_NAME = "build-info.json"

# The original flat bin/ backup was built only for T4 (sm_75), so it is accepted for that GPU
# even though it has no build-info.json.
LEGACY_ARCH = "75"


def query_gpu() -> tuple[str, str]:
    """Return (gpu_name, compute_capability such as '7.5') from nvidia-smi."""
    out = subprocess.run(
        ["nvidia-smi", "--query-gpu=name,compute_cap", "--format=csv,noheader"],
        text=True,
        capture_output=True,
    )
    lines = out.stdout.strip().splitlines()
    if out.returncode != 0 or not lines:
        raise RuntimeError("nvidia-smi did not report a GPU: " + (out.stderr or out.stdout).strip())
    name, cc = (part.strip() for part in lines[0].split(",", 1))
    return name, cc


def arch_from_compute_cap(compute_cap: str) -> str:
    """Convert '7.5' to '75' (the CUDA architecture number used by CMake)."""
    major, minor = compute_cap.split(".", 1)
    return f"{int(major)}{int(minor)}"


def load_config(path: str | Path) -> dict:
    cfg = json.loads(Path(path).read_text(encoding="utf-8"))
    required = [
        "model_name", "hf_repo_id", "hf_revision", "model_file", "min_model_bytes",
        "context_length", "port", "llama_cpp_commit", "repo_ref", "drive_root",
    ]
    missing = [key for key in required if key not in cfg]
    if missing:
        raise KeyError(f"model-config.json is missing: {missing}")
    return cfg


def bin_backup_status(bin_dir: str | Path, expected_arch: str, expected_commit: str) -> tuple[bool, str]:
    """Check that a Drive runtime backup is complete and was built for this GPU and commit.

    build-info.json is written last by the build script, so its presence also marks a finished copy.
    """
    directory = Path(bin_dir)
    if not directory.is_dir():
        return False, "backup directory does not exist"
    missing = [name for name in REQUIRED_BIN_FILES if not (directory / name).is_file()]
    if missing:
        return False, f"missing files: {missing}"
    info_path = directory / BUILD_INFO_NAME
    if not info_path.is_file():
        return False, f"{BUILD_INFO_NAME} missing (backup incomplete or from an older layout)"
    try:
        info = json.loads(info_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return False, f"{BUILD_INFO_NAME} is not valid JSON: {exc}"
    if str(info.get("cuda_arch")) != str(expected_arch):
        return False, f"built for sm_{info.get('cuda_arch')}, current GPU is sm_{expected_arch}"
    if info.get("llama_cpp_commit") != expected_commit:
        return False, f"built from llama.cpp {info.get('llama_cpp_commit')}, expected {expected_commit}"
    return True, f"valid backup (sm_{expected_arch}, commit {expected_commit[:7]})"


def find_runtime_backup(drive_root: str | Path, arch: str, expected_commit: str) -> tuple[Path | None, str]:
    """Return (directory, reason) for the first usable runtime backup, or (None, reason).

    Order: bin/sm<arch>/ with a valid build-info.json, then the legacy flat bin/ directory
    when the GPU is sm_75 and every required file is present.
    """
    root = Path(drive_root)
    current = root / "bin" / f"sm{arch}"
    ok, current_reason = bin_backup_status(current, arch, expected_commit)
    if ok:
        return current, current_reason
    legacy = root / "bin"
    if arch == LEGACY_ARCH and all((legacy / name).is_file() for name in REQUIRED_BIN_FILES):
        return legacy, "using existing bin/ backup (built for sm_75; commit not recorded, so not verified)"
    return None, f"no usable backup: sm{arch} -> {current_reason}; legacy bin/ -> not usable for sm_{arch}"


def ensure_executables(directory: str | Path) -> list[str]:
    """Give execute permission to every runtime file that is not a shared library.

    Google Drive does not keep Unix execute bits, so copies from Drive need this.
    Returns the names that were changed.
    """
    changed = []
    for entry in Path(directory).iterdir():
        if entry.is_file() and ".so" not in entry.name:
            mode = entry.stat().st_mode
            if not mode & 0o111:
                entry.chmod(mode | 0o755)
                changed.append(entry.name)
    return changed


def sha256_file(path: str | Path, chunk_size: int = 16 * 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(chunk_size), b""):
            digest.update(block)
    return digest.hexdigest()


def verify_model(path: str | Path, min_bytes: int, expected_sha256: str | None = None) -> tuple[str, str]:
    """Verify a GGUF file and return (sha256, note).

    With expected_sha256 set, the file must match it exactly.
    Without it, the first hash is recorded in a '.sha256' sidecar next to the model
    and later runs must match that record (trust on first use).
    """
    model = Path(path)
    if not model.is_file():
        raise FileNotFoundError(f"model not found: {model}")
    size = model.stat().st_size
    if size < min_bytes:
        raise ValueError(f"model is too small ({size} bytes, expected at least {min_bytes}); delete it and rerun")
    digest = sha256_file(model)
    if expected_sha256:
        if digest != expected_sha256.lower():
            raise ValueError(f"sha256 mismatch: got {digest}, config expects {expected_sha256}")
        return digest, "matches expected_sha256 in config"
    sidecar = model.with_name(model.name + ".sha256")
    if sidecar.is_file():
        recorded = sidecar.read_text(encoding="utf-8").split()[0]
        if recorded != digest:
            raise ValueError(
                "model differs from the sha256 recorded on first use. "
                "If you intentionally changed the model, delete the .sha256 sidecar and rerun."
            )
        return digest, "matches sha256 recorded on first use (set expected_sha256 to pin it)"
    sidecar.write_text(f"{digest}  {model.name}\n", encoding="utf-8")
    return digest, "sha256 recorded on first use (set expected_sha256 in config to pin it)"
