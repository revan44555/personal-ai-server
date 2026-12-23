"""Cloudflare Quick Tunnel: pinned binary, authenticated-only exposure."""
from __future__ import annotations

import hashlib
import os
import platform
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

CLOUDFLARED_VERSION = "2026.10.4"
CLOUDFLARED_SHA256 = {
    "cloudflared-linux-amd64": "ae5e8add7884b0531d66bbca4570d1de491ff6da51e4ebe7eb160cdf241d9e42",
    "cloudflared-linux-arm64": "2b7203b4fb0ba28a0c1e12f8855ce2c25f76d266a8d5edafac5540b6812acff6",
}


def asset_name(machine: str | None = None) -> str:
    machine = (machine or platform.machine()).lower()
    if machine in ("x86_64", "amd64"):
        return "cloudflared-linux-amd64"
    if machine in ("aarch64", "arm64"):
        return "cloudflared-linux-arm64"
    raise RuntimeError("Unsupported architecture for cloudflared: " + machine)


def download_cloudflared(directory: str | Path) -> Path:
    """Download the pinned release and refuse to run it unless its SHA-256 matches."""
    name = asset_name()
    target = Path(directory) / "cloudflared"
    temporary = target.with_suffix(".download")
    url = f"https://github.com/cloudflare/cloudflared/releases/download/{CLOUDFLARED_VERSION}/{name}"
    digest = hashlib.sha256()
    with requests.get(url, stream=True, timeout=(15, 120)) as response:
        response.raise_for_status()
        with temporary.open("wb") as handle:
            for chunk in response.iter_content(chunk_size=1024 * 1024):
                digest.update(chunk)
                handle.write(chunk)
    if digest.hexdigest() != CLOUDFLARED_SHA256[name]:
        temporary.unlink(missing_ok=True)
        raise RuntimeError("cloudflared SHA-256 does not match the pinned release; not running it.")
    temporary.chmod(0o755)
    temporary.replace(target)
    return target


def require_auth(url: str, api_key: str, model_name: str) -> None:
    """Fail unless the key works AND a request without it is rejected."""
    good = requests.get(url + "/v1/models", headers={"Authorization": "Bearer " + api_key},
                        timeout=(10, 25))
    good.raise_for_status()
    ids = [item.get("id") for item in good.json().get("data", [])]
    if model_name not in ids:
        raise RuntimeError(f"Expected model not listed: {ids}")
    anonymous = requests.get(url + "/v1/models", timeout=(10, 25))
    if anonymous.status_code != 401:
        raise RuntimeError(f"Auth guard failed: request without key returned {anonymous.status_code}")


class QuickTunnel:
    def __init__(self, binary: str | Path, log_path: str | Path):
        self.binary, self.log_path = Path(binary), Path(log_path)
        self.process: subprocess.Popen | None = None
        self.url: str | None = None
        self._log = None

    def start(self, base_url: str, api_key: str, model_name: str, timeout: float = 90) -> str:
        if not (api_key or "").strip():
            raise RuntimeError("Refusing to open a public tunnel without a valid gateway Bearer key.")
        require_auth(base_url, api_key, model_name)
        env = os.environ.copy()
        env.pop("LLAMA_API_KEY", None)
        self._log = self.log_path.open("w")
        try:
            self.process = subprocess.Popen(
                [str(self.binary), "tunnel", "--no-autoupdate", "--protocol", "http2",
                 "--url", base_url],
                stdout=self._log, stderr=subprocess.STDOUT, env=env, start_new_session=True,
            )
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                if self.process.poll() is not None:
                    raise RuntimeError("cloudflared exited unexpectedly")
                match = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com",
                                  self.log_path.read_text(errors="ignore"))
                if match:
                    try:
                        require_auth(match.group(0), api_key, model_name)
                    except requests.RequestException:
                        time.sleep(3)  # DNS and edge routing need a moment
                        continue
                    self.url = match.group(0)
                    return self.url
                time.sleep(2)
            raise TimeoutError(f"No working authenticated HTTPS tunnel within {timeout:.0f}s")
        except BaseException:
            print(self.log_path.read_text(errors="ignore")[-8000:])
            self.stop()
            raise

    def stop(self) -> None:
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
        if self._log is not None and not self._log.closed:
            self._log.close()


NGROK_PACKAGE = "ngrok==1.8.0"


def _outside_event_loop(function, *args, **kwargs):
    """The ngrok SDK returns awaitables inside a running loop (Jupyter); a thread has none."""
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(function, *args, **kwargs).result()


class NgrokTunnel:
    """Streaming-capable tunnel with a stable address, using the official ngrok SDK."""

    def __init__(self, authtoken: str, domain: str = ""):
        self.authtoken, self.domain = authtoken.strip(), domain.strip()
        self.url: str | None = None
        self._sdk = None

    def _load(self):
        try:
            import ngrok
        except ImportError:
            subprocess.run([sys.executable, "-m", "pip", "install", "-q", NGROK_PACKAGE],
                           check=True, timeout=300)
            import ngrok
        return ngrok

    def start(self, base_url: str, api_key: str, model_name: str) -> str:
        if not (api_key or "").strip():
            raise RuntimeError("Refusing to open a public tunnel without a valid gateway Bearer key.")
        require_auth(base_url, api_key, model_name)
        self._sdk = self._load()
        options = {"authtoken": self.authtoken}
        if self.domain:
            options["domain"] = self.domain
        listener = _outside_event_loop(self._sdk.forward, base_url, **options)
        self.url = listener.url()
        try:
            require_auth(self.url, api_key, model_name)
        except BaseException:
            self.stop()
            raise
        return self.url

    def stop(self) -> None:
        if self._sdk is not None and self.url:
            url, self.url = self.url, None
            _outside_event_loop(self._sdk.disconnect, url)


def open_tunnel(base_url: str, api_key: str, model_name: str, work_dir: str | Path,
                ngrok_token: str = "", ngrok_domain: str = ""):
    """ngrok when a token is given (streams, fixed address); otherwise a Quick Tunnel."""
    if (ngrok_token or "").strip():
        tunnel = NgrokTunnel(ngrok_token, ngrok_domain or "")
    else:
        tunnel = QuickTunnel(download_cloudflared(work_dir), Path(work_dir) / "cloudflared.log")
    tunnel.start(base_url, api_key, model_name)
    return tunnel


def register_worker(worker_url: str, secret: str, tunnel_url: str) -> None:
    response = requests.post(worker_url.rstrip("/") + "/_internal/register",
                             headers={"Authorization": "Bearer " + secret},
                             json={"url": tunnel_url}, timeout=(10, 30))
    response.raise_for_status()
    if response.json().get("registered") is not True:
        raise RuntimeError("Worker did not confirm the tunnel registration.")
