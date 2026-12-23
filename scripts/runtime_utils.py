"""Portable validation helpers shared by the Colab and Kaggle launchers."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REQUIRED_BIN_FILES = [
    "llama-server", "libllama-server-impl.so", "libllama-common.so.1",
    "libmtmd.so.1", "libllama.so.1", "libggml.so.1", "libggml-base.so.1",
    "libggml-cpu.so.1", "libggml-cuda.so.1",
]
BUILD_INFO_NAME = "build-info.json"


def query_gpus() -> list[dict[str, str]]:
    """Return every visible NVIDIA GPU; never silently discard devices after index 0."""
    out = subprocess.run(
        ["nvidia-smi", "--query-gpu=name,compute_cap,memory.total,memory.free",
         "--format=csv,noheader,nounits"],
        text=True, capture_output=True, check=False,
    )
    if out.returncode:
        raise RuntimeError("nvidia-smi failed: " + (out.stderr or out.stdout).strip())
    devices = []
    for line in out.stdout.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 4:
            raise RuntimeError(f"Unexpected nvidia-smi row: {line!r}")
        devices.append({"name": parts[0], "compute_cap": parts[1],
                        "memory_total_mib": parts[2], "memory_free_mib": parts[3]})
    if not devices:
        raise RuntimeError("No NVIDIA GPU is visible to this runtime.")
    return devices


def query_gpu() -> tuple[str, str]:
    """Backward-compatible first-GPU helper used by the Colab notebook."""
    first = query_gpus()[0]
    return first["name"], first["compute_cap"]


def arch_from_compute_cap(compute_cap: str) -> str:
    """Convert a validated compute capability such as 7.5 to 75."""
    match = re.fullmatch(r"(\d+)\.(\d+)", str(compute_cap).strip())
    if not match or len(match.group(2)) != 1:
        raise ValueError(f"Invalid CUDA compute capability: {compute_cap!r}")
    return f"{int(match.group(1))}{int(match.group(2))}"


def load_config(path: str | Path) -> dict:
    cfg = json.loads(Path(path).read_text(encoding="utf-8"))
    required = ["model_name", "hf_repo_id", "hf_revision", "model_file",
                "min_model_bytes", "context_length", "port", "llama_cpp_commit",
                "repo_ref", "drive_root"]
    missing = [key for key in required if key not in cfg]
    if missing:
        raise KeyError(f"model-config.json is missing: {missing}")
    for key in ("model_name", "hf_repo_id", "hf_revision", "model_file",
                "llama_cpp_commit", "repo_ref", "drive_root"):
        if not isinstance(cfg[key], str) or not cfg[key].strip():
            raise ValueError(f"{key} must be a non-empty string")
    if Path(cfg["model_file"]).name != cfg["model_file"] or cfg["model_file"] in {".", ".."}:
        raise ValueError("model_file must be a filename, not a path")
    if not re.fullmatch(r"[0-9a-fA-F]{40}", cfg["llama_cpp_commit"]):
        raise ValueError("llama_cpp_commit must be a full 40-character commit SHA")
    for key, low, high in (("min_model_bytes", 1, 1_000_000_000_000),
                           ("context_length", 256, 131072), ("port", 1, 65535),
                           ("service_ttl_minutes", 1, 1440)):
        if key not in cfg and key == "service_ttl_minutes":
            continue
        value = cfg[key]
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise ValueError(f"{key} must be an integer in [{low}, {high}]")
    fallback = cfg.get("context_fallback")
    if fallback is not None:
        if (isinstance(fallback, bool) or not isinstance(fallback, int)
                or not 256 <= fallback < cfg["context_length"]):
            raise ValueError("context_fallback must be an integer >= 256 and smaller than context_length")
    expected = cfg.get("expected_sha256", "")
    if not isinstance(expected, str) or (expected and not re.fullmatch(r"[0-9a-fA-F]{64}", expected)):
        raise ValueError("expected_sha256 must be empty or a 64-character hex digest")
    return cfg


def _is_elf(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            return handle.read(4) == b"\x7fELF"
    except OSError:
        return False


def bin_backup_status(bin_dir: str | Path, expected_arch: str,
                      expected_commit: str, require_hashes: bool = False,
                      require_signature: bool = False,
                      manifest_key: str | None = None) -> tuple[bool, str]:
    """Validate signed runtime metadata, required files and ELF headers before accepting a cache."""
    directory = Path(bin_dir)
    if not directory.is_dir():
        return False, "runtime directory does not exist"
    if require_signature:
        from runtime_manifest import verify_runtime_manifest
        ok, reason = verify_runtime_manifest(directory, manifest_key)
        if not ok:
            return False, reason
    missing = [name for name in REQUIRED_BIN_FILES if not (directory / name).is_file()]
    if missing:
        return False, f"missing files: {missing}"
    invalid = [name for name in REQUIRED_BIN_FILES if not _is_elf(directory / name)]
    if invalid:
        return False, f"not valid ELF binaries/libraries: {invalid}"
    info_path = directory / BUILD_INFO_NAME
    if not info_path.is_file():
        return False, f"{BUILD_INFO_NAME} missing"
    try:
        info = json.loads(info_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        return False, f"{BUILD_INFO_NAME} cannot be read: {exc}"
    architectures = info.get("cuda_architectures")
    if not architectures:
        architectures = [str(info.get("cuda_arch", ""))]
    if isinstance(architectures, str):
        architectures = [x for x in architectures.replace(",", ";").split(";") if x]
    if str(expected_arch) not in {str(x) for x in architectures}:
        return False, f"runtime architectures {architectures} do not include sm_{expected_arch}"
    if info.get("llama_cpp_commit") != expected_commit:
        return False, f"runtime commit {info.get('llama_cpp_commit')} != expected {expected_commit}"
    hashes = info.get("sha256", {})
    if require_hashes and not hashes:
        return False, "runtime SHA-256 manifest is required but missing"
    if hashes:
        for name in REQUIRED_BIN_FILES:
            expected = hashes.get(name)
            if not expected or sha256_file(directory / name) != expected:
                return False, f"runtime hash mismatch or missing hash: {name}"
    return True, f"valid runtime (sm_{expected_arch}, commit {expected_commit[:7]})"


def find_runtime_backup(drive_root: str | Path, arch: str,
                        expected_commit: str,
                        manifest_key: str | None = None) -> tuple[Path | None, str]:
    """Only a runtime with a valid out-of-band manifest signature may be executed."""
    current = Path(drive_root) / "bin" / f"sm{arch}"
    ok, reason = bin_backup_status(
        current, arch, expected_commit, require_hashes=True,
        require_signature=True, manifest_key=manifest_key,
    )
    if ok:
        return current, reason
    return None, f"no valid runtime: sm{arch} -> {reason}"


def ensure_executables(directory: str | Path) -> list[str]:
    """Restore execute permission only on the known llama-server binary."""
    changed = []
    for name in REQUIRED_BIN_FILES:
        if name.endswith(".so"):
            continue
        entry = Path(directory) / name
        if entry.is_file():
            mode = entry.stat().st_mode
            if not mode & 0o111:
                entry.chmod(mode | 0o755)
                changed.append(entry.name)
    return changed


def sha256_file(path: str | Path, chunk_size: int = 8 * 1024 * 1024,
                progress_label: str | None = None) -> str:
    digest = hashlib.sha256()
    target = Path(path)
    total = target.stat().st_size
    done = 0
    next_report = 512 * 1024 * 1024
    started = time.monotonic()
    with target.open("rb") as handle:
        for block in iter(lambda: handle.read(chunk_size), b""):
            digest.update(block)
            done += len(block)
            if progress_label and (done >= next_report or done == total):
                elapsed = max(time.monotonic() - started, 0.001)
                speed = done / elapsed
                percent = done / total * 100 if total else 100.0
                width = 24
                filled = min(width, int(width * percent / 100))
                bar = "=" * filled + (">" if filled < width else "")
                bar += "." * (width - len(bar))
                eta = (total - done) / speed if speed > 0 else 0
                eta_text = f"{int(eta // 60):02d}:{int(eta % 60):02d}" if speed > 0 else "--:--"
                sys.stdout.write(
                    f"\r{progress_label} [{bar}] {percent:6.2f}% | "
                    f"{done / 1024**2:,.0f}/{total / 1024**2:,.0f} MiB | "
                    f"{speed / 1024**2:.1f} MiB/s | ETA {eta_text}"
                )
                sys.stdout.flush()
                next_report = done + 512 * 1024 * 1024
    if progress_label:
        sys.stdout.write("\n")
        sys.stdout.flush()
    return digest.hexdigest()


def verify_model(path: str | Path, min_bytes: int,
                 expected_sha256: str | None = None,
                 manifest_path: str | Path | None = None) -> tuple[str, str]:
    """Validate GGUF magic/size and SHA-256; sidecar may live on writable storage."""
    model = Path(path)
    if not model.is_file():
        raise FileNotFoundError(f"model not found: {model}")
    size = model.stat().st_size
    if size < min_bytes:
        raise ValueError(f"model too small: {size} bytes; expected at least {min_bytes}")
    with model.open("rb") as handle:
        if handle.read(4) != b"GGUF":
            raise ValueError(f"invalid GGUF magic: {model}")
    digest = sha256_file(model, progress_label="Model SHA-256")
    if expected_sha256:
        expected = expected_sha256.strip().lower()
        if not re.fullmatch(r"[0-9a-f]{64}", expected):
            raise ValueError("expected_sha256 must contain exactly 64 hexadecimal characters")
        if digest != expected:
            raise ValueError(f"sha256 mismatch: got {digest}, expected {expected}")
        return digest, "matches pinned SHA-256"
    sidecar = Path(manifest_path) if manifest_path else model.with_name(model.name + ".sha256")
    if sidecar.is_file():
        tokens = sidecar.read_text(encoding="utf-8").strip().split()
        recorded = tokens[0].lower() if tokens else ""
        if recorded != digest:
            raise ValueError(f"model SHA-256 differs from manifest {sidecar}")
        return digest, "matches trust-on-first-use SHA-256 manifest"
    sidecar.parent.mkdir(parents=True, exist_ok=True)
    sidecar.write_text(f"{digest}  {model.name}\n", encoding="utf-8")
    return digest, "SHA-256 recorded in writable trust-on-first-use manifest"


def find_model_candidates(input_root: str | Path, model_file: str) -> list[Path]:
    """Stable candidate order; caller must reject ambiguity rather than choose arbitrarily."""
    root = Path(input_root)
    if not root.exists():
        return []
    return sorted((p for p in root.rglob(model_file) if p.is_file()),
                  key=lambda p: (len(p.parts), str(p).lower()))


def check_disk_space(path: str | Path, required_bytes: int) -> tuple[bool, int]:
    free = shutil.disk_usage(Path(path)).free
    return free >= required_bytes, free


def stage_runtime(source: str | Path, destination: str | Path) -> Path:
    """Copy to a clean sibling staging directory and roll back if activation fails."""
    src, dst = Path(source), Path(destination)
    if not src.is_dir():
        raise NotADirectoryError(f"runtime source does not exist: {src}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=dst.name + ".staging-", dir=dst.parent))
    old = dst.with_name(dst.name + ".old")
    moved_old = False
    try:
        shutil.copytree(src, stage, dirs_exist_ok=True)
        if old.exists():
            shutil.rmtree(old)
        if dst.exists():
            dst.replace(old)
            moved_old = True
        try:
            stage.replace(dst)
        except Exception:
            if moved_old and old.exists() and not dst.exists():
                old.replace(dst)
                moved_old = False
            raise
        if old.exists():
            shutil.rmtree(old)
        return dst
    finally:
        if stage.exists():
            shutil.rmtree(stage, ignore_errors=True)
