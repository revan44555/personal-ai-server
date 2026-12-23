"""Authenticated runtime build manifests using an out-of-band HMAC key."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

MANIFEST_NAME = "build-info.json"
SIGNATURE_NAME = "build-info.sig.json"
SCHEMA_VERSION = 1
DEFAULT_VALIDITY_DAYS = 90


def _key_bytes(secret: str) -> bytes:
    if not isinstance(secret, str):
        raise ValueError("Runtime manifest key is not configured.")
    key = secret.encode("utf-8")
    if len(key) < 32:
        raise ValueError("Runtime manifest key must contain at least 32 bytes.")
    return key


def _utc_text(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse_utc(value: str) -> datetime:
    if not isinstance(value, str) or not value:
        raise ValueError("Manifest timestamp is missing.")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Manifest timestamps must include a timezone.")
    return parsed.astimezone(timezone.utc)


def _atomic_write(path: Path, payload: bytes) -> None:
    """Atomically replace a file using a unique, private temporary file."""
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_name, path)
        # Persist the directory entry where the platform supports directory fsync.
        try:
            directory_fd = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except OSError:
            pass
    except BaseException:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
        raise


def sign_runtime_manifest(
    directory: str | Path,
    secret: str,
    *,
    validity_days: int = DEFAULT_VALIDITY_DAYS,
    now: datetime | None = None,
) -> dict:
    """Add a bounded validity window and HMAC-SHA256-authenticate build-info.json.

    The key must be stored in Kaggle/Colab Secrets, never beside the Drive cache.
    """
    key = _key_bytes(secret)
    if isinstance(validity_days, bool) or not isinstance(validity_days, int) or not 1 <= validity_days <= 180:
        raise ValueError("validity_days must be an integer from 1 to 180.")
    root = Path(directory)
    manifest_path = root / MANIFEST_NAME
    if not manifest_path.is_file() or manifest_path.is_symlink():
        raise FileNotFoundError(f"Regular {MANIFEST_NAME} file is required.")
    info = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(info, dict):
        raise ValueError("Runtime manifest must be a JSON object.")
    issued = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    info["manifest_schema_version"] = SCHEMA_VERSION
    info["manifest_issued_at_utc"] = _utc_text(issued)
    info["manifest_expires_at_utc"] = _utc_text(issued + timedelta(days=validity_days))
    raw = (json.dumps(info, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n").encode("utf-8")
    _atomic_write(manifest_path, raw)

    signature = hmac.new(key, raw, hashlib.sha256).hexdigest()
    sidecar = {
        "schema_version": SCHEMA_VERSION,
        "algorithm": "HMAC-SHA256",
        "key_id": hashlib.sha256(key).hexdigest()[:16],
        "manifest_sha256": hashlib.sha256(raw).hexdigest(),
        "signature": signature,
    }
    signature_path = root / SIGNATURE_NAME
    _atomic_write(
        signature_path,
        (json.dumps(sidecar, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8"),
    )
    return sidecar


def verify_runtime_manifest(
    directory: str | Path,
    secret: str | None,
    *,
    now: datetime | None = None,
) -> tuple[bool, str]:
    """Verify signature, key identity and expiry before trusting runtime metadata."""
    try:
        key = _key_bytes(secret)  # type: ignore[arg-type]
        root = Path(directory)
        manifest_path = root / MANIFEST_NAME
        signature_path = root / SIGNATURE_NAME
        if (not manifest_path.is_file() or manifest_path.is_symlink()
                or not signature_path.is_file() or signature_path.is_symlink()):
            return False, "signed runtime manifest or signature file is missing"
        raw = manifest_path.read_bytes()
        sidecar = json.loads(signature_path.read_text(encoding="utf-8"))
        info = json.loads(raw)
        if not isinstance(sidecar, dict) or not isinstance(info, dict):
            return False, "runtime signature or manifest is not a JSON object"
        if sidecar.get("schema_version") != SCHEMA_VERSION or sidecar.get("algorithm") != "HMAC-SHA256":
            return False, "unsupported runtime signature schema or algorithm"
        key_id = hashlib.sha256(key).hexdigest()[:16]
        if not hmac.compare_digest(str(sidecar.get("key_id", "")), key_id):
            return False, "runtime manifest was signed with a different key"
        manifest_digest = hashlib.sha256(raw).hexdigest()
        if not hmac.compare_digest(str(sidecar.get("manifest_sha256", "")), manifest_digest):
            return False, "runtime manifest SHA-256 does not match its signature"
        expected = hmac.new(key, raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(str(sidecar.get("signature", "")), expected):
            return False, "runtime manifest authentication failed"
        if info.get("manifest_schema_version") != SCHEMA_VERSION:
            return False, "unsupported runtime manifest schema"
        issued = _parse_utc(info.get("manifest_issued_at_utc"))
        expires = _parse_utc(info.get("manifest_expires_at_utc"))
        current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        if issued > current + timedelta(minutes=5):
            return False, "runtime manifest issue time is in the future"
        if expires <= current:
            return False, "runtime manifest has expired"
        if expires <= issued or expires - issued > timedelta(days=180):
            return False, "runtime manifest validity window is invalid"
        return True, "runtime manifest signature and validity window verified"
    except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
        return False, f"runtime manifest verification failed: {exc}"


if __name__ == "__main__":
    import secrets
    print(secrets.token_urlsafe(32))
