"""llama-server lifecycle shared by the Kaggle and Colab launchers."""
from __future__ import annotations

import os
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

import requests

WEB_DIR = Path(__file__).resolve().parents[1] / "web"


def build_server_args(cfg: dict, server: str | Path, model: str | Path,
                      api_key_file: str | Path | None = None,
                      web_dir: str | Path | None = WEB_DIR) -> list[str]:
    """Command line for llama-server. The API key is only ever passed as a file."""
    args = [
        str(server), "--model", str(model), "--alias", cfg["model_name"],
        "--host", "127.0.0.1", "--port", str(cfg["port"]),
        "--ctx-size", str(cfg["context_length"]),
        "--n-gpu-layers", "99", "--parallel", "1",
        "--batch-size", "512", "--ubatch-size", "128",
        "--jinja", "--reasoning", "off", "--metrics",
    ]
    if web_dir and (Path(web_dir) / "index.html").is_file():
        args += ["--path", str(web_dir)]
    if api_key_file:
        args += ["--api-key-file", str(api_key_file)]
    return args


def port_in_use(port: int) -> bool:
    with socket.socket() as sock:
        return sock.connect_ex(("127.0.0.1", port)) == 0


def start_with_fallback(cfg: dict, server: str | Path, model: str | Path, log_path: str | Path,
                        **options) -> "LlamaServer":
    """Start with context_length; if that fails, retry once with context_fallback."""
    try:
        return LlamaServer(cfg, server, model, log_path, **options).start()
    except (RuntimeError, TimeoutError) as exc:
        smaller = cfg.get("context_fallback")
        if not smaller or smaller >= cfg["context_length"] or port_in_use(cfg["port"]):
            raise
        print(f"Start failed with context {cfg['context_length']} ({exc}); retrying with {smaller}.")
        return LlamaServer({**cfg, "context_length": smaller}, server, model, log_path, **options).start()


class LlamaServer:
    """One llama-server process with its log, key file and optional time limit."""

    def __init__(self, cfg: dict, server: str | Path, model: str | Path, log_path: str | Path,
                 api_key: str = "", env: dict | None = None,
                 key_file: str | Path = "/tmp/personal-ai-server-api-keys.txt"):
        self.cfg, self.server, self.model = cfg, server, model
        self.api_key = (api_key or "").strip()
        self.env = env
        self.log_path = Path(log_path)
        self.key_file = Path(key_file)
        self.base_url = f"http://127.0.0.1:{cfg['port']}"
        self.process: subprocess.Popen | None = None
        self.on_stop: list[Callable[[], None]] = []
        self._log = None
        self._timer: threading.Timer | None = None
        self._stop_lock = threading.RLock()

    def running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def auth_headers(self) -> dict[str, str]:
        return {"Authorization": "Bearer " + self.api_key} if self.api_key else {}

    def start(self, timeout: float = 360) -> "LlamaServer":
        if port_in_use(self.cfg["port"]):
            raise RuntimeError(f"Port {self.cfg['port']} is already in use; stop the old server first.")
        self.key_file.unlink(missing_ok=True)
        if self.api_key:
            fd = os.open(self.key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(self.api_key + "\n")
        args = build_server_args(self.cfg, self.server, self.model,
                                 self.key_file if self.api_key else None)
        self._log = self.log_path.open("w")
        try:
            self.process = subprocess.Popen(args, stdout=self._log, stderr=subprocess.STDOUT,
                                            env=self.env, start_new_session=True)
            self._wait_healthy(timeout)
        except BaseException:
            print(self.log_tail())
            self.stop()
            raise
        return self

    def _wait_healthy(self, timeout: float) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError("llama-server exited during startup")
            try:
                if requests.get(self.base_url + "/health", timeout=3).ok:
                    return
            except requests.RequestException:
                pass
            time.sleep(2)
        raise TimeoutError(f"llama-server did not become healthy within {timeout:.0f}s")

    def stop_after(self, seconds: float) -> None:
        self._cancel_timer()
        self._timer = threading.Timer(seconds, self._expire)
        self._timer.daemon = True
        self._timer.start()

    def _expire(self) -> None:
        print("Service time limit reached; stopping llama-server. Stop the notebook session separately.")
        self.stop()

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def log_tail(self, limit: int = 16000) -> str:
        if self._log is not None and not self._log.closed:
            self._log.flush()
        return self.log_path.read_text(errors="ignore")[-limit:] if self.log_path.is_file() else ""

    def stop(self) -> None:
        """Idempotently stop hooks/process and always release key/log resources.

        A failing cleanup hook must never prevent the API process from being stopped
        or its API-key file from being removed.
        """
        with self._stop_lock:
            self._cancel_timer()
            hooks, self.on_stop = self.on_stop, []
            for hook in hooks:
                try:
                    hook()
                except Exception as exc:
                    print(f"Cleanup hook failed ({getattr(hook, '__name__', 'hook')}): {exc}")

            process = self.process
            try:
                if process is not None and process.poll() is None:
                    try:
                        process.terminate()
                    except ProcessLookupError:
                        pass
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)
            finally:
                self.key_file.unlink(missing_ok=True)
                if self._log is not None and not self._log.closed:
                    self._log.close()
