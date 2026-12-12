"""Tests for consistent, atomic SQLite database backups."""
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from scripts.backup_database import backup_database


class DatabaseBackupTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.source = self.root / "source.sqlite3"
        self.destination = self.root / "backups" / "snapshot.sqlite3"
        with sqlite3.connect(str(self.source)) as connection:
            connection.execute(
                "CREATE TABLE records (id INTEGER PRIMARY KEY, value TEXT NOT NULL)"
            )
            connection.execute("INSERT INTO records(value) VALUES ('committed')")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_backup_is_verified_private_and_restorable(self):
        result = backup_database(self.source, self.destination)
        self.assertEqual(result, self.destination)
        self.assertTrue(self.destination.is_file())
        if os.name == "posix":
            import stat
            self.assertEqual(stat.S_IMODE(self.destination.stat().st_mode), 0o600)
        with sqlite3.connect(str(self.destination)) as restored:
            self.assertEqual(
                restored.execute("PRAGMA integrity_check").fetchone()[0], "ok"
            )
            self.assertEqual(
                restored.execute("SELECT value FROM records").fetchall(),
                [("committed",)],
            )

    def test_online_backup_includes_committed_wal_and_excludes_uncommitted_rows(self):
        with sqlite3.connect(str(self.source)) as setup:
            mode = setup.execute("PRAGMA journal_mode=WAL").fetchone()[0]
            self.assertEqual(mode.lower(), "wal")
            setup.execute("INSERT INTO records(value) VALUES ('wal-committed')")

        writer = sqlite3.connect(str(self.source), timeout=2)
        try:
            writer.execute("BEGIN IMMEDIATE")
            writer.execute("INSERT INTO records(value) VALUES ('not-committed')")
            backup_database(self.source, self.destination)
        finally:
            writer.rollback()
            writer.close()

        with sqlite3.connect(str(self.destination)) as restored:
            values = [row[0] for row in restored.execute(
                "SELECT value FROM records ORDER BY id"
            )]
        self.assertEqual(values, ["committed", "wal-committed"])

    def test_failed_backup_does_not_publish_partial_destination(self):
        self.source.write_bytes(b"not a sqlite database")
        with self.assertRaises(sqlite3.DatabaseError):
            backup_database(self.source, self.destination)
        self.assertFalse(self.destination.exists())
        self.assertEqual(list(self.destination.parent.glob(".mlbb-backup-*.tmp")), [])

    def test_source_and_destination_must_be_distinct(self):
        with self.assertRaises(ValueError):
            backup_database(self.source, self.source)

    @unittest.skipUnless(os.name == "posix" and hasattr(os, "symlink"),
                         "POSIX symlink support is required")
    def test_symlinked_destination_is_rejected(self):
        target = self.root / "target.sqlite3"
        target.write_text("keep", encoding="utf-8")
        self.destination.parent.mkdir(parents=True)
        self.destination.symlink_to(target)
        with self.assertRaises(ValueError):
            backup_database(self.source, self.destination)
        self.assertEqual(target.read_text(encoding="utf-8"), "keep")


if __name__ == "__main__":
    unittest.main()
