"""Tests for the shared MLBB SQLite schema."""
import os
import stat
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock
from pathlib import Path

from app import database


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_path = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp_dir.name) / "test.sqlite3"

    def tearDown(self):
        database.DATABASE_PATH = self.original_path
        self.temp_dir.cleanup()

    def test_initialize_database_creates_expected_tables(self):
        database.initialize_database()
        with database.get_connection() as connection:
            rows = connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        table_names = {row["name"] for row in rows}
        self.assertTrue({
            "groups",
            "group_settings",
            "user_warnings",
            "moderation_logs",
            "playback_sessions",
            "subscriptions",
        }.issubset(table_names))

    def test_initialize_database_migrates_existing_purchase_orders(self):
        with database.sqlite3.connect(str(database.DATABASE_PATH)) as connection:
            connection.execute(
                "CREATE TABLE groups (chat_id INTEGER PRIMARY KEY, title TEXT, "
                "added_at TEXT DEFAULT CURRENT_TIMESTAMP)"
            )
            connection.execute(
                "CREATE TABLE purchase_orders ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, customer_id INTEGER NOT NULL, "
                "chat_id INTEGER NOT NULL, plan_code TEXT NOT NULL, "
                "amount_minor INTEGER NOT NULL, currency TEXT NOT NULL, "
                "status TEXT NOT NULL DEFAULT 'pending_payment', reviewed_by INTEGER, "
                "reviewed_at TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP, "
                "updated_at TEXT DEFAULT CURRENT_TIMESTAMP, "
                "FOREIGN KEY (chat_id) REFERENCES groups(chat_id))"
            )
        database.initialize_database()
        with database.get_connection() as connection:
            columns = {
                row["name"] for row in connection.execute(
                    "PRAGMA table_info(purchase_orders)"
                ).fetchall()
            }
        self.assertIn("duration_days", columns)

    def test_initialize_database_is_safe_to_run_twice(self):
        database.initialize_database()
        database.initialize_database()
        with database.get_connection() as connection:
            count = connection.execute(
                "SELECT COUNT(*) AS count FROM sqlite_master "
                "WHERE type = 'table' AND name = 'groups'"
            ).fetchone()["count"]
        self.assertEqual(count, 1)

    def test_concurrent_database_initialization_is_serialized(self):
        # The three systemd processes can start together against one shared DB.
        # BEGIN IMMEDIATE plus SQLite's busy timeout must serialize schema setup.
        with ThreadPoolExecutor(max_workers=4) as executor:
            futures = [
                executor.submit(database.initialize_database)
                for _ in range(4)
            ]
            for future in futures:
                future.result(timeout=20)

        with database.get_connection() as connection:
            count = connection.execute(
                "SELECT COUNT(*) AS count FROM sqlite_master "
                "WHERE type = 'table' AND name = 'groups'"
            ).fetchone()["count"]
        self.assertEqual(count, 1)


    @unittest.skipUnless(os.name == "posix", "POSIX file permissions are required")
    def test_database_file_is_created_with_private_permissions(self):
        database.initialize_database()
        self.assertEqual(
            stat.S_IMODE(database.DATABASE_PATH.stat().st_mode), 0o600
        )

    @unittest.skipUnless(os.name == "posix", "POSIX file permissions are required")
    def test_existing_database_permissions_are_restricted(self):
        database.DATABASE_PATH.write_text("", encoding="utf-8")
        os.chmod(database.DATABASE_PATH, 0o644)
        with database.get_connection():
            pass
        self.assertEqual(
            stat.S_IMODE(database.DATABASE_PATH.stat().st_mode), 0o600
        )

    @unittest.skipUnless(
        os.name == "posix" and hasattr(os, "symlink"),
        "POSIX symlink support is required",
    )
    def test_database_path_rejects_symlinks(self):
        target = Path(self.temp_dir.name) / "target.sqlite3"
        target.write_text("", encoding="utf-8")
        os.chmod(target, 0o644)
        database.DATABASE_PATH.symlink_to(target)
        with self.assertRaises(OSError):
            with database.get_connection():
                pass
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o644 if os.name == "posix" else 0o666)

    def test_connection_is_closed_after_context_exit(self):
        connection = mock.MagicMock()
        connection.__enter__.return_value = connection
        with mock.patch.object(database.sqlite3, "connect", return_value=connection):
            with database.get_connection():
                pass
        connection.close.assert_called_once_with()

    def test_connection_is_closed_when_operation_raises(self):
        connection = mock.MagicMock()
        connection.__enter__.return_value = connection
        with mock.patch.object(database.sqlite3, "connect", return_value=connection):
            with self.assertRaises(RuntimeError):
                with database.get_connection():
                    raise RuntimeError("database operation failed")
        connection.close.assert_called_once_with()


    def test_initialize_database_creates_recent_message_indexes(self):
        database.initialize_database()
        with database.get_connection() as connection:
            rows = connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index'"
            ).fetchall()
        index_names = {row["name"] for row in rows}
        self.assertIn("idx_recent_messages_lookup", index_names)
        self.assertIn("idx_recent_messages_expiry", index_names)
        self.assertIn("idx_recent_messages_duplicate", index_names)


    def test_initialize_database_creates_playback_and_subscription_indexes(self):
        database.initialize_database()
        with database.get_connection() as connection:
            rows = connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index'"
            ).fetchall()
        index_names = {row["name"] for row in rows}
        self.assertIn("idx_playback_sessions_chat_updated", index_names)
        self.assertIn("idx_subscriptions_owner_status_expiry", index_names)

    def test_schema_initialization_rolls_back_all_ddl_on_failure(self):
        with self.assertRaises(database.sqlite3.OperationalError):
            with database.get_connection() as connection:
                database._execute_schema(
                    connection,
                    "CREATE TABLE should_rollback (id INTEGER);"
                    "CREATE TABLE should_also_rollback (id INTEGER);"
                    "THIS IS NOT VALID SQL;",
                )
        with database.get_connection() as connection:
            rows = connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND name IN ('should_rollback', 'should_also_rollback')"
            ).fetchall()
        self.assertEqual(rows, [])

    def test_connection_rolls_back_changes_when_operation_fails(self):
        database.initialize_database()
        with self.assertRaises(RuntimeError):
            with database.get_connection() as connection:
                connection.execute(
                    "INSERT INTO groups (chat_id, title) VALUES (?, ?)",
                    (123, "Temporary"),
                )
                raise RuntimeError("force rollback")
        with database.get_connection() as connection:
            row = connection.execute(
                "SELECT chat_id FROM groups WHERE chat_id = ?", (123,)
            ).fetchone()
        self.assertIsNone(row)

if __name__ == "__main__":
    unittest.main()
