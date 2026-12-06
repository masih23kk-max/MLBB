"""Tests for the MLBB PLAYER queue storage."""
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from app import database, player_storage


class PlayerStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_path = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp_dir.name) / "player.sqlite3"
        database.initialize_database()
        self.group_id_patcher = patch.object(player_storage, "ALLOWED_GROUP_ID", -1001)
        self.group_id_patcher.start()
        with database.get_connection() as connection:
            connection.execute(
                "INSERT INTO groups (chat_id, title) VALUES (?, ?)",
                (-1001, "Group One"),
            )
            connection.execute(
                "INSERT INTO groups (chat_id, title) VALUES (?, ?)",
                (-1002, "Group Two"),
            )

    def tearDown(self):
        self.group_id_patcher.stop()
        database.DATABASE_PATH = self.original_path
        self.temp_dir.cleanup()

    def test_group_volume_defaults_and_is_isolated(self):
        self.assertEqual(player_storage.get_volume(-1001), 100)
        self.assertEqual(player_storage.get_volume(-1002), 100)
        self.assertEqual(player_storage.set_volume(-1001, 70), 70)
        self.assertEqual(player_storage.get_volume(-1001), 70)
        self.assertEqual(player_storage.get_volume(-1002), 100)

    def test_group_volume_rejects_out_of_range_values(self):
        for value in (201, -1, True, "50"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    player_storage.set_volume(-1001, value)

    def test_group_volume_requires_registered_group(self):
        with self.assertRaises(ValueError):
            player_storage.set_volume(-9999, 50)

    def test_playback_state_loader_includes_group_volume(self):
        player_storage.set_volume(-1001, 85)
        player_storage.enqueue(-1001, 10, "audio", "https://media.example.test/a.mp3", "Song")
        player_storage.start_next(-1001)
        states = player_storage.get_all_playback_states()
        self.assertEqual(states[0]["volume"], 85)

    def test_queue_is_isolated_between_groups(self):
        player_storage.enqueue(-1001, 10, "audio", "https://media.example.test/a.mp3", "Song A")
        player_storage.enqueue(-1002, 20, "video", "https://media.example.test/b.mp3", "Video B")
        self.assertEqual([x["title"] for x in player_storage.get_queue(-1001)], ["Song A"])
        self.assertEqual([x["title"] for x in player_storage.get_queue(-1002)], ["Video B"])

    def test_pop_next_removes_only_first_item(self):
        player_storage.enqueue(-1001, 10, "audio", "https://media.example.test/a.mp3", "First")
        player_storage.enqueue(-1001, 10, "audio", "https://media.example.test/b.mp3", "Second")
        self.assertEqual(player_storage.pop_next(-1001)["title"], "First")
        self.assertEqual([x["title"] for x in player_storage.get_queue(-1001)], ["Second"])

    def test_clear_queue_does_not_touch_other_groups(self):
        player_storage.enqueue(-1001, 10, "audio", "https://media.example.test/a.mp3", "One")
        player_storage.enqueue(-1002, 20, "audio", "https://media.example.test/b.mp3", "Two")
        self.assertEqual(player_storage.clear_queue(-1001), 1)
        self.assertEqual(player_storage.get_queue(-1001), [])
        self.assertEqual(len(player_storage.get_queue(-1002)), 1)

    def test_non_http_media_source_is_rejected(self):
        with self.assertRaises(ValueError):
            player_storage.enqueue(-1001, 10, "audio", "file:///etc/passwd", "Bad")

    def test_invalid_media_type_is_rejected(self):
        with self.assertRaises(ValueError):
            player_storage.enqueue(-1001, 10, "document", "https://media.example.test/a.mp3", "Bad")

    def test_unknown_group_is_rejected(self):
        with self.assertRaises(ValueError):
            player_storage.enqueue(-9999, 10, "audio", "https://media.example.test/a.mp3", "Bad")

    def test_start_next_sets_current_track_per_group(self):
        player_storage.enqueue(-1001, 10, "audio", "https://media.example.test/a.mp3", "Song A")
        player_storage.enqueue(-1002, 20, "video", "https://media.example.test/b.mp3", "Video B")
        self.assertEqual(player_storage.start_next(-1001)["title"], "Song A")
        state = player_storage.get_playback_state(-1001)
        self.assertEqual(state["status"], "playing")
        self.assertEqual(state["title"], "Song A")
        self.assertEqual(player_storage.get_playback_state(-1002)["status"], "idle")

    def test_start_next_will_not_replace_active_track(self):
        player_storage.enqueue(-1001, 10, "audio", "https://media.example.test/a.mp3", "First")
        player_storage.enqueue(-1001, 10, "audio", "https://media.example.test/b.mp3", "Second")
        self.assertEqual(player_storage.start_next(-1001)["title"], "First")
        self.assertIsNone(player_storage.start_next(-1001))
        self.assertEqual(player_storage.get_playback_state(-1001)["title"], "First")
        self.assertEqual([x["title"] for x in player_storage.get_queue(-1001)], ["Second"])

    def test_pause_resume_and_stop_transitions(self):
        player_storage.enqueue(-1001, 10, "audio", "https://media.example.test/a.mp3", "Song")
        player_storage.start_next(-1001)
        self.assertTrue(player_storage.pause_playback(-1001))
        self.assertEqual(player_storage.get_playback_state(-1001)["status"], "paused")
        self.assertTrue(player_storage.resume_playback(-1001))
        self.assertEqual(player_storage.get_playback_state(-1001)["status"], "playing")
        self.assertTrue(player_storage.stop_playback(-1001))
        state = player_storage.get_playback_state(-1001)
        self.assertEqual(state["status"], "idle")
        self.assertIsNone(state["title"])

    def test_pause_or_resume_without_matching_state_returns_false(self):
        self.assertFalse(player_storage.pause_playback(-1001))
        self.assertFalse(player_storage.resume_playback(-1001))
        self.assertFalse(player_storage.stop_playback(-1001))

    def test_skip_current_promotes_next_item_atomically(self):
        player_storage.enqueue(-1001, 10, "audio", "https://media.example.test/a.mp3", "First")
        player_storage.enqueue(-1001, 10, "audio", "https://media.example.test/b.mp3", "Second")
        self.assertEqual(player_storage.start_next(-1001)["title"], "First")
        self.assertEqual(player_storage.skip_current(-1001)["title"], "Second")
        state = player_storage.get_playback_state(-1001)
        self.assertEqual(state["title"], "Second")
        self.assertEqual(state["status"], "playing")
        self.assertEqual(player_storage.get_queue(-1001), [])

    def test_skip_current_on_empty_queue_clears_current_state(self):
        player_storage.enqueue(-1001, 10, "audio", "https://media.example.test/a.mp3", "First")
        player_storage.start_next(-1001)
        self.assertIsNone(player_storage.skip_current(-1001))
        self.assertEqual(player_storage.get_playback_state(-1001)["status"], "idle")

    def test_get_all_playback_states_returns_group_states(self):
        player_storage.enqueue(-1001, 10, "audio", "https://media.example.test/a.mp3", "Song A")
        player_storage.start_next(-1001)
        states = player_storage.get_all_playback_states()
        self.assertEqual(len(states), 1)
        self.assertEqual(states[0]["chat_id"], -1001)
        self.assertEqual(states[0]["status"], "playing")

    def test_playback_state_loader_excludes_every_other_group(self):
        player_storage.enqueue(-1001, 10, "audio", "https://media.example.test/a.mp3", "Private")
        player_storage.enqueue(-1002, 20, "audio", "https://media.example.test/b.mp3", "Other")
        player_storage.start_next(-1001)
        player_storage.start_next(-1002)
        states = player_storage.get_all_playback_states()
        self.assertEqual([item["chat_id"] for item in states], [-1001])

    def test_advance_after_end_promotes_next_item(self):
        player_storage.enqueue(-1001, 10, "audio", "https://media.example.test/a.mp3", "First")
        player_storage.enqueue(-1001, 10, "audio", "https://media.example.test/b.mp3", "Second")
        first = player_storage.start_next(-1001)
        next_item = player_storage.advance_after_end(-1001, first["id"])
        self.assertEqual(next_item["title"], "Second")
        self.assertEqual(player_storage.get_playback_state(-1001)["title"], "Second")

    def test_advance_after_end_ignores_stale_stream_event(self):
        player_storage.enqueue(-1001, 10, "audio", "https://media.example.test/a.mp3", "First")
        player_storage.enqueue(-1001, 10, "audio", "https://media.example.test/b.mp3", "Second")
        first = player_storage.start_next(-1001)
        player_storage.skip_current(-1001)
        self.assertFalse(player_storage.advance_after_end(-1001, first["id"]))
        self.assertEqual(player_storage.get_playback_state(-1001)["title"], "Second")

    def test_advance_after_end_sets_idle_when_queue_is_empty(self):
        first = player_storage.enqueue(-1001, 10, "audio", "https://media.example.test/a.mp3", "Only")
        current = player_storage.start_next(-1001)
        self.assertEqual(current["id"], first)
        self.assertIsNone(player_storage.advance_after_end(-1001, current["id"]))
        self.assertEqual(player_storage.get_playback_state(-1001)["status"], "idle")


if __name__ == "__main__":
    unittest.main()
