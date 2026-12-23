import os
import sqlite3
import stat
import tempfile
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from sqlite_backup import BackupError, copy_sqlite_database


class SQLiteBackupTests(unittest.TestCase):
    def test_backup_includes_committed_wal_data_and_restore_verifies(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.sqlite3"
            backup = root / "backups" / "source.backup.sqlite3"
            restored = root / "restored.sqlite3"
            connection = sqlite3.connect(source)
            try:
                connection.execute("PRAGMA journal_mode=WAL")
                connection.execute("CREATE TABLE records (value TEXT NOT NULL)")
                connection.execute("INSERT INTO records VALUES ('committed-in-wal')")
                connection.commit()

                copy_sqlite_database(source, backup)
                self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o600)
                with sqlite3.connect(backup) as check:
                    self.assertEqual(
                        check.execute("SELECT value FROM records").fetchone()[0],
                        "committed-in-wal",
                    )
                copy_sqlite_database(backup, restored)
                with sqlite3.connect(restored) as check:
                    self.assertEqual(
                        check.execute("PRAGMA integrity_check").fetchone()[0], "ok"
                    )
                    self.assertEqual(
                        check.execute("SELECT value FROM records").fetchone()[0],
                        "committed-in-wal",
                    )
            finally:
                connection.close()

    def test_backup_refuses_overwrite_and_source_symlinks(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.sqlite3"
            destination = root / "backup.sqlite3"
            with sqlite3.connect(source) as connection:
                connection.execute("CREATE TABLE t (id INTEGER)")
            copy_sqlite_database(source, destination)
            with self.assertRaises(BackupError):
                copy_sqlite_database(source, destination)
            alias = root / "alias.sqlite3"
            alias.symlink_to(source)
            with self.assertRaises(BackupError):
                copy_sqlite_database(alias, root / "other.sqlite3")

    def test_restore_replaces_existing_database_when_safe(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "backup.sqlite3"
            destination = root / "live.sqlite3"
            with sqlite3.connect(source) as connection:
                connection.execute("CREATE TABLE restored_data (value TEXT)")
                connection.execute("INSERT INTO restored_data VALUES ('from-backup')")
            with sqlite3.connect(destination) as connection:
                connection.execute("CREATE TABLE old_data (value TEXT)")
            copy_sqlite_database(source, destination, replace=True)
            with sqlite3.connect(destination) as connection:
                self.assertEqual(
                    connection.execute("SELECT value FROM restored_data").fetchone()[0],
                    "from-backup",
                )
                self.assertIsNone(
                    connection.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name='old_data'"
                    ).fetchone()
                )

    def test_restore_refuses_to_replace_database_with_wal_sidecars(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.sqlite3"
            destination = root / "destination.sqlite3"
            with sqlite3.connect(source) as connection:
                connection.execute("CREATE TABLE t (id INTEGER)")
            with sqlite3.connect(destination) as connection:
                connection.execute("CREATE TABLE old_data (id INTEGER)")
            Path(str(destination) + "-wal").write_bytes(b"")
            with self.assertRaises(BackupError):
                copy_sqlite_database(source, destination, replace=True)

    def test_backup_rejects_same_source_and_destination(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.sqlite3"
            with sqlite3.connect(source):
                pass
            with self.assertRaises(BackupError):
                copy_sqlite_database(source, source)


if __name__ == "__main__":
    unittest.main()
