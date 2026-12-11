"""Tests for group-scoped mute permission snapshots."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app import database, guard_storage


class MutePermissionStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "guard.sqlite3"
        self.path_patch = mock.patch.object(database, "DATABASE_PATH", self.db_path)
        self.path_patch.start()
        database.initialize_database()
        guard_storage.ensure_group(-1001, "Group one")
        guard_storage.ensure_group(-1002, "Group two")

    def tearDown(self):
        self.path_patch.stop()
        self.temp_dir.cleanup()

    def test_snapshot_round_trips_for_same_group_and_user(self):
        permissions = {
            "can_send_messages": True,
            "can_send_media_messages": False,
            "can_send_polls": True,
        }
        guard_storage.save_mute_permissions(-1001, 77, permissions)
        self.assertEqual(
            guard_storage.get_mute_permissions(-1001, 77), permissions
        )

    def test_snapshot_is_isolated_by_group(self):
        guard_storage.save_mute_permissions(
            -1001, 77, {"can_send_messages": True}
        )
        self.assertIsNone(guard_storage.get_mute_permissions(-1002, 77))

    def test_delete_snapshot_only_affects_requested_group_and_user(self):
        guard_storage.save_mute_permissions(
            -1001, 77, {"can_send_messages": True}
        )
        guard_storage.save_mute_permissions(
            -1001, 78, {"can_send_messages": False}
        )
        self.assertEqual(guard_storage.delete_mute_permissions(-1001, 77), 1)
        self.assertIsNone(guard_storage.get_mute_permissions(-1001, 77))
        self.assertEqual(
            guard_storage.get_mute_permissions(-1001, 78),
            {"can_send_messages": False},
        )

    def test_empty_snapshot_is_rejected(self):
        with self.assertRaises(ValueError):
            guard_storage.save_mute_permissions(-1001, 77, {})

    def test_corrupt_snapshot_fails_closed(self):
        with database.get_connection() as connection:
            connection.execute(
                "INSERT INTO user_mute_permissions "
                "(chat_id, user_id, permissions_json) VALUES (?, ?, ?)",
                (-1001, 77, "not-json"),
            )
        self.assertIsNone(guard_storage.get_mute_permissions(-1001, 77))

    def test_snapshot_rejects_unknown_permission_fields(self):
        with self.assertRaises(ValueError):
            guard_storage.save_mute_permissions(
                -1001, 77, {"can_delete_messages": True}
            )

    def test_snapshot_rejects_non_boolean_permission_values(self):
        with self.assertRaises(ValueError):
            guard_storage.save_mute_permissions(
                -1001, 77, {"can_send_messages": "true"}
            )

    def test_malformed_stored_permission_values_fail_closed(self):
        with database.get_connection() as connection:
            connection.execute(
                "INSERT INTO user_mute_permissions "
                "(chat_id, user_id, permissions_json) VALUES (?, ?, ?)",
                (-1001, 77, '{"can_send_messages":"true"}'),
            )
        self.assertIsNone(guard_storage.get_mute_permissions(-1001, 77))


if __name__ == "__main__":
    unittest.main()
