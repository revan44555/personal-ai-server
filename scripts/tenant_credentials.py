"""Persistent tenant credential registry; only keyed token digests are stored."""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import stat
import threading
from datetime import date, datetime, timedelta, timezone
import uuid
from pathlib import Path
from typing import Any


_TENANT_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
_MIN_TOKEN_LENGTH = 32
_MAX_AUDIT_EVENTS_PER_TENANT = 100_000


class CredentialError(ValueError):
    """Invalid tenant credential operation or configuration."""


class TenantCredentialStore:
    """SQLite-backed tenant credentials with one-way keyed token digests."""

    def __init__(self, path: str | Path, hmac_key: str):
        if not isinstance(hmac_key, str) or len(hmac_key) < 32:
            raise CredentialError("Credential HMAC key must contain at least 32 characters.")
        if not str(path):
            raise CredentialError("Credential database path is required.")
        self.path = str(path)
        self._key = hmac_key.encode("utf-8")
        self._lock = threading.RLock()

        if self.path != ":memory:":
            db_path = Path(self.path).expanduser()
            db_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            flags = os.O_CREAT | os.O_RDWR
            if hasattr(os, "O_NOFOLLOW"):
                flags |= os.O_NOFOLLOW
            fd = os.open(db_path, flags, 0o600)
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    raise CredentialError("Credential database must be a regular file.")
                os.fchmod(fd, 0o600)
            finally:
                os.close(fd)
            self.path = str(db_path)

        self._db = sqlite3.connect(self.path, timeout=10, check_same_thread=False)
        self._db.execute("PRAGMA busy_timeout=10000")
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute(
            """CREATE TABLE IF NOT EXISTS tenant_credentials (
                credential_id TEXT PRIMARY KEY,
                token_digest TEXT NOT NULL UNIQUE,
                tenant_id TEXT NOT NULL,
                label TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                revoked_at TEXT
            )"""
        )
        self._db.execute(
            "CREATE INDEX IF NOT EXISTS idx_tenant_credentials_active "
            "ON tenant_credentials(token_digest) WHERE revoked_at IS NULL"
        )
        self._db.execute(
            """CREATE TABLE IF NOT EXISTS tenant_usage_daily (
                usage_date TEXT NOT NULL,
                tenant_id TEXT NOT NULL,
                category TEXT NOT NULL,
                request_count INTEGER NOT NULL DEFAULT 0,
                last_request_at TEXT NOT NULL,
                PRIMARY KEY (usage_date, tenant_id, category)
            )"""
        )
        self._db.execute(
            "CREATE INDEX IF NOT EXISTS idx_tenant_usage_tenant_date "
            "ON tenant_usage_daily(tenant_id, usage_date)"
        )
        self._db.execute(
            """CREATE TABLE IF NOT EXISTS tenant_audit_events (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                occurred_at TEXT NOT NULL,
                tenant_id TEXT NOT NULL,
                category TEXT NOT NULL,
                method TEXT NOT NULL,
                status_code INTEGER NOT NULL
            )"""
        )
        self._db.execute(
            "CREATE INDEX IF NOT EXISTS idx_tenant_audit_tenant_time "
            "ON tenant_audit_events(tenant_id, occurred_at)"
        )
        self._db.execute(
            "CREATE INDEX IF NOT EXISTS idx_tenant_audit_tenant_id "
            "ON tenant_audit_events(tenant_id, event_id)"
        )
        self._db.commit()
        if self.path != ":memory:":
            os.chmod(self.path, 0o600)

    def _digest(self, token: str) -> str:
        return hmac.new(self._key, token.encode("utf-8"), hashlib.sha256).hexdigest()

    @staticmethod
    def _validate_tenant(tenant_id: str) -> None:
        if (not isinstance(tenant_id, str) or not _TENANT_RE.fullmatch(tenant_id)
                or tenant_id.lower() == "legacy"):
            raise CredentialError("Tenant ID must be 1-64 safe characters and cannot be 'legacy'.")

    def create(self, tenant_id: str, label: str = "") -> dict[str, str]:
        self._validate_tenant(tenant_id)
        if not isinstance(label, str) or len(label) > 80 or any(ord(ch) < 32 for ch in label):
            raise CredentialError("Credential label must be at most 80 printable characters.")
        token = secrets.token_urlsafe(36)
        credential_id = uuid.uuid4().hex
        digest = self._digest(token)
        with self._lock:
            try:
                self._db.execute("BEGIN IMMEDIATE")
                self._db.execute(
                    "INSERT INTO tenant_credentials "
                    "(credential_id, token_digest, tenant_id, label) VALUES (?, ?, ?, ?)",
                    (credential_id, digest, tenant_id, label),
                )
                self._db.commit()
            except Exception:
                self._db.rollback()
                raise
        # The raw token is returned once and is never persisted.
        return {"credential_id": credential_id, "tenant_id": tenant_id,
                "label": label, "api_key": token}

    def import_credential(
        self, token: str, tenant_id: str, label: str = "imported-static-map",
    ) -> dict[str, Any]:
        """Import an existing static-map token without displaying or storing it."""
        self._validate_tenant(tenant_id)
        if not isinstance(token, str) or len(token) < _MIN_TOKEN_LENGTH or token.strip() != token:
            raise CredentialError("Imported API key must contain at least 32 non-whitespace characters.")
        if not isinstance(label, str) or len(label) > 80 or any(ord(ch) < 32 for ch in label):
            raise CredentialError("Credential label must be at most 80 printable characters.")
        digest = self._digest(token)
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                existing = self._db.execute(
                    "SELECT credential_id, tenant_id, label, revoked_at "
                    "FROM tenant_credentials WHERE token_digest=?",
                    (digest,),
                ).fetchone()
                if existing:
                    if existing[1] != tenant_id:
                        raise CredentialError("This API key is already assigned to a different tenant.")
                    if existing[3] is not None:
                        raise CredentialError("A revoked API key cannot be imported again.")
                    self._db.commit()
                    return {
                        "credential_id": existing[0], "tenant_id": existing[1],
                        "label": existing[2], "imported": False,
                    }
                credential_id = uuid.uuid4().hex
                self._db.execute(
                    "INSERT INTO tenant_credentials "
                    "(credential_id, token_digest, tenant_id, label) VALUES (?, ?, ?, ?)",
                    (credential_id, digest, tenant_id, label),
                )
                self._db.commit()
                return {
                    "credential_id": credential_id, "tenant_id": tenant_id,
                    "label": label, "imported": True,
                }
            except Exception:
                self._db.rollback()
                raise

    def authenticate(self, authorization: str) -> str | None:
        if not isinstance(authorization, str) or not authorization.startswith("Bearer "):
            return None
        token = authorization[7:]
        if len(token) < _MIN_TOKEN_LENGTH or token.strip() != token:
            return None
        digest = self._digest(token)
        with self._lock:
            row = self._db.execute(
                "SELECT tenant_id FROM tenant_credentials "
                "WHERE token_digest=? AND revoked_at IS NULL",
                (digest,),
            ).fetchone()
        if row is None:
            return None
        try:
            self._validate_tenant(str(row[0]))
        except CredentialError:
            return None
        return str(row[0])

    def revoke(self, credential_id: str) -> bool:
        if not isinstance(credential_id, str) or not re.fullmatch(r"[0-9a-f]{32}", credential_id):
            raise CredentialError("Credential ID is invalid.")
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                cursor = self._db.execute(
                    "UPDATE tenant_credentials SET revoked_at=CURRENT_TIMESTAMP "
                    "WHERE credential_id=? AND revoked_at IS NULL",
                    (credential_id,),
                )
                self._db.commit()
                return cursor.rowcount == 1
            except Exception:
                self._db.rollback()
                raise

    def list_credentials(self, tenant_id: str | None = None) -> list[dict[str, Any]]:
        query = (
            "SELECT credential_id, tenant_id, label, created_at, revoked_at "
            "FROM tenant_credentials"
        )
        params: tuple[str, ...] = ()
        if tenant_id is not None:
            self._validate_tenant(tenant_id)
            query += " WHERE tenant_id=?"
            params = (tenant_id,)
        query += " ORDER BY created_at, credential_id"
        with self._lock:
            rows = self._db.execute(query, params).fetchall()
        return [
            {"credential_id": row[0], "tenant_id": row[1], "label": row[2],
             "created_at": row[3], "revoked_at": row[4], "active": row[4] is None}
            for row in rows
        ]

    def record_usage(self, tenant_id: str, category: str) -> None:
        self._validate_tenant(tenant_id)
        if category not in {"inference", "tools", "rag", "skills"}:
            raise CredentialError("Usage category is invalid.")
        now = datetime.now(timezone.utc)
        day = now.date().isoformat()
        timestamp = now.isoformat(timespec="seconds")
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                self._db.execute(
                    """INSERT INTO tenant_usage_daily
                       (usage_date, tenant_id, category, request_count, last_request_at)
                       VALUES (?, ?, ?, 1, ?)
                       ON CONFLICT(usage_date, tenant_id, category) DO UPDATE SET
                       request_count=request_count + 1,
                       last_request_at=excluded.last_request_at""",
                    (day, tenant_id, category, timestamp),
                )
                retention_cutoff = (now.date() - timedelta(days=365)).isoformat()
                self._db.execute(
                    "DELETE FROM tenant_usage_daily WHERE usage_date < ?",
                    (retention_cutoff,),
                )
                self._db.commit()
            except Exception:
                self._db.rollback()
                raise

    def usage_summary(
        self,
        tenant_id: str | None = None,
        since: str | None = None,
        until: str | None = None,
    ) -> list[dict[str, Any]]:
        if tenant_id is not None:
            self._validate_tenant(tenant_id)
        for value in (since, until):
            if value is not None:
                try:
                    parsed = date.fromisoformat(value)
                except (TypeError, ValueError) as exc:
                    raise CredentialError("Usage dates must use YYYY-MM-DD format.") from exc
                if parsed.isoformat() != value:
                    raise CredentialError("Usage dates must use YYYY-MM-DD format.")
        if since and until and since > until:
            raise CredentialError("Usage start date cannot be after end date.")
        clauses: list[str] = []
        params: list[str] = []
        if tenant_id is not None:
            clauses.append("tenant_id=?")
            params.append(tenant_id)
        if since is not None:
            clauses.append("usage_date>=?")
            params.append(since)
        if until is not None:
            clauses.append("usage_date<=?")
            params.append(until)
        query = (
            "SELECT usage_date, tenant_id, category, request_count, last_request_at "
            "FROM tenant_usage_daily"
        )
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY usage_date, tenant_id, category"
        with self._lock:
            rows = self._db.execute(query, tuple(params)).fetchall()
        return [
            {"date": row[0], "tenant_id": row[1], "category": row[2],
             "request_count": int(row[3]), "last_request_at": row[4]}
            for row in rows
        ]

    def record_audit_event(
        self, tenant_id: str, category: str, method: str, status_code: int,
    ) -> None:
        self._validate_tenant(tenant_id)
        if category not in {"inference", "tools", "rag", "skills"}:
            raise CredentialError("Audit category is invalid.")
        if method not in {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}:
            raise CredentialError("Audit method is invalid.")
        if not isinstance(status_code, int) or not 100 <= status_code <= 599:
            raise CredentialError("Audit status code is invalid.")
        now = datetime.now(timezone.utc)
        timestamp = now.isoformat(timespec="seconds")
        cutoff = (now - timedelta(days=90)).isoformat(timespec="seconds")
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                self._db.execute(
                    """INSERT INTO tenant_audit_events
                       (occurred_at, tenant_id, category, method, status_code)
                       VALUES (?, ?, ?, ?, ?)""",
                    (timestamp, tenant_id, category, method, status_code),
                )
                self._db.execute(
                    "DELETE FROM tenant_audit_events WHERE occurred_at < ?",
                    (cutoff,),
                )
                self._db.execute(
                    """DELETE FROM tenant_audit_events
                       WHERE tenant_id=? AND event_id < COALESCE((
                           SELECT event_id FROM tenant_audit_events
                           WHERE tenant_id=?
                           ORDER BY event_id DESC
                           LIMIT 1 OFFSET ?
                       ), 0)""",
                    (tenant_id, tenant_id, _MAX_AUDIT_EVENTS_PER_TENANT - 1),
                )
                self._db.commit()
            except Exception:
                self._db.rollback()
                raise

    def list_audit_events(
        self,
        tenant_id: str | None = None,
        since: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        if tenant_id is not None:
            self._validate_tenant(tenant_id)
        if not isinstance(limit, int) or not 1 <= limit <= 1000:
            raise CredentialError("Audit limit must be between 1 and 1000.")
        if since is not None:
            try:
                parsed = date.fromisoformat(since)
            except (TypeError, ValueError) as exc:
                raise CredentialError("Audit date must use YYYY-MM-DD format.") from exc
            if parsed.isoformat() != since:
                raise CredentialError("Audit date must use YYYY-MM-DD format.")
        clauses: list[str] = []
        params: list[Any] = []
        if tenant_id is not None:
            clauses.append("tenant_id=?")
            params.append(tenant_id)
        if since is not None:
            clauses.append("occurred_at>=?")
            params.append(since + "T00:00:00")
        query = (
            "SELECT event_id, occurred_at, tenant_id, category, method, status_code "
            "FROM tenant_audit_events"
        )
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY event_id DESC LIMIT ?"
        params.append(limit)
        with self._lock:
            rows = self._db.execute(query, tuple(params)).fetchall()
        return [
            {"event_id": int(row[0]), "occurred_at": row[1], "tenant_id": row[2],
             "category": row[3], "method": row[4], "status_code": int(row[5])}
            for row in rows
        ]

    def close(self) -> None:
        with self._lock:
            self._db.close()
