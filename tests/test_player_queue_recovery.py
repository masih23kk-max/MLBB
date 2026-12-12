"""Integration regression tests for durable PLAYER queue recovery."""
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app import database, group_access_common, player_storage
from app.player_controller import PlayerController


class FakeCalls:
    def __init__(self):
        self.play = AsyncMock()
        self.change_volume_call = AsyncMock()


class PlayerQueueRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_database_path = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp_dir.name) / "player.sqlite3"
        self.group_access_patcher = patch.object(
            group_access_common, "ALLOWED_GROUP_IDS", frozenset({-1001})
        )
        self.storage_allowlist_patcher = patch.object(
            player_storage, "ALLOWED_GROUP_IDS", frozenset({-1001})
        )
        self.group_access_patcher.start()
        self.storage_allowlist_patcher.start()
        database.initialize_database()
        with database.get_connection() as connection:
            connection.execute(
                "INSERT INTO groups (chat_id, title) VALUES (?, ?)",
                (-1001, "Recovery test group"),
            )

    async def asyncTearDown(self):
        self.storage_allowlist_patcher.stop()
        self.group_access_patcher.stop()
        database.DATABASE_PATH = self.original_database_path
        self.temp_dir.cleanup()

    async def test_fresh_controller_restores_playing_item_after_process_restart(self):
        first_id = player_storage.enqueue(
            -1001, 10, "audio", "https://media.example.test/first.mp3", "First"
        )
        second_id = player_storage.enqueue(
            -1001, 20, "audio", "https://media.example.test/second.mp3", "Second"
        )
        player_storage.start_next(-1001)

        # The previous process had already started this item. A new process
        # has an empty in-memory controller and a fresh, disconnected engine.
        previous_calls = FakeCalls()
        previous_controller = PlayerController(
            previous_calls,
            state_loader=player_storage.get_all_playback_states,
            advance_func=player_storage.advance_after_end,
        )
        await previous_controller.reconcile_once()
        self.assertEqual(previous_controller._observed[-1001], ("playing", first_id))

        restarted_calls = FakeCalls()
        restarted_controller = PlayerController(
            restarted_calls,
            state_loader=player_storage.get_all_playback_states,
            advance_func=player_storage.advance_after_end,
        )
        await restarted_controller.reconcile_once()

        current = player_storage.get_playback_state(-1001)
        self.assertEqual(current["item_id"], first_id)
        self.assertEqual(current["status"], "playing")
        self.assertEqual(
            [item["id"] for item in player_storage.get_queue(-1001)],
            [second_id],
        )
        restarted_calls.play.assert_awaited_once_with(
            -1001, "https://media.example.test/first.mp3"
        )

    async def test_fresh_controller_restores_paused_item_after_process_restart(self):
        first_id = player_storage.enqueue(
            -1001, 10, "audio", "https://media.example.test/first.mp3", "First"
        )
        second_id = player_storage.enqueue(
            -1001, 20, "audio", "https://media.example.test/second.mp3", "Second"
        )
        player_storage.start_next(-1001)
        player_storage.pause_playback(-1001)

        restarted_calls = FakeCalls()
        restarted_calls.pause = AsyncMock()
        restarted_controller = PlayerController(
            restarted_calls,
            state_loader=player_storage.get_all_playback_states,
            advance_func=player_storage.advance_after_end,
        )
        await restarted_controller.reconcile_once()

        current = player_storage.get_playback_state(-1001)
        self.assertEqual(current["item_id"], first_id)
        self.assertEqual(current["status"], "paused")
        self.assertEqual(
            [item["id"] for item in player_storage.get_queue(-1001)],
            [second_id],
        )
        restarted_calls.play.assert_awaited_once_with(
            -1001, "https://media.example.test/first.mp3"
        )
        restarted_calls.pause.assert_awaited_once_with(-1001)

    async def test_failed_engine_start_keeps_current_item_and_pending_queue_durable(self):
        first_id = player_storage.enqueue(
            -1001, 10, "audio", "https://media.example.test/first.mp3", "First"
        )
        second_id = player_storage.enqueue(
            -1001, 20, "audio", "https://media.example.test/second.mp3", "Second"
        )
        player_storage.start_next(-1001)

        calls = FakeCalls()
        calls.play.side_effect = [RuntimeError("temporary engine failure"), None]
        controller = PlayerController(
            calls,
            state_loader=player_storage.get_all_playback_states,
            advance_func=player_storage.advance_after_end,
        )

        await controller.reconcile_once()

        current = player_storage.get_playback_state(-1001)
        self.assertEqual(current["item_id"], first_id)
        self.assertEqual(
            [item["id"] for item in player_storage.get_queue(-1001)],
            [second_id],
        )
        self.assertNotIn(-1001, controller._observed)

        controller._retry_after[-1001] = time.monotonic() - 1
        await controller.reconcile_once()

        current = player_storage.get_playback_state(-1001)
        self.assertEqual(current["item_id"], first_id)
        self.assertEqual(current["status"], "playing")
        self.assertEqual(
            [item["id"] for item in player_storage.get_queue(-1001)],
            [second_id],
        )
        self.assertEqual(calls.play.await_count, 2)
        calls.play.assert_awaited_with(
            -1001, "https://media.example.test/first.mp3"
        )


if __name__ == "__main__":
    unittest.main()
