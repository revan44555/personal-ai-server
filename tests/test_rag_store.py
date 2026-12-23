import hashlib
import re
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from rag_store import RAGError, RAGStore, chunk_text


class HashEmbedder:
    def embed(self, texts, batch_size=8):
        for text in texts:
            vector = np.zeros(384, dtype=np.float32)
            for token in re.findall(r"[\w]+", text.lower(), re.UNICODE):
                if token in {"query", "passage"}:
                    continue
                index = int.from_bytes(hashlib.sha256(token.encode()).digest()[:4], "big") % 384
                vector[index] += 1.0
            norm = np.linalg.norm(vector)
            if norm:
                vector /= norm
            yield vector


class ChunkingTests(unittest.TestCase):
    def test_chunks_respect_limit_and_overlap(self):
        text = ("Bu sənəd Azərbaycan haqqında məlumat verir. " * 100)
        chunks = chunk_text(text, chunk_chars=300, overlap=40)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(chunk) <= 300 for chunk in chunks))
        self.assertTrue(any(
            set(chunks[index].split()) & set(chunks[index + 1].split())
            for index in range(len(chunks) - 1)
        ))

    def test_empty_text_returns_no_chunks(self):
        self.assertEqual(chunk_text(" \n "), [])


class RAGStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = RAGStore(
            Path(self.temp.name) / "knowledge.sqlite3",
            embedder=HashEmbedder(),
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_existing_parent_directory_permissions_are_preserved(self):
        import os
        import stat

        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory) / "shared"
            parent.mkdir()
            os.chmod(parent, 0o755)
            store = RAGStore(parent / "knowledge.sqlite3", embedder=HashEmbedder())
            self.assertEqual(stat.S_IMODE(parent.stat().st_mode), 0o755)
            self.assertEqual(
                stat.S_IMODE((parent / "knowledge.sqlite3").stat().st_mode),
                0o600,
            )

    def test_database_and_wal_sidecars_use_private_permissions(self):
        import os
        import stat

        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory) / "shared"
            parent.mkdir()
            os.chmod(parent, 0o755)
            database = parent / "knowledge.sqlite3"
            store = RAGStore(database, embedder=HashEmbedder())
            connection = store._connect()
            try:
                connection.execute(
                    "INSERT INTO documents(id, name, sha256, created_at) VALUES(?,?,?,?)",
                    ("a" * 32, "private.txt", "b" * 64, "2026-01-01T00:00:00+00:00"),
                )
                connection.commit()
                self.assertEqual(stat.S_IMODE(database.stat().st_mode), 0o600)
                for suffix in ("-wal", "-shm"):
                    sidecar = Path(str(database) + suffix)
                    self.assertTrue(sidecar.exists(), suffix)
                    self.assertEqual(stat.S_IMODE(sidecar.stat().st_mode), 0o600)
                self.assertEqual(stat.S_IMODE(parent.stat().st_mode), 0o755)
            finally:
                connection.close()

    def test_ingest_hybrid_search_and_source_metadata(self):
        doc = self.store.add_document(
            "baku.md",
            "Bakı Azərbaycanın paytaxtıdır. Xəzər dənizi Bakı şəhərinin şərqində yerləşir.",
        )
        self.assertEqual(doc["chunks"], 1)
        self.assertFalse(doc["duplicate"])
        self.store.add_document("science.txt", "Fotosintez bitkilərin enerji istehsalı prosesidir.")
        results = self.store.search("Azərbaycanın paytaxtı Bakı", limit=3)
        self.assertTrue(results)
        self.assertEqual(results[0]["name"], "baku.md")
        self.assertIn("paytaxt", results[0]["text"])
        self.assertIn("vector_similarity", results[0])
        self.assertIn("document_id", results[0])

    def test_duplicate_document_is_not_indexed_twice(self):
        first = self.store.add_document("one.txt", "Eyni mətn.")
        second = self.store.add_document("renamed.md", "Eyni mətn.")
        self.assertEqual(first["document_id"], second["document_id"])
        self.assertTrue(second["duplicate"])
        self.assertEqual(len(self.store.list_documents()), 1)

    def test_delete_removes_document_from_vector_and_fts_search(self):
        doc = self.store.add_document("baku.txt", "Bakı Azərbaycan paytaxtıdır.")
        self.assertTrue(self.store.delete_document(doc["document_id"]))
        self.assertEqual(self.store.search("Bakı Azərbaycan"), [])
        self.assertEqual(self.store.list_documents(), [])

    def test_rejects_unsupported_extensions_and_invalid_queries(self):
        with self.assertRaises(RAGError):
            self.store.add_document("image.png", "not an image")
        with self.assertRaises(RAGError):
            self.store.search(" ")
        with self.assertRaises(RAGError):
            self.store.search("Bakı", limit=99)

    def test_fastembed_custom_model_registration_api(self):
        from fastembed import TextEmbedding
        from fastembed.common.model_description import ModelSource, PoolingType

        model_name = "local-rag-tests/multilingual-fixture"
        if not any(item.get("model") == model_name for item in TextEmbedding.list_supported_models()):
            TextEmbedding.add_custom_model(
                model=model_name,
                pooling=PoolingType.MEAN,
                normalization=True,
                sources=ModelSource(hf=model_name),
                dim=384,
                model_file="onnx/model.onnx",
            )
        self.assertTrue(any(
            item.get("model") == model_name for item in TextEmbedding.list_supported_models()
        ))

    def test_tenant_documents_are_isolated_for_list_search_delete_and_deduplication(self):
        alpha = self.store.add_document(
            "alpha-only.txt", "Alpha tenant private project note.",
            tenant_id="alpha",
        )
        beta = self.store.add_document(
            "beta-only.txt", "Alpha tenant private project note.",
            tenant_id="beta",
        )
        self.assertNotEqual(alpha["document_id"], beta["document_id"])
        self.assertEqual(
            [item["name"] for item in self.store.list_documents(tenant_id="alpha")],
            ["alpha-only.txt"],
        )
        self.assertEqual(
            [item["name"] for item in self.store.list_documents(tenant_id="beta")],
            ["beta-only.txt"],
        )
        beta_results = self.store.search("Alpha tenant private project note", tenant_id="beta")
        alpha_results = self.store.search("Beta tenant private project note", tenant_id="alpha")
        self.assertTrue(all(item["document_id"] != alpha["document_id"] for item in beta_results))
        self.assertTrue(all(item["document_id"] != beta["document_id"] for item in alpha_results))
        self.assertTrue(all(item["name"] == "beta-only.txt" for item in beta_results))
        self.assertTrue(all(item["name"] == "alpha-only.txt" for item in alpha_results))
        self.assertFalse(self.store.delete_document(beta["document_id"], tenant_id="alpha"))
        self.assertEqual(len(self.store.list_documents(tenant_id="beta")), 1)
        duplicate = self.store.add_document(
            "renamed.md", "Alpha tenant private project note.",
            tenant_id="alpha",
        )
        self.assertTrue(duplicate["duplicate"])
        self.assertEqual(duplicate["document_id"], alpha["document_id"])

    def test_existing_pre_tenant_database_migrates_rows_to_legacy(self):
        import sqlite3

        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "old.sqlite3"
            connection = sqlite3.connect(database)
            connection.executescript("""
                CREATE TABLE documents (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    sha256 TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE chunks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                    chunk_index INTEGER NOT NULL,
                    text TEXT NOT NULL,
                    embedding BLOB NOT NULL,
                    UNIQUE(document_id, chunk_index)
                );
                CREATE VIRTUAL TABLE chunks_fts USING fts5(text, tokenize='unicode61');
            """)
            connection.execute(
                "INSERT INTO documents(id, name, sha256, created_at) VALUES(?,?,?,?)",
                ("c" * 32, "old.txt", "d" * 64, "2026-01-01T00:00:00+00:00"),
            )
            connection.commit()
            connection.close()

            migrated = RAGStore(database, embedder=HashEmbedder())
            backups = list(Path(directory).glob(
                "old.sqlite3.pre-tenant-migration-*.sqlite3"
            ))
            self.assertEqual(len(backups), 1)
            self.assertEqual(
                stat.S_IMODE(backups[0].stat().st_mode), 0o600,
            )
            with sqlite3.connect(backups[0]) as backup:
                self.assertEqual(
                    backup.execute("SELECT COUNT(*) FROM documents").fetchone()[0], 1,
                )
                self.assertNotIn(
                    "tenant_id",
                    {row[1] for row in backup.execute("PRAGMA table_info(documents)")},
                )
            self.assertEqual(migrated.list_documents()[0]["id"], "c" * 32)
            self.assertEqual(migrated.list_documents(tenant_id="new-tenant"), [])
            with migrated._connection() as connection:
                self.assertEqual(
                    connection.execute(
                        "SELECT MAX(version) FROM schema_migrations"
                    ).fetchone()[0],
                    1,
                )

    def test_failed_pre_migration_backup_aborts_schema_changes(self):
        import sqlite3

        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "old-no-backup.sqlite3"
            with sqlite3.connect(database) as connection:
                connection.executescript("""
                    CREATE TABLE documents (
                        id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        sha256 TEXT NOT NULL UNIQUE,
                        created_at TEXT NOT NULL
                    );
                """)
                connection.execute(
                    "INSERT INTO documents(id,name,sha256,created_at) VALUES(?,?,?,?)",
                    ("e" * 32, "old.txt", "f" * 64, "2026-01-01T00:00:00+00:00"),
                )
            with patch("sqlite_backup.copy_sqlite_database", side_effect=OSError("disk full")):
                with self.assertRaisesRegex(RuntimeError, "backup before tenant schema migration"):
                    RAGStore(database, embedder=HashEmbedder())
            with sqlite3.connect(database) as connection:
                columns = {
                    row[1] for row in connection.execute("PRAGMA table_info(documents)")
                }
                self.assertNotIn("tenant_id", columns)
                self.assertEqual(
                    connection.execute("SELECT COUNT(*) FROM documents").fetchone()[0], 1,
                )
                self.assertIsNone(
                    connection.execute(
                        "SELECT name FROM sqlite_master WHERE name='schema_migrations'"
                    ).fetchone()
                )

    def test_rag_store_rejects_a_newer_unknown_schema_version(self):
        import sqlite3

        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "future.sqlite3"
            store = RAGStore(database, embedder=HashEmbedder())
            with store._connection() as connection:
                connection.execute("INSERT INTO schema_migrations(version) VALUES(2)")
            with self.assertRaisesRegex(RAGError, "newer than this application"):
                RAGStore(database, embedder=HashEmbedder())

    def test_legacy_documents_remain_in_legacy_tenant(self):
        legacy = self.store.add_document("legacy.txt", "Old shared corpus record.")
        self.assertEqual(len(self.store.list_documents()), 1)
        self.assertEqual(self.store.list_documents(tenant_id="new-tenant"), [])
        self.assertEqual(self.store.search("Old shared", tenant_id="new-tenant"), [])
        self.assertEqual(self.store.list_documents(tenant_id="legacy")[0]["id"], legacy["document_id"])

    def test_rejects_oversized_document(self):
        with self.assertRaises(RAGError):
            self.store.add_document("large.txt", "x" * 250_001)


if __name__ == "__main__":
    unittest.main()
