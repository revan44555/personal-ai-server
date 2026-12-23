"""Persistent, privacy-preserving SQLite token-bucket rate limiting."""
from __future__ import annotations

import hashlib
import hmac
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Callable


class SQLiteTokenBucketLimiter:
    """Atomic token buckets shared across gateway restarts and worker processes."""

    def __init__(
        self,
        path: str,
        secret: str,
        capacity: int = 20,
        refill_period: float = 60.0,
        max_clients: int = 4096,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if not path or not secret or capacity < 1 or refill_period <= 0 or max_clients < 1:
            raise ValueError("Rate-limit settings and storage path must be valid.")
        self.path = path
        self.capacity = float(capacity)
        self.refill_rate = self.capacity / float(refill_period)
        self.max_clients = int(max_clients)
        self.clock = clock
        self._secret = secret.encode("utf-8")
        self._lock = threading.Lock()

        if path != ":memory:":
            db_path = Path(path)
            # Apply restrictive permissions only to directories this code creates.
            # Never change the mode of an existing caller-managed parent directory.
            db_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            flags = os.O_CREAT | os.O_RDWR
            if hasattr(os, "O_NOFOLLOW"):
                flags |= os.O_NOFOLLOW
            fd = os.open(db_path, flags, 0o600)
            os.close(fd)
            os.chmod(db_path, 0o600)

        self._db = sqlite3.connect(path, timeout=10, check_same_thread=False)
        self._db.execute("PRAGMA busy_timeout=10000")
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute(
            """CREATE TABLE IF NOT EXISTS rate_limit_buckets (
                client_key TEXT PRIMARY KEY,
                tokens REAL NOT NULL,
                updated_at REAL NOT NULL
            )"""
        )
        self._db.execute(
            "CREATE INDEX IF NOT EXISTS idx_rate_limit_updated "
            "ON rate_limit_buckets(updated_at)"
        )
        self._db.commit()
        if path != ":memory:":
            os.chmod(path, 0o600)

    def allow(self, key: str) -> tuple[bool, float]:
        # Store a keyed digest rather than raw client IP addresses.
        client_key = hmac.new(
            self._secret, str(key).encode("utf-8"), hashlib.sha256
        ).hexdigest()
        now = float(self.clock())
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                row = self._db.execute(
                    "SELECT tokens, updated_at FROM rate_limit_buckets WHERE client_key=?",
                    (client_key,),
                ).fetchone()
                if row is None:
                    tokens = self.capacity
                else:
                    previous_tokens, updated_at = row
                    elapsed = max(0.0, now - float(updated_at))
                    tokens = min(
                        self.capacity,
                        float(previous_tokens) + elapsed * self.refill_rate,
                    )

                allowed = tokens >= 1.0
                retry_after = 0.0
                if allowed:
                    tokens -= 1.0
                else:
                    retry_after = (1.0 - tokens) / self.refill_rate

                self._db.execute(
                    """INSERT INTO rate_limit_buckets(client_key,tokens,updated_at)
                       VALUES(?,?,?)
                       ON CONFLICT(client_key) DO UPDATE SET
                       tokens=excluded.tokens, updated_at=excluded.updated_at""",
                    (client_key, tokens, now),
                )
                count = self._db.execute(
                    "SELECT COUNT(*) FROM rate_limit_buckets"
                ).fetchone()[0]
                excess = int(count) - self.max_clients
                if excess > 0:
                    self._db.execute(
                        """DELETE FROM rate_limit_buckets WHERE client_key IN (
                               SELECT client_key FROM rate_limit_buckets
                               ORDER BY updated_at ASC LIMIT ?
                           )""",
                        (excess,),
                    )
                self._db.commit()
                return allowed, retry_after
            except Exception:
                self._db.rollback()
                raise

    def close(self) -> None:
        with self._lock:
            self._db.close()
