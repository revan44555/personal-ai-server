"""Small Google Drive cache client for Kaggle, using OAuth refresh tokens and resumable uploads."""
from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import Callable

import requests


class DriveCacheError(RuntimeError):
    pass


class _RangeUnsupported(DriveCacheError):
    """Internal signal: server ignored byte ranges; use the sequential path."""


class _RangeRetryable(DriveCacheError):
    """A partial response was truncated or had a retryable transfer-length error."""


def _write_progress(label: str, done: int, total: int, started: float) -> None:
    """Render transfer progress in-place instead of appending a log line per chunk."""
    elapsed = max(time.monotonic() - started, 0.001)
    speed = done / elapsed
    percent = min(100.0, done / total * 100) if total else 0.0
    width = 24
    filled = min(width, int(width * percent / 100))
    bar = "=" * filled + (">" if filled < width else "")
    bar += "." * (width - len(bar))
    eta = (total - done) / speed if total and speed > 0 else 0
    eta_text = f"{int(eta // 60):02d}:{int(eta % 60):02d}" if speed > 0 else "--:--"
    line = (f"\r{label} [{bar}] {percent:6.2f}% | "
            f"{done / 1024**2:,.0f}/{total / 1024**2:,.0f} MiB | "
            f"{speed / 1024**2:.1f} MiB/s | ETA {eta_text}")
    sys.stdout.write(line)
    sys.stdout.flush()


def _finish_progress() -> None:
    sys.stdout.write("\n")
    sys.stdout.flush()


class DriveCache:
    """Drive API v3 client restricted to files created by this OAuth app (drive.file scope)."""

    API = "https://www.googleapis.com/drive/v3"
    UPLOAD = "https://www.googleapis.com/upload/drive/v3"

    def __init__(self, client_id: str, client_secret: str, refresh_token: str,
                 root_folder_name: str = "personal-ai-server"):
        self.client_id = client_id
        self.client_secret = client_secret
        self.refresh_token = refresh_token
        self.session = requests.Session()
        self.access_token = ""
        self.expires_at = 0.0
        self.root_id = self.ensure_folder(root_folder_name, "root")
        self.model_folder_id = self.ensure_folder("model-cache", self.root_id)
        self.runtime_folder_id = self.ensure_folder("llama-runtime", self.root_id)

    @classmethod
    def from_kaggle_secrets(cls, root_folder_name: str = "personal-ai-server"):
        from kaggle_secrets import UserSecretsClient
        secrets = UserSecretsClient()
        keys = ("GOOGLE_DRIVE_CLIENT_ID", "GOOGLE_DRIVE_CLIENT_SECRET",
                "GOOGLE_DRIVE_REFRESH_TOKEN")
        values = {key: secrets.get_secret(key) for key in keys}
        if not all(values.values()):
            raise DriveCacheError("Kaggle Secrets missing one or more Google Drive OAuth values.")
        return cls(values[keys[0]], values[keys[1]], values[keys[2]], root_folder_name)

    def _token(self, force: bool = False) -> str:
        if not force and self.access_token and time.time() < self.expires_at - 90:
            return self.access_token
        response = self.session.post(
            "https://oauth2.googleapis.com/token",
            data={"client_id": self.client_id, "client_secret": self.client_secret,
                  "refresh_token": self.refresh_token, "grant_type": "refresh_token"},
            timeout=30,
        )
        if not response.ok:
            raise DriveCacheError(f"Google OAuth token refresh failed ({response.status_code}): {response.text[:1000]}")
        payload = response.json()
        self.access_token = payload["access_token"]
        self.expires_at = time.time() + int(payload.get("expires_in", 3600))
        return self.access_token

    def _request(self, method: str, url: str, **kwargs):
        headers = dict(kwargs.pop("headers", {}))
        timeout = kwargs.pop("timeout", 90)  # popped once, so the 401 retry keeps it
        headers["Authorization"] = "Bearer " + self._token()
        response = self.session.request(method, url, headers=headers, timeout=timeout, **kwargs)
        if response.status_code == 401:
            headers["Authorization"] = "Bearer " + self._token(force=True)
            response = self.session.request(method, url, headers=headers, timeout=timeout, **kwargs)
        return response

    @staticmethod
    def _q(value: str) -> str:
        return value.replace("\\", "\\\\").replace("'", "\\'")

    def list_named(self, name: str, parent_id: str) -> list[dict]:
        query = f"name='{self._q(name)}' and '{self._q(parent_id)}' in parents and trashed=false"
        results, token = [], None
        while True:
            params = {"q": query, "pageSize": 100, "fields": "nextPageToken,files(id,name,size,mimeType,md5Checksum,sha256Checksum)"}
            if token:
                params["pageToken"] = token
            response = self._request("GET", self.API + "/files", params=params)
            if not response.ok:
                raise DriveCacheError(f"Drive list failed ({response.status_code}): {response.text[:1000]}")
            payload = response.json()
            results.extend(payload.get("files", []))
            token = payload.get("nextPageToken")
            if not token:
                return results

    def ensure_folder(self, name: str, parent_id: str) -> str:
        found = self.list_named(name, parent_id)
        if found:
            folders = [item for item in found if item.get("mimeType") == "application/vnd.google-apps.folder"]
            if folders:
                return folders[0]["id"]
        response = self._request(
            "POST", self.API + "/files",
            json={"name": name, "mimeType": "application/vnd.google-apps.folder",
                  "parents": [parent_id]},
            params={"fields": "id,name"},
        )
        if not response.ok:
            raise DriveCacheError(f"Drive folder creation failed ({response.status_code}): {response.text[:1000]}")
        return response.json()["id"]

    @staticmethod
    def _range_segments(total: int, chunk_size: int) -> list[tuple[int, int]]:
        """Return inclusive, non-overlapping byte ranges covering [0, total)."""
        if total < 0 or chunk_size <= 0:
            raise ValueError("total must be non-negative and chunk_size positive")
        return [(start, min(start + chunk_size, total) - 1)
                for start in range(0, total, chunk_size)]

    @staticmethod
    def _parse_content_range(value: str) -> tuple[int, int, int]:
        match = re.fullmatch(r"bytes\s+(\d+)-(\d+)/(\d+)", value.strip(), re.IGNORECASE)
        if not match:
            raise DriveCacheError(f"Invalid Content-Range header: {value!r}")
        start, end, total = map(int, match.groups())
        if start > end or end >= total:
            raise DriveCacheError(f"Impossible Content-Range header: {value!r}")
        return start, end, total

    @staticmethod
    def _verify_download(path: Path, expected_size: int | None,
                         expected_md5: str | None,
                         expected_sha256: str | None = None) -> None:
        actual_size = path.stat().st_size
        if expected_size is not None and expected_size > 0 and actual_size != expected_size:
            raise DriveCacheError(
                f"Incomplete Drive download: {actual_size}/{expected_size} bytes"
            )
        md5_digest = hashlib.md5() if expected_md5 else None
        sha256_digest = hashlib.sha256() if expected_sha256 else None
        if md5_digest or sha256_digest:
            with path.open("rb") as handle:
                for block in iter(lambda: handle.read(8 * 1024 * 1024), b""):
                    if md5_digest:
                        md5_digest.update(block)
                    if sha256_digest:
                        sha256_digest.update(block)
        if md5_digest and md5_digest.hexdigest().lower() != expected_md5.lower():
            raise DriveCacheError(
                f"Drive MD5 mismatch: got {md5_digest.hexdigest()}, expected {expected_md5}"
            )
        if sha256_digest and sha256_digest.hexdigest().lower() != expected_sha256.lower():
            raise DriveCacheError(
                f"Drive SHA-256 mismatch: got {sha256_digest.hexdigest()}, expected {expected_sha256}"
            )

    def _probe_range(self, file_id: str, total: int) -> str | None:
        """Confirm that Drive really returns byte 0 only, not a full 200 response."""
        response = self._request(
            "GET", f"{self.API}/files/{file_id}",
            params={"alt": "media"},
            headers={"Range": "bytes=0-0", "Accept-Encoding": "identity"},
            stream=True, timeout=60,
        )
        try:
            if response.status_code == 200:
                raise _RangeUnsupported("Drive ignored the Range header (HTTP 200).")
            if response.status_code != 206:
                raise DriveCacheError(
                    f"Drive range probe failed ({response.status_code}): {response.text[:500]}"
                )
            if self._parse_content_range(response.headers.get("Content-Range", "")) != (0, 0, total):
                raise DriveCacheError("Drive range probe returned an unexpected Content-Range.")
            first = next(response.iter_content(chunk_size=1), b"")
            if len(first) != 1:
                raise DriveCacheError("Drive range probe did not return exactly one byte.")
            etag = response.headers.get("ETag")
            return etag if etag and not etag.strip().startswith("W/") else None
        finally:
            response.close()

    def _download_range(
        self, file_id: str, start: int, end: int, total: int,
        etag: str | None, part_path: Path, progress: Callable[[int], None],
    ) -> None:
        """Download one immutable byte range to its own temporary file."""
        expected = end - start + 1
        temporary = part_path.with_suffix(part_path.suffix + ".partial")
        last_error = None
        for attempt in range(4):
            headers = {
                "Authorization": "Bearer " + self._token(),
                "Range": f"bytes={start}-{end}",
                "Accept-Encoding": "identity",
            }
            if etag:
                headers["If-Match"] = etag
            try:
                with requests.Session() as session:
                    response = session.get(
                        f"{self.API}/files/{file_id}",
                        params={"alt": "media"}, headers=headers,
                        stream=True, timeout=(20, 180),
                    )
                    try:
                        if response.status_code == 401 and attempt < 3:
                            self._token(force=True)
                            last_error = DriveCacheError("Drive access token expired during range download.")
                            continue
                        if response.status_code == 200:
                            raise _RangeUnsupported(
                                "Drive stopped honoring Range requests; switching to safe sequential download."
                            )
                        if response.status_code in (408, 425, 429, 500, 502, 503, 504):
                            retry_after = response.headers.get("Retry-After", "")
                            try:
                                delay = min(max(float(retry_after), 0.0), 20.0)
                            except (TypeError, ValueError):
                                delay = min(2 ** attempt, 8)
                            last_error = DriveCacheError(
                                f"Transient Drive HTTP {response.status_code} for bytes {start}-{end}"
                            )
                            if attempt < 3:
                                time.sleep(delay)
                                continue
                            raise last_error
                        if response.status_code != 206:
                            raise DriveCacheError(
                                f"Drive range {start}-{end} failed ({response.status_code}): "
                                f"{response.text[:500]}"
                            )
                        actual_range = self._parse_content_range(
                            response.headers.get("Content-Range", "")
                        )
                        if actual_range != (start, end, total):
                            raise DriveCacheError(
                                f"Drive returned Content-Range {actual_range}, "
                                f"expected {(start, end, total)}"
                            )
                        length = response.headers.get("Content-Length")
                        if length and int(length) != expected:
                            raise _RangeRetryable(
                                f"Drive range length mismatch for {start}-{end}: {length} != {expected}"
                            )
                        done = 0
                        with temporary.open("wb") as handle:
                            for block in response.iter_content(chunk_size=1024 * 1024):
                                if not block:
                                    continue
                                done += len(block)
                                if done > expected:
                                    raise DriveCacheError(
                                        f"Drive sent too many bytes for range {start}-{end}"
                                    )
                                handle.write(block)
                        if done != expected:
                            raise _RangeRetryable(
                                f"Truncated Drive range {start}-{end}: {done}/{expected} bytes"
                            )
                        temporary.replace(part_path)
                        # Count bytes only after the complete range has been validated.
                        # A failed attempt must not inflate progress when it is retried.
                        progress(expected)
                        return
                    finally:
                        response.close()
            except _RangeUnsupported:
                temporary.unlink(missing_ok=True)
                raise
            except _RangeRetryable as exc:
                last_error = exc
                if attempt < 3:
                    time.sleep(min(2 ** attempt, 8))
                    continue
            except requests.RequestException as exc:
                last_error = exc
                if attempt < 3:
                    time.sleep(min(2 ** attempt, 8))
                    continue
            finally:
                if temporary.exists() and (not part_path.exists()):
                    # A failed attempt must never be mistaken for a completed part.
                    temporary.unlink(missing_ok=True)
        raise DriveCacheError(
            f"Could not download Drive range {start}-{end}: {last_error}"
        ) from last_error

    def _download_sequential(
        self, file_id: str, destination: Path, total: int,
        expected_md5: str | None, name: str,
        expected_sha256: str | None = None,
    ) -> None:
        temporary = destination.with_suffix(destination.suffix + ".partial")
        last_error = None
        for attempt in range(3):
            temporary.unlink(missing_ok=True)
            response = None
            try:
                response = self._request(
                    "GET", f"{self.API}/files/{file_id}",
                    params={"alt": "media"}, stream=True, timeout=180,
                )
                if not response.ok:
                    raise DriveCacheError(
                        f"Drive download failed ({response.status_code}): {response.text[:1000]}"
                    )
                done = 0
                started = time.monotonic()
                with temporary.open("wb") as handle:
                    for block in response.iter_content(chunk_size=8 * 1024 * 1024):
                        if block:
                            handle.write(block)
                            done += len(block)
                            if total:
                                _write_progress(f"Drive download {name}", done, total, started)
                if total:
                    _write_progress(f"Drive download {name}", done, total, started)
                    _finish_progress()
                response_size = int(response.headers.get("Content-Length", "0") or 0)
                self._verify_download(temporary, total or response_size or None, expected_md5, expected_sha256)
                temporary.replace(destination)
                return
            except (requests.RequestException, DriveCacheError) as exc:
                last_error = exc
                temporary.unlink(missing_ok=True)
                if attempt < 2:
                    time.sleep(min(2 ** attempt, 8))
            finally:
                if response is not None:
                    response.close()
        raise DriveCacheError(f"Sequential Drive download failed for {name}: {last_error}") from last_error

    def download_named(
        self, name: str, parent_id: str, destination: str | Path,
        workers: int = 4, chunk_size: int = 8 * 1024 * 1024,
    ) -> bool:
        """Download a Drive blob in parallel byte ranges, with verified sequential fallback.

        Only HTTP 206 responses with exact Content-Range and byte counts are accepted.
        A server that ignores Range is detected by a one-byte probe and falls back to
        sequential transfer. Each range has an isolated temporary file; the final archive
        is assembled in order, size/Drive-MD5 checked, and atomically promoted.
        """
        matches = self.list_named(name, parent_id)
        files = [item for item in matches
                 if item.get("mimeType") != "application/vnd.google-apps.folder"]
        if not files:
            return False
        item = max(files, key=lambda entry: int(entry.get("size", 0)))
        file_id = item["id"]
        total = int(item.get("size", 0))
        expected_md5 = item.get("md5Checksum")
        expected_sha256 = item.get("sha256Checksum")
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)

        # Small or metadata-less files are simpler and faster as one request.
        if total <= 0 or total < chunk_size or workers <= 1:
            self._download_sequential(file_id, destination, total, expected_md5, name, expected_sha256)
            return True

        parts_dir = destination.with_name(destination.name + ".parts")
        temporary = destination.with_suffix(destination.suffix + ".partial")
        import shutil
        shutil.rmtree(parts_dir, ignore_errors=True)
        temporary.unlink(missing_ok=True)
        parts_dir.mkdir(parents=True, exist_ok=True)
        try:
            etag = self._probe_range(file_id, total)
        except _RangeUnsupported as exc:
            print(f"Drive parallel download unavailable: {exc} Falling back to sequential.")
            shutil.rmtree(parts_dir, ignore_errors=True)
            self._download_sequential(file_id, destination, total, expected_md5, name, expected_sha256)
            return True
        except (DriveCacheError, requests.RequestException) as exc:
            print(f"Drive range probe failed: {exc} Falling back to sequential download.")
            shutil.rmtree(parts_dir, ignore_errors=True)
            self._download_sequential(file_id, destination, total, expected_md5, name, expected_sha256)
            return True

        segments = self._range_segments(total, chunk_size)
        progress_lock = threading.Lock()
        progress_done = 0
        started = time.monotonic()

        def report(amount: int) -> None:
            nonlocal progress_done
            with progress_lock:
                progress_done += amount
                _write_progress(f"Drive parallel download {name}", progress_done, total, started)

        try:
            max_workers = max(1, min(int(workers), 4, len(segments)))
            print(
                f"Drive parallel download: {len(segments)} ranges, "
                f"{max_workers} workers, {chunk_size // (1024 * 1024)} MiB/range"
            )
            with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
                futures = [
                    pool.submit(
                        self._download_range, file_id, start, end, total, etag,
                        parts_dir / f"part-{index:05d}.bin", report,
                    )
                    for index, (start, end) in enumerate(segments)
                ]
                for future in concurrent.futures.as_completed(futures):
                    future.result()

            with temporary.open("wb") as output:
                for index, _ in enumerate(segments):
                    part = parts_dir / f"part-{index:05d}.bin"
                    if not part.is_file():
                        raise DriveCacheError(f"Missing completed Drive range: {part.name}")
                    with part.open("rb") as source:
                        for block in iter(lambda: source.read(8 * 1024 * 1024), b""):
                            output.write(block)

            self._verify_download(temporary, total, expected_md5, expected_sha256)
            temporary.replace(destination)
            _finish_progress()
            return True
        except _RangeUnsupported as exc:
            print(f"\nDrive range support changed during transfer: {exc}")
            temporary.unlink(missing_ok=True)
            shutil.rmtree(parts_dir, ignore_errors=True)
            self._download_sequential(file_id, destination, total, expected_md5, name, expected_sha256)
            return True
        except (DriveCacheError, requests.RequestException) as exc:
            # Range support can be advertised but still fail under throttling or edge
            # instability. Discard every partial range and retry the complete archive
            # through the known sequential path before reporting a cache miss.
            temporary.unlink(missing_ok=True)
            shutil.rmtree(parts_dir, ignore_errors=True)
            print(f"Parallel Drive download failed: {exc}. Retrying sequentially.")
            self._download_sequential(file_id, destination, total, expected_md5, name, expected_sha256)
            return True
        except Exception:
            temporary.unlink(missing_ok=True)
            raise
        finally:
            shutil.rmtree(parts_dir, ignore_errors=True)

    def upload_file(self, source: str | Path, name: str, parent_id: str,
                    mime_type: str = "application/octet-stream") -> dict:
        source = Path(source)
        total = source.stat().st_size
        existing = self.list_named(name, parent_id)
        metadata = {"name": name, "mimeType": mime_type}
        if existing:
            file_id = existing[0]["id"]
            url = f"{self.UPLOAD}/files/{file_id}?uploadType=resumable"
            method = "PATCH"
        else:
            metadata["parents"] = [parent_id]
            url = f"{self.UPLOAD}/files?uploadType=resumable"
            method = "POST"
        init = self._request(
            method, url, json=metadata,
            headers={"Content-Type": "application/json; charset=UTF-8",
                     "X-Upload-Content-Type": mime_type,
                     "X-Upload-Content-Length": str(total)},
            timeout=60,
        )
        if not init.ok:
            raise DriveCacheError(f"Drive upload init failed ({init.status_code}): {init.text[:1000]}")
        session_url = init.headers.get("Location")
        if not session_url:
            raise DriveCacheError("Drive resumable upload did not return a session URL.")

        chunk_size = 8 * 1024 * 1024  # multiple of 256 KiB
        offset = 0
        stalled = 0  # attempts in a row that moved the offset no further
        started = time.monotonic()
        with source.open("rb") as handle:
            while offset < total:
                handle.seek(offset)
                block = handle.read(min(chunk_size, total - offset))
                end = offset + len(block) - 1
                try:
                    response = self.session.put(
                        session_url, data=block,
                        headers={"Content-Length": str(len(block)),
                                 "Content-Range": f"bytes {offset}-{end}/{total}"},
                        timeout=180,
                    )
                    if response.status_code >= 500 or response.status_code == 429:
                        response = self._upload_status(session_url, total)
                except requests.RequestException:
                    try:
                        response = self._upload_status(session_url, total)
                    except requests.RequestException:
                        response = None
                if response is not None and response.status_code in (200, 201):
                    _write_progress(f"Drive upload {name}", total, total, started)
                    _finish_progress()
                    return response.json()
                previous = offset
                if response is not None and response.status_code == 308:
                    received = response.headers.get("Range", "")
                    offset = int(received.rsplit("-", 1)[1]) + 1 if received else 0
                    _write_progress(f"Drive upload {name}", offset, total, started)
                elif response is not None and response.status_code < 500 and response.status_code != 429:
                    raise DriveCacheError(f"Drive upload failed ({response.status_code}): {response.text[:1000]}")
                stalled = 0 if offset > previous else stalled + 1
                if stalled >= 5:
                    raise DriveCacheError(f"Drive upload made no progress after {stalled} attempts: {name}")
                if stalled:
                    time.sleep(min(2 ** stalled, 16))
        raise DriveCacheError(f"Drive upload ended without a completion response for {name}.")

    def _upload_status(self, session_url: str, total: int):
        """Ask Drive how many bytes of a resumable upload it already holds."""
        return self.session.put(session_url, headers={"Content-Range": f"bytes */{total}"},
                                timeout=60)
