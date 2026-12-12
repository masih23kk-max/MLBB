"""Regression tests for PLAYER cross-group data isolation."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import database, player_storage


class PlayerGroupIsolationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_path = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp_dir.name) / "isolation.sqlite3"
        database.initialize_database()
        self.allowlist = patch.object(
            player_storage, "ALLOWED_GROUP_IDS", frozenset({-1001, -1002})
        )
        self.allowlist.start()
        with database.get_connection() as connection:
            connection.executemany(
                "INSERT INTO groups (chat_id, title) VALUES (?, ?)",
                [(-1001, "Group One"), (-1002, "Group Two")],
            )

    def tearDown(self):
        self.allowlist.stop()
        database.DATABASE_PATH = self.original_path
        self.temp_dir.cleanup()

    def test_admin_in_one_group_cannot_remove_another_groups_item_by_id(self):
        foreign_item_id = player_storage.enqueue(
            -1002, 20, "audio", "https://media.example.test/foreign.mp3",
            "Group Two item",
        )

        removed = player_storage.remove_queue_item(
            -1001, foreign_item_id, 99, allow_any=True
        )

        self.assertIsNone(removed)
        self.assertEqual(
            [item["id"] for item in player_storage.get_queue(-1002)],
            [foreign_item_id],
        )
        self.assertEqual(player_storage.get_queue(-1001), [])

    def test_playback_state_and_queue_remain_isolated_between_groups(self):
        player_storage.enqueue(
            -1001, 10, "audio", "https://media.example.test/one.mp3", "One"
        )
        player_storage.enqueue(
            -1002, 20, "audio", "https://media.example.test/two.mp3", "Two"
        )

        player_storage.start_next(-1001)

        state_one = player_storage.get_playback_state(-1001)
        state_two = player_storage.get_playback_state(-1002)
        self.assertEqual(state_one["title"], "One")
        self.assertEqual(state_two["status"], "idle")
        self.assertEqual(
            [item["title"] for item in player_storage.get_queue(-1002)],
            ["Two"],
        )
        self.assertEqual(player_storage.get_queue(-1001), [])


if __name__ == "__main__":
    unittest.main()
