"""Tests for MLBB GUARD persistent settings and warning storage."""
import tempfile
import unittest
from pathlib import Path

from app import database
from app import guard_storage


class GuardStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_path = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp_dir.name) / "guard.sqlite3"
        database.initialize_database()

    def tearDown(self):
        database.DATABASE_PATH = self.original_path
        self.temp_dir.cleanup()

    def test_group_settings_are_independent(self):
        guard_storage.ensure_group(100, "Group A")
        guard_storage.ensure_group(200, "Group B")
        guard_storage.set_setting(100, "antilink_enabled", "1")
        self.assertEqual(guard_storage.get_setting(100, "antilink_enabled"), "1")
        self.assertEqual(guard_storage.get_setting(200, "antilink_enabled"), "0")

    def test_warning_count_is_scoped_to_group_and_user(self):
        guard_storage.ensure_group(100, "Group A")
        guard_storage.add_warning(100, 55, 9, "test reason")
        guard_storage.add_warning(100, 55, 9, "another reason")
        self.assertEqual(guard_storage.count_warnings(100, 55), 2)
        self.assertEqual(guard_storage.count_warnings(200, 55), 0)


if __name__ == "__main__":
    unittest.main()
