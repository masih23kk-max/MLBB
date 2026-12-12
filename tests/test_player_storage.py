"""Tests for the MLBB PLAYER queue storage."""
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch
from pathlib import Path

from app import database, player_storage


class PlayerStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_path = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp_dir.name) / "player.sqlite3"
        database.initialize_database()
        self.group_id_patcher = patch.object(
            player_storage, "ALLOWED_GROUP_IDS", frozenset({-1001})
        )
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

    def test_group_queue_limit_is_enforced(self):
        with patch.object(player_storage, "MAX_QUEUE_ITEMS_PER_GROUP", 2):
            player_storage.enqueue(-1001, 10, "audio", "https://media.example.test/a.mp3", "One")
            player_storage.enqueue(-1001, 20, "audio", "https://media.example.test/b.mp3", "Two")
            with self.assertRaisesRegex(ValueError, "صف گروه پر است"):
                player_storage.enqueue(-1001, 30, "audio", "https://media.example.test/c.mp3", "Three")
        self.assertEqual(len(player_storage.get_queue(-1001)), 2)

    def test_requester_queue_limit_is_enforced_without_blocking_other_members(self):
        with patch.object(player_storage, "MAX_QUEUE_ITEMS_PER_REQUESTER", 1):
            player_storage.enqueue(-1001, 10, "audio", "https://media.example.test/a.mp3", "One")
            player_storage.enqueue(-1001, 20, "audio", "https://media.example.test/b.mp3", "Two")
            with self.assertRaisesRegex(ValueError, "هر عضو حداکثر"):
                player_storage.enqueue(-1001, 10, "audio", "https://media.example.test/c.mp3", "Three")
        self.assertEqual(
            [item["requested_by"] for item in player_storage.get_queue(-1001)],
            [10, 20],
        )

    def test_group_volume_defaults_and_is_isolated(self):
        self.assertEqual(player_storage.get_volume(-1001), 100)
        self.assertEqual(player_storage.set_volume(-1001, 70), 70)
        self.assertEqual(player_storage.get_volume(-1001), 70)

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

    def test_pop_next_removes_only_first_item(self):
        player_storage.enqueue(-1001, 10, "audio", "https://media.example.test/a.mp3", "First")
        player_storage.enqueue(-1001, 10, "audio", "https://media.example.test/b.mp3", "Second")
        self.assertEqual(player_storage.pop_next(-1001)["title"], "First")
        self.assertEqual([x["title"] for x in player_storage.get_queue(-1001)], ["Second"])

    def test_non_http_media_source_is_rejected(self):
        with self.assertRaises(ValueError):
            player_storage.enqueue(-1001, 10, "audio", "file:///etc/passwd", "Bad")

    def test_invalid_media_type_is_rejected(self):
        with self.assertRaises(ValueError):
            player_storage.enqueue(-1001, 10, "document", "https://media.example.test/a.mp3", "Bad")

    def test_every_storage_operation_rejects_another_group(self):
        operations = [
            lambda: player_storage.enqueue(-1002, 10, "audio", "https://media.example.test/a.mp3", "No"),
            lambda: player_storage.get_queue(-1002),
            lambda: player_storage.pop_next(-1002),
            lambda: player_storage.clear_queue(-1002),
            lambda: player_storage.get_playback_state(-1002),
            lambda: player_storage.start_next(-1002),
            lambda: player_storage.pause_playback(-1002),
            lambda: player_storage.resume_playback(-1002),
            lambda: player_storage.stop_playback(-1002),
            lambda: player_storage.skip_current(-1002),
            lambda: player_storage.advance_after_end(-1002, 1),
            lambda: player_storage.get_volume(-1002),
            lambda: player_storage.set_volume(-1002, 50),
        ]
        for operation in operations:
            with self.subTest(operation=operation):
                with self.assertRaises(ValueError):
                    operation()

    def test_storage_denies_all_groups_when_allowlist_is_unset(self):
        with patch.object(player_storage, "ALLOWED_GROUP_IDS", frozenset()):
            with self.assertRaises(ValueError):
                player_storage.get_queue(-1001)
            with self.assertRaises(ValueError):
                player_storage.get_playback_state(-1001)
            with self.assertRaises(ValueError):
                player_storage.set_volume(-1001, 100)
            with self.assertRaises(ValueError):
                player_storage.enqueue(
                    -1001, 10, "audio",
                    "https://media.example.test/a.mp3", "Blocked"
                )

    def test_unknown_group_is_rejected(self):
        with self.assertRaises(ValueError):
            player_storage.enqueue(-9999, 10, "audio", "https://media.example.test/a.mp3", "Bad")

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

    def test_storage_accepts_each_configured_group_independently(self):
        with patch.object(
            player_storage, "ALLOWED_GROUP_IDS",
            frozenset({-1001, -1002})
        ):
            player_storage.enqueue(
                -1002, 20, "audio",
                "https://media.example.test/b.mp3", "Group Two song"
            )
            self.assertEqual(
                player_storage.get_queue(-1002)[0]["title"], "Group Two song"
            )
            self.assertEqual(player_storage.get_queue(-1001), [])

    def test_owner_mode_uses_active_database_entitlement_not_legacy_allowlist(self):
        with patch("app.config.OWNER_TELEGRAM_ID", 999):
            with database.get_connection() as connection:
                connection.execute(
                    """INSERT INTO group_service_access
                       (chat_id, service, entitlement_status, activation_mode,
                        approved_by, updated_by)
                       VALUES (?, 'player', 'approved', 'active', 999, 999)""",
                    (-1001,),
                )
                connection.execute(
                    """INSERT INTO group_service_access
                       (chat_id, service, entitlement_status, activation_mode,
                        approved_by, updated_by)
                       VALUES (?, 'player', 'approved', 'inactive', 999, 999)""",
                    (-1002,),
                )
            player_storage.enqueue(
                -1001, 10, "audio",
                "https://media.example.test/owner-mode.mp3", "Owner mode"
            )
            player_storage.start_next(-1001)
            self.assertEqual(
                player_storage.get_playback_state(-1001)["status"], "playing"
            )
            states = player_storage.get_all_playback_states()
            self.assertEqual([state["chat_id"] for state in states], [-1001])
            with self.assertRaisesRegex(ValueError, "not active"):
                player_storage.get_queue(-1002)

    def test_get_all_playback_states_returns_group_states(self):
        player_storage.enqueue(-1001, 10, "audio", "https://media.example.test/a.mp3", "Song A")
        player_storage.start_next(-1001)
        states = player_storage.get_all_playback_states()
        self.assertEqual(len(states), 1)
        self.assertEqual(states[0]["chat_id"], -1001)
        self.assertEqual(states[0]["status"], "playing")

    def test_get_all_playback_states_includes_all_allowlisted_groups(self):
        with patch.object(
            player_storage, "ALLOWED_GROUP_IDS",
            frozenset({-1001, -1002})
        ):
            player_storage.enqueue(
                -1001, 10, "audio",
                "https://media.example.test/a.mp3", "Group One"
            )
            player_storage.enqueue(
                -1002, 20, "audio",
                "https://media.example.test/b.mp3", "Group Two"
            )
            player_storage.start_next(-1001)
            player_storage.start_next(-1002)
            states = player_storage.get_all_playback_states()
            self.assertEqual(
                [state["chat_id"] for state in states], [-1002, -1001]
            )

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


    def test_concurrent_skip_and_stream_end_are_linearizable(self):
        first_id = player_storage.enqueue(
            -1001, 10, "audio",
            "https://media.example.test/first.mp3", "First"
        )
        second_id = player_storage.enqueue(
            -1001, 20, "audio",
            "https://media.example.test/second.mp3", "Second"
        )
        third_id = player_storage.enqueue(
            -1001, 30, "audio",
            "https://media.example.test/third.mp3", "Third"
        )
        current = player_storage.start_next(-1001)
        self.assertEqual(current["id"], first_id)

        barrier = Barrier(2)

        def skip():
            barrier.wait()
            return player_storage.skip_current(-1001)

        def stream_end():
            barrier.wait()
            return player_storage.advance_after_end(-1001, first_id)

        with ThreadPoolExecutor(max_workers=2) as executor:
            skip_future = executor.submit(skip)
            end_future = executor.submit(stream_end)
            skipped = skip_future.result(timeout=10)
            advanced = end_future.result(timeout=10)

        state = player_storage.get_playback_state(-1001)
        queued_ids = [item["id"] for item in player_storage.get_queue(-1001)]
        # If stream-end wins, skip advances once more to Third.
        # If skip wins, the stale stream-end event cannot advance it.
        self.assertIn(state["item_id"], (second_id, third_id))
        if state["item_id"] == second_id:
            self.assertEqual(skipped["id"], second_id)
            self.assertFalse(advanced)
            self.assertEqual(queued_ids, [third_id])
        else:
            self.assertEqual(skipped["id"], third_id)
            self.assertEqual(advanced["id"], second_id)
            self.assertEqual(queued_ids, [])

    def test_remove_queue_item_is_limited_to_requester_unless_admin(self):
        first_id = player_storage.enqueue(
            -1001, 10, "audio", "https://media.example.test/a.mp3", "First"
        )
        second_id = player_storage.enqueue(
            -1001, 20, "audio", "https://media.example.test/b.mp3", "Second"
        )
        self.assertIsNone(player_storage.remove_queue_item(-1001, first_id, 20))
        self.assertEqual(
            player_storage.remove_queue_item(-1001, first_id, 10)["title"], "First"
        )
        self.assertEqual(
            player_storage.remove_queue_item(-1001, second_id, 99, allow_any=True)["title"],
            "Second",
        )
        self.assertEqual(player_storage.get_queue(-1001), [])

    def test_remove_queue_item_validates_group_and_identifier(self):
        with self.assertRaises(ValueError):
            player_storage.remove_queue_item(-1002, 1, 10)
        with self.assertRaises(ValueError):
            player_storage.remove_queue_item(-1001, 0, 10)

if __name__ == "__main__":
    unittest.main()
