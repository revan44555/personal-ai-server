"""Create consistent, permission-restricted SQLite backups using the online backup API."""
from __future__ import annotations

import argparse
from contextlib import closing
import os
import sqlite3
import stat
import sys
import tempfile
from pathlib import Path


class BackupError(ValueError):
    """Invalid SQLite backup or restore operation."""


def _regular_file(path: Path, description: str) -> None:
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError as exc:
        raise BackupError(f"{description} does not exist: {path}") from exc
    if not stat.S_ISREG(mode):
        raise BackupError(f"{description} must be a regular, non-symlink file: {path}")


def copy_sqlite_database(source: str | Path, destination: str | Path, *, replace: bool = False) -> None:
    """Copy a consistent SQLite snapshot, including committed WAL content."""
    src = Path(source).expanduser()
    dst = Path(destination).expanduser()
    if src.resolve() == dst.resolve():
        raise BackupError("Source and destination must be different files.")
    _regular_file(src, "SQLite source")
    dst.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if dst.is_symlink():
        raise BackupError("Destination must not be a symbolic link.")
    if dst.exists() and not replace:
        raise BackupError(f"Destination already exists: {dst}")
    if replace and any(Path(str(dst) + suffix).exists() for suffix in ("-wal", "-shm")):
        raise BackupError("Stop all users of the destination and remove stale WAL/SHM sidecars before replacing it.")

    fd, temp_name = tempfile.mkstemp(prefix=".sqlite-copy-", suffix=".tmp", dir=str(dst.parent))
    os.fchmod(fd, 0o600)
    os.close(fd)
    temp_path = Path(temp_name)
    try:
        source_uri = src.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(source_uri, uri=True, timeout=10)) as source_db:
            with closing(sqlite3.connect(temp_path, timeout=10)) as destination_db:
                source_db.backup(destination_db, pages=256, sleep=0.05)
                check = destination_db.execute("PRAGMA integrity_check").fetchone()
                if not check or check[0] != "ok":
                    raise BackupError("SQLite integrity check failed for the copied database.")
                destination_db.commit()
        os.chmod(temp_path, 0o600)
        if replace:
            os.replace(temp_path, dst)
        else:
            # Reserve the final path atomically, then publish by same-directory
            # rename. This avoids relying on hard-link support from mounted filesystems.
            flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
            if hasattr(os, "O_NOFOLLOW"):
                flags |= os.O_NOFOLLOW
            reserved_fd = os.open(dst, flags, 0o600)
            os.close(reserved_fd)
            try:
                os.replace(temp_path, dst)
            except Exception:
                try:
                    dst.unlink()
                except FileNotFoundError:
                    pass
                raise
        os.chmod(dst, 0o600)
    except Exception:
        try:
            temp_path.unlink()
        except FileNotFoundError:
            pass
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for command, help_text in (
        ("backup", "Create a consistent SQLite backup."),
        ("restore", "Restore a backup to a destination database."),
    ):
        command_parser = sub.add_parser(command, help=help_text)
        command_parser.add_argument("source", help="Source SQLite database or backup.")
        command_parser.add_argument("destination", help="Destination path.")
        command_parser.add_argument(
            "--replace", action="store_true",
            help="Replace an existing destination (stop its users and ensure no WAL/SHM sidecars remain).",
        )
    args = parser.parse_args(argv)
    try:
        copy_sqlite_database(args.source, args.destination, replace=args.replace)
    except (BackupError, OSError, sqlite3.Error) as exc:
        print(f"SQLite {args.command} failed: {exc}", file=sys.stderr)
        return 1
    print(f"SQLite {args.command} completed: {args.destination}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
