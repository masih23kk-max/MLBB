"""Create a consistent, verified SQLite backup using SQLite's online backup API.

The backup API includes committed WAL contents in one consistent snapshot; it
does not copy a live database file byte-for-byte. The destination is published
atomically only after integrity and foreign-key checks pass.
"""
import argparse
import os
import sqlite3
import stat
import tempfile
from pathlib import Path

from app.config import DATABASE_PATH


def backup_database(source_path, destination_path):
    """Create a private, verified, atomically-published SQLite backup."""
    source = Path(source_path)
    destination = Path(destination_path)

    if source.is_symlink():
        raise ValueError("Refusing to back up a symlinked database")
    if not source.is_file():
        raise FileNotFoundError("Source database does not exist or is not a regular file")
    if source.resolve() == destination.resolve():
        raise ValueError("Backup destination must differ from the source database")

    parent = destination.parent
    parent.mkdir(parents=True, exist_ok=True)
    if destination.is_symlink():
        raise ValueError("Refusing to replace a symlinked backup destination")

    descriptor, temporary_name = tempfile.mkstemp(
        prefix=".mlbb-backup-", suffix=".tmp", dir=str(parent)
    )
    os.fchmod(descriptor, 0o600) if os.name == "posix" else None
    os.close(descriptor)
    temporary = Path(temporary_name)

    source_connection = None
    backup_connection = None
    try:
        source_connection = sqlite3.connect(str(source), timeout=30)
        backup_connection = sqlite3.connect(str(temporary), timeout=30)
        source_connection.backup(backup_connection, pages=256, sleep=0.05)

        integrity = backup_connection.execute("PRAGMA integrity_check").fetchone()
        if integrity is None or integrity[0] != "ok":
            raise RuntimeError("SQLite backup failed integrity_check")
        foreign_key_errors = backup_connection.execute(
            "PRAGMA foreign_key_check"
        ).fetchall()
        if foreign_key_errors:
            raise RuntimeError("SQLite backup contains foreign-key violations")
        backup_connection.close()
        backup_connection = None
        source_connection.close()
        source_connection = None

        # Flush backup bytes before the atomic rename publishes the final file.
        with temporary.open("rb") as backup_file:
            os.fsync(backup_file.fileno())
        os.replace(str(temporary), str(destination))

        if os.name == "posix":
            directory_fd = os.open(str(parent), os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        return destination
    finally:
        if backup_connection is not None:
            backup_connection.close()
        if source_connection is not None:
            source_connection.close()
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def main():
    parser = argparse.ArgumentParser(
        description="Create a consistent, verified MLBB SQLite backup."
    )
    parser.add_argument(
        "--source", default=str(DATABASE_PATH),
        help="SQLite database path (default: configured DATABASE_PATH)",
    )
    parser.add_argument(
        "--destination", required=True,
        help="Backup file path; parent directory is created if needed",
    )
    args = parser.parse_args()
    result = backup_database(args.source, args.destination)
    print("Verified SQLite backup created: {}".format(result))


if __name__ == "__main__":
    main()
