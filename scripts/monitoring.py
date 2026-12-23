"""GPU, system and llama.cpp metrics snapshots for authenticated monitoring."""
from __future__ import annotations

import csv
import math
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_GPU_QUERY = (
    "index,name,utilization.gpu,utilization.memory,"
    "memory.total,memory.used,memory.free,temperature.gpu"
)
_METRIC_LINE = re.compile(
    r"^([a-zA-Z_:][a-zA-Z0-9_:]*)(?:\{[^}]*\})?\s+"
    r"([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?|NaN|[+-]?Inf)$"
)


def _number(value: str) -> int | float | None:
    value = value.strip()
    if not value or value.upper() in {"N/A", "[NOT SUPPORTED]"}:
        return None
    try:
        parsed = float(value)
    except ValueError:
        return None
    if not math.isfinite(parsed):
        return None
    return int(parsed) if parsed.is_integer() else parsed


def gpu_snapshot() -> dict[str, Any]:
    """Read all visible NVIDIA devices without requiring NVML or extra packages."""
    try:
        result = subprocess.run(
            [
                "nvidia-smi", f"--query-gpu={_GPU_QUERY}",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True, text=True, timeout=5, check=True,
        )
    except FileNotFoundError:
        return {"available": False, "error": "nvidia-smi is not installed", "devices": []}
    except subprocess.TimeoutExpired:
        return {"available": False, "error": "nvidia-smi timed out", "devices": []}
    except subprocess.CalledProcessError as exc:
        return {
            "available": False,
            "error": (exc.stderr or exc.stdout or "nvidia-smi failed").strip()[:200],
            "devices": [],
        }

    devices = []
    for row in csv.reader(result.stdout.splitlines()):
        if len(row) != 8:
            continue
        values = [value.strip() for value in row]
        devices.append({
            "index": _number(values[0]),
            "name": values[1],
            "utilization_gpu_percent": _number(values[2]),
            "utilization_memory_percent": _number(values[3]),
            "memory_total_mib": _number(values[4]),
            "memory_used_mib": _number(values[5]),
            "memory_free_mib": _number(values[6]),
            "temperature_celsius": _number(values[7]),
        })
    return {
        "available": bool(devices),
        "error": None if devices else "nvidia-smi returned no GPU rows",
        "devices": devices,
    }


def system_snapshot(root: str | Path = ".") -> dict[str, Any]:
    memory: dict[str, int | None] = {
        "ram_total_mib": None, "ram_available_mib": None, "ram_used_mib": None,
    }
    try:
        values = {}
        for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
            key, value = line.split(":", 1)
            if key in {"MemTotal", "MemAvailable"}:
                values[key] = int(value.strip().split()[0])
        total = values.get("MemTotal")
        available = values.get("MemAvailable")
        if total is not None and available is not None:
            memory = {
                "ram_total_mib": round(total / 1024),
                "ram_available_mib": round(available / 1024),
                "ram_used_mib": round((total - available) / 1024),
            }
    except (OSError, ValueError, IndexError):
        pass

    try:
        disk = shutil.disk_usage(root)
        disk_info = {
            "disk_total_gib": round(disk.total / (1024 ** 3), 2),
            "disk_free_gib": round(disk.free / (1024 ** 3), 2),
        }
    except OSError:
        disk_info = {"disk_total_gib": None, "disk_free_gib": None}
    return {**memory, **disk_info}


def parse_prometheus_metrics(text: str) -> dict[str, float]:
    """Extract scalar llama.cpp metrics; skip comments and unknown series."""
    metrics: dict[str, float] = {}
    if not isinstance(text, str):
        return metrics
    for line in text.splitlines():
        if not line or line.startswith("#") or "{" in line:
            continue
        match = _METRIC_LINE.match(line.strip())
        if not match:
            continue
        name, raw = match.groups()
        if not name.startswith("llamacpp:"):
            continue
        try:
            value = float(raw)
        except ValueError:
            continue
        if math.isfinite(value):
            metrics[name] = value
    return metrics


def monitoring_snapshot(metrics_text: str | None = None,
                        *, root: str | Path = ".") -> dict[str, Any]:
    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "metrics_available": metrics_text is not None,
        "llama": parse_prometheus_metrics(metrics_text or ""),
        "gpus": gpu_snapshot(),
        "system": system_snapshot(root),
    }
