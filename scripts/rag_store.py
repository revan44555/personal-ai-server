"""Local multilingual hybrid RAG store (SQLite FTS5 + E5 dense vectors)."""
from __future__ import annotations

import hashlib
import json
from contextlib import closing, contextmanager
import math
import os
import re
import sqlite3
import stat
import threading
import unicodedata
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MODEL_ID = "intfloat/multilingual-e5-small"
MODEL_REVISION = "4a4cddf9cf6d77a61cc1c73f824ec2127773db85"
MODEL_SHA256 = "ca456c06b3a9505ddfd9131408916dd79290368331e7d76bb621f1cba6bc8665"
TOKENIZER_SHA256 = "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39"
VECTOR_DIM = 384
MAX_DOCUMENT_CHARS = 250_000
MAX_DOCUMENTS = 200
MAX_CHUNKS_PER_DOCUMENT = 250
CHUNK_CHARS = 1200
CHUNK_OVERLAP = 160
_ALLOWED_SUFFIXES = {".txt", ".md", ".csv", ".pdf", ".docx", ".xlsx"}
_TOKEN_RE = re.compile(r"[\w]+", re.UNICODE)


class RAGError(ValueError):
    """Invalid document, query, or local retrieval data."""


def chunk_text(text: str, chunk_chars: int = CHUNK_CHARS,
               overlap: int = CHUNK_OVERLAP) -> list[str]:
    if not isinstance(text, str):
        raise RAGError("Document text must be a string.")
    if chunk_chars < 100 or overlap < 0 or overlap >= chunk_chars:
        raise ValueError("Invalid chunking parameters.")
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    normalized = normalized.strip()
    if not normalized:
        return []
    chunks: list[str] = []
    start = 0
    while start < len(normalized):
        end = min(len(normalized), start + chunk_chars)
        if end < len(normalized):
            boundary = max(
                normalized.rfind("\n\n", start, end),
                normalized.rfind("\n", start, end),
                normalized.rfind(". ", start, end),
                normalized.rfind(" ", start, end),
            )
            if boundary > start + chunk_chars // 2:
                end = boundary + (2 if normalized[boundary:boundary + 2] == ". " else 1)
        piece = normalized[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= len(normalized):
            break
        start = max(start + 1, end - overlap)
        if len(chunks) > MAX_CHUNKS_PER_DOCUMENT:
            raise RAGError("Document creates too many chunks.")
    return chunks


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(8 * 1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


class RAGStore:
    """SQLite document store with local E5 embeddings and reciprocal-rank fusion."""

    def __init__(self, db_path: str | Path, *, embedder: Any = None,
                 model_cache_dir: str | Path | None = None):
        self.db_path = Path(db_path)
        # Restrict newly created storage directories without changing
        # permissions on an existing caller-managed parent directory.
        self.db_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Pre-create the database securely: SQLite WAL/SHM sidecars inherit
        # the database file's permissions on POSIX systems.
        flags = os.O_CREAT | os.O_RDWR
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        fd = os.open(self.db_path, flags, 0o600)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise OSError("RAG database path must be a regular file.")
            os.fchmod(fd, 0o600)
        finally:
            os.close(fd)
        self.model_cache_dir = Path(
            model_cache_dir or os.environ.get(
                "RAG_MODEL_CACHE", str(self.db_path.parent / "embedding-models")
            )
        )
        self._embedder = embedder
        self._embed_lock = threading.RLock()
        self._backup_before_tenant_migration()
        self._initialize()

    def _backup_before_tenant_migration(self) -> None:
        """Create a verified online backup before applying the first tenant migration."""
        try:
            with closing(sqlite3.connect(self.db_path, timeout=10)) as connection:
                tables = {
                    row[0] for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    )
                }
                if "documents" not in tables:
                    return
                version = 0
                if "schema_migrations" in tables:
                    version = int(connection.execute(
                        "SELECT COALESCE(MAX(version), 0) FROM schema_migrations"
                    ).fetchone()[0])
                if version >= 1:
                    return
            from sqlite_backup import copy_sqlite_database

            timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            backup_path = self.db_path.with_name(
                self.db_path.name + f".pre-tenant-migration-{timestamp}-{uuid.uuid4().hex[:8]}.sqlite3"
            )
            copy_sqlite_database(self.db_path, backup_path)
        except Exception as exc:
            raise RuntimeError(
                "Could not create a verified RAG backup before tenant schema migration; "
                "the migration was not started."
            ) from exc

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path, timeout=20)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 20000")
        return connection

    @contextmanager
    def _connection(self):
        connection = self._connect()
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connection() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS documents (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    sha256 TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    tenant_id TEXT NOT NULL DEFAULT 'legacy'
                );
                CREATE TABLE IF NOT EXISTS chunks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                    chunk_index INTEGER NOT NULL,
                    text TEXT NOT NULL,
                    embedding BLOB NOT NULL,
                    UNIQUE(document_id, chunk_index)
                );
                CREATE INDEX IF NOT EXISTS idx_chunks_document
                    ON chunks(document_id, chunk_index);
                CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts
                    USING fts5(text, tokenize='unicode61');
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
            """)
            connection.execute("BEGIN IMMEDIATE")
            current_version = connection.execute(
                "SELECT COALESCE(MAX(version), 0) FROM schema_migrations"
            ).fetchone()[0]
            if current_version > 1:
                raise RAGError("RAG database schema is newer than this application supports.")
            columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(documents)")
            }
            if current_version >= 1 and "tenant_id" not in columns:
                raise RAGError("RAG schema migration ledger does not match the documents table.")
            if current_version < 1:
                if "tenant_id" not in columns:
                    connection.execute(
                        "ALTER TABLE documents ADD COLUMN tenant_id TEXT NOT NULL DEFAULT 'legacy'"
                    )
                connection.execute("""
                    CREATE UNIQUE INDEX IF NOT EXISTS idx_documents_tenant_sha
                        ON documents(tenant_id, sha256)
                """)
                connection.execute("""
                    CREATE INDEX IF NOT EXISTS idx_documents_tenant_created
                        ON documents(tenant_id, created_at DESC)
                """)
                connection.execute(
                    "INSERT INTO schema_migrations(version) VALUES(1)"
                )

    @staticmethod
    def _tenant_id(tenant_id: str) -> str:
        if (not isinstance(tenant_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", tenant_id)):
            raise RAGError("Tenant identity is invalid.")
        return tenant_id

    def _get_embedder(self):
        with self._embed_lock:
            if self._embedder is not None:
                return self._embedder
            try:
                from fastembed import TextEmbedding
                from fastembed.common.model_description import ModelSource, PoolingType
                from huggingface_hub import snapshot_download
            except ImportError as exc:
                raise RuntimeError(
                    "RAG dependencies are missing; install requirements.txt."
                ) from exc

            self.model_cache_dir.mkdir(parents=True, exist_ok=True)
            snapshot = (
                self.model_cache_dir
                / "models--intfloat--multilingual-e5-small"
                / "snapshots"
                / MODEL_REVISION
            )
            required = [
                snapshot / "config.json",
                snapshot / "tokenizer.json",
                snapshot / "tokenizer_config.json",
                snapshot / "special_tokens_map.json",
                snapshot / "onnx" / "model.onnx",
            ]
            if not all(path.is_file() for path in required):
                try:
                    snapshot = Path(snapshot_download(
                        repo_id=MODEL_ID,
                        revision=MODEL_REVISION,
                        cache_dir=str(self.model_cache_dir),
                        allow_patterns=[
                            "config.json", "tokenizer.json", "tokenizer_config.json",
                            "special_tokens_map.json", "onnx/model.onnx",
                        ],
                    ))
                except Exception as exc:
                    raise RuntimeError(
                        f"Could not download the pinned embedding model ({type(exc).__name__})."
                    ) from exc
                required = [
                    snapshot / "config.json",
                    snapshot / "tokenizer.json",
                    snapshot / "tokenizer_config.json",
                    snapshot / "special_tokens_map.json",
                    snapshot / "onnx" / "model.onnx",
                ]
            if not all(path.is_file() for path in required):
                raise RuntimeError("Embedding model snapshot is incomplete.")
            if _sha256_file(snapshot / "onnx" / "model.onnx") != MODEL_SHA256:
                raise RuntimeError("Embedding ONNX model SHA-256 verification failed.")
            if _sha256_file(snapshot / "tokenizer.json") != TOKENIZER_SHA256:
                raise RuntimeError("Embedding tokenizer SHA-256 verification failed.")

            if not any(
                item.get("model") == MODEL_ID
                for item in TextEmbedding.list_supported_models()
            ):
                TextEmbedding.add_custom_model(
                    model=MODEL_ID,
                    pooling=PoolingType.MEAN,
                    normalization=True,
                    sources=ModelSource(hf=MODEL_ID),
                    dim=VECTOR_DIM,
                    model_file="onnx/model.onnx",
                    description="Pinned multilingual E5-small ONNX model for local RAG.",
                    license="mit",
                )
            try:
                self._embedder = TextEmbedding(
                    model_name=MODEL_ID,
                    cache_dir=str(self.model_cache_dir),
                    specific_model_path=str(snapshot),
                    threads=2,
                    cuda=False,
                )
            except Exception as exc:
                raise RuntimeError(
                    f"Could not initialize the embedding runtime ({type(exc).__name__})."
                ) from exc
            return self._embedder

    def _embed(self, texts: list[str], *, query: bool = False):
        if not texts:
            return []
        embedder = self._get_embedder()
        prefix = "query: " if query else "passage: "
        prepared = [prefix + text for text in texts]
        with self._embed_lock:
            vectors = list(embedder.embed(prepared, batch_size=8))
        try:
            import numpy as np
        except ImportError as exc:
            raise RuntimeError("NumPy is required for vector retrieval.") from exc
        normalized = []
        for vector in vectors:
            array = np.asarray(vector, dtype=np.float32).reshape(-1)
            if array.shape != (VECTOR_DIM,) or not np.isfinite(array).all():
                raise RAGError("Embedding model returned an invalid vector.")
            norm = float(np.linalg.norm(array))
            if not math.isfinite(norm) or norm <= 0:
                raise RAGError("Embedding model returned a zero-length vector.")
            normalized.append((array / norm).astype(np.float32))
        return normalized

    @staticmethod
    def _safe_name(name: str) -> str:
        if not isinstance(name, str):
            raise RAGError("Document name must be a string.")
        name = name.replace("\\", "/").split("/")[-1].strip()
        if not name or len(name) > 180 or any(ord(char) < 32 for char in name):
            raise RAGError("Document name is invalid.")
        if Path(name).suffix.lower() not in _ALLOWED_SUFFIXES:
            raise RAGError("Supported documents: .txt, .md, .csv, .pdf, .docx and .xlsx.")
        return name

    def add_document(self, name: str, text: str, *, tenant_id: str = "legacy") -> dict:
        tenant_id = self._tenant_id(tenant_id)
        name = self._safe_name(name)
        if not isinstance(text, str) or not text.strip():
            raise RAGError("Document text cannot be empty.")
        if len(text) > MAX_DOCUMENT_CHARS:
            raise RAGError("Document exceeds the 250,000-character limit.")
        normalized = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "").strip()
        digest = hashlib.sha256((tenant_id + "\0" + normalized).encode("utf-8")).hexdigest()
        chunks = chunk_text(normalized)
        if not chunks:
            raise RAGError("Document has no searchable text.")
        if len(chunks) > MAX_CHUNKS_PER_DOCUMENT:
            raise RAGError("Document creates too many chunks.")
        with self._connection() as connection:
            existing = connection.execute(
                "SELECT id FROM documents WHERE tenant_id = ? AND sha256 = ?", (tenant_id, digest)
            ).fetchone()
            if existing:
                count = connection.execute(
                    "SELECT COUNT(*) FROM chunks WHERE document_id = ?", (existing["id"],)
                ).fetchone()[0]
                return {"document_id": existing["id"], "name": name,
                        "chunks": count, "duplicate": True}
            count = connection.execute("SELECT COUNT(*) FROM documents WHERE tenant_id = ?", (tenant_id,)).fetchone()[0]
            if count >= MAX_DOCUMENTS:
                raise RAGError(f"Knowledge base limit is {MAX_DOCUMENTS} documents.")
        vectors = self._embed(chunks)
        document_id = uuid.uuid4().hex
        created_at = datetime.now(timezone.utc).isoformat()
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT id FROM documents WHERE tenant_id = ? AND sha256 = ?", (tenant_id, digest)
            ).fetchone()
            if existing:
                count = connection.execute(
                    "SELECT COUNT(*) FROM chunks WHERE document_id = ?", (existing["id"],)
                ).fetchone()[0]
                return {"document_id": existing["id"], "name": name,
                        "chunks": count, "duplicate": True}
            count = connection.execute("SELECT COUNT(*) FROM documents WHERE tenant_id = ?", (tenant_id,)).fetchone()[0]
            if count >= MAX_DOCUMENTS:
                raise RAGError(f"Knowledge base limit is {MAX_DOCUMENTS} documents.")
            connection.execute(
                "INSERT INTO documents(id, name, sha256, created_at, tenant_id) VALUES(?,?,?,?,?)",
                (document_id, name, digest, created_at, tenant_id),
            )
            for index, (chunk, vector) in enumerate(zip(chunks, vectors)):
                cursor = connection.execute(
                    "INSERT INTO chunks(document_id, chunk_index, text, embedding) VALUES(?,?,?,?)",
                    (document_id, index, chunk, vector.tobytes()),
                )
                connection.execute(
                    "INSERT INTO chunks_fts(rowid, text) VALUES(?,?)",
                    (cursor.lastrowid, chunk),
                )
        return {"document_id": document_id, "name": name,
                "chunks": len(chunks), "duplicate": False}

    def list_documents(self, *, tenant_id: str = "legacy") -> list[dict]:
        tenant_id = self._tenant_id(tenant_id)
        with self._connection() as connection:
            rows = connection.execute("""
                SELECT d.id, d.name, d.created_at, COUNT(c.id) AS chunks
                FROM documents d LEFT JOIN chunks c ON c.document_id = d.id
                WHERE d.tenant_id = ?
                GROUP BY d.id ORDER BY d.created_at DESC
            """, (tenant_id,)).fetchall()
        return [dict(row) for row in rows]

    def delete_document(self, document_id: str, *, tenant_id: str = "legacy") -> bool:
        tenant_id = self._tenant_id(tenant_id)
        if not isinstance(document_id, str) or not re.fullmatch(r"[0-9a-f]{32}", document_id):
            raise RAGError("Document id is invalid.")
        with self._connection() as connection:
            ids = connection.execute(
                "SELECT c.id FROM chunks c JOIN documents d ON d.id = c.document_id WHERE c.document_id = ? AND d.tenant_id = ?",
                (document_id, tenant_id)
            ).fetchall()
            if not ids:
                connection.execute("DELETE FROM documents WHERE id = ? AND tenant_id = ?", (document_id, tenant_id))
                return False
            for row in ids:
                connection.execute("DELETE FROM chunks_fts WHERE rowid = ?", (row["id"],))
            connection.execute("DELETE FROM documents WHERE id = ? AND tenant_id = ?", (document_id, tenant_id))
        return True

    def search(self, query: str, limit: int = 5, *, tenant_id: str = "legacy") -> list[dict]:
        tenant_id = self._tenant_id(tenant_id)
        if not isinstance(query, str) or not query.strip() or len(query) > 2000:
            raise RAGError("Search query must contain 1 to 2,000 characters.")
        query = unicodedata.normalize("NFC", query.strip())
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 8:
            raise RAGError("Search limit must be between 1 and 8.")
        with self._connection() as connection:
            rows = connection.execute("""
                SELECT c.id, c.document_id, c.chunk_index, c.text, c.embedding,
                       d.name
                FROM chunks c JOIN documents d ON d.id = c.document_id
                WHERE d.tenant_id = ?
            """, (tenant_id,)).fetchall()
            if not rows:
                return []
        query_vector = self._embed([query], query=True)[0]
        try:
            import numpy as np
        except ImportError as exc:
            raise RuntimeError("NumPy is required for vector retrieval.") from exc
        matrix = np.vstack([
            np.frombuffer(row["embedding"], dtype=np.float32) for row in rows
        ])
        scores = matrix @ query_vector
        vector_order = np.argsort(scores)[::-1][:max(limit * 4, 12)]
        vector_ranks = {int(index): rank for rank, index in enumerate(vector_order, 1)}

        tokens = _TOKEN_RE.findall(query)[:20]
        lexical_ranks: dict[int, int] = {}
        if tokens:
            match_query = " OR ".join('"' + token.replace('"', '""') + '"' for token in tokens)
            try:
                with self._connection() as connection:
                    lexical = connection.execute("""
                        SELECT f.rowid FROM chunks_fts f
                        JOIN chunks c ON c.id = f.rowid
                        JOIN documents d ON d.id = c.document_id
                        WHERE chunks_fts MATCH ? AND d.tenant_id = ?
                        ORDER BY bm25(chunks_fts) LIMIT ?
                    """, (match_query, tenant_id, max(limit * 4, 12))).fetchall()
                lexical_ranks = {int(row["rowid"]): rank
                                 for rank, row in enumerate(lexical, 1)}
            except sqlite3.OperationalError:
                lexical_ranks = {}

        fused = []
        for index, row in enumerate(rows):
            vector_rank = vector_ranks.get(index)
            lexical_rank = lexical_ranks.get(int(row["id"]))
            if vector_rank is None and lexical_rank is None:
                continue
            score = (
                (1.0 / (60 + vector_rank) if vector_rank else 0.0)
                + (1.0 / (60 + lexical_rank) if lexical_rank else 0.0)
            )
            fused.append((score, float(scores[index]), row))
        fused.sort(key=lambda item: item[0], reverse=True)
        return [
            {
                "document_id": item[2]["document_id"],
                "name": item[2]["name"],
                "chunk_index": item[2]["chunk_index"],
                "text": item[2]["text"],
                "score": round(item[0], 6),
                "vector_similarity": round(item[1], 4),
            }
            for item in fused[:limit]
        ]
