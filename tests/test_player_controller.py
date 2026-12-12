"""Tests for synchronizing PLAYER database state with Telegram calls."""
import unittest
import time
from unittest.mock import AsyncMock, Mock, patch

from app import group_access_common
from app.player_controller import PlayerController


def state(status="playing", item_id=1, source="https://example.test/a.mp3", chat_id=-1001):
    return {
        "chat_id": chat_id,
        "status": status,
        "item_id": item_id,
        "source": source,
        "title": "Test media",
        "media_type": "audio",
    }


class StatusAwareCalls:
    def __init__(self, capture_statuses=None, probe_error=None):
        self.capture_statuses = capture_statuses or {}
        self.probe_error = probe_error
        self.play = AsyncMock()
        self.pause = AsyncMock()
        self.resume = AsyncMock()
        self.leave_call = AsyncMock()
        self.change_volume_call = AsyncMock()

    @property
    async def calls(self):
        if self.probe_error is not None:
            raise self.probe_error
        from types import SimpleNamespace
        return {
            chat_id: SimpleNamespace(
                capture=SimpleNamespace(name=status)
            )
            for chat_id, status in self.capture_statuses.items()
        }


class PlayerControllerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.group_access_patcher = patch.object(
            group_access_common, "ALLOWED_GROUP_ID", -1001
        )
        self.group_access_patcher.start()
        self.addCleanup(self.group_access_patcher.stop)
        self.group_ids_patcher = patch.object(
            group_access_common, "ALLOWED_GROUP_IDS", frozenset()
        )
        self.group_ids_patcher.start()
        self.addCleanup(self.group_ids_patcher.stop)
        self.calls = Mock()
        self.calls.play = AsyncMock()
        self.calls.pause = AsyncMock()
        self.calls.resume = AsyncMock()
        self.calls.leave_call = AsyncMock()
        self.calls.change_volume_call = AsyncMock()
        self.states = []
        self.controller = PlayerController(
            self.calls, state_loader=lambda: list(self.states),
            advance_func=Mock(return_value=None), interval=0.25,
        )

    async def test_public_capture_status_detects_missing_outgoing_stream(self):
        self.states = [state()]
        calls = StatusAwareCalls({-1001: "ACTIVE"})
        controller = PlayerController(
            calls, state_loader=lambda: list(self.states),
            advance_func=Mock(return_value=None), interval=0.25,
        )
        await controller.reconcile_once()
        self.assertEqual(calls.play.await_count, 1)

        calls.capture_statuses = {}
        controller._engine_probe_grace_until[-1001] = time.monotonic() - 1
        await controller.reconcile_once()

        self.assertEqual(calls.play.await_count, 2)
        self.assertEqual(controller._observed[-1001], ("playing", 1))

    async def test_public_capture_status_resumes_engine_paused_while_db_playing(self):
        self.states = [state()]
        calls = StatusAwareCalls({-1001: "ACTIVE"})
        controller = PlayerController(
            calls, state_loader=lambda: list(self.states),
            advance_func=Mock(return_value=None), interval=0.25,
        )
        await controller.reconcile_once()
        calls.capture_statuses = {-1001: "PAUSED"}

        await controller.reconcile_once()

        calls.resume.assert_awaited_once_with(-1001)
        self.assertEqual(controller._observed[-1001], ("playing", 1))

    async def test_public_capture_status_pauses_engine_active_while_db_paused(self):
        self.states = [state()]
        calls = StatusAwareCalls({-1001: "ACTIVE"})
        controller = PlayerController(
            calls, state_loader=lambda: list(self.states),
            advance_func=Mock(return_value=None), interval=0.25,
        )
        await controller.reconcile_once()
        self.states = [state(status="paused")]

        await controller.reconcile_once()

        calls.pause.assert_awaited_once_with(-1001)
        self.assertEqual(controller._observed[-1001], ("paused", 1))

    async def test_public_capture_status_probe_failure_is_fatal_after_threshold(self):
        self.states = [state()]
        calls = StatusAwareCalls(probe_error=RuntimeError("native status unavailable"))
        controller = PlayerController(
            calls, state_loader=lambda: list(self.states),
            advance_func=Mock(return_value=None), interval=0.25,
        )
        await controller.reconcile_once()
        await controller.reconcile_once()
        with self.assertRaisesRegex(RuntimeError, "status probe repeatedly failed"):
            await controller.reconcile_once()

    async def test_controller_run_propagates_fatal_engine_probe_failure(self):
        self.states = [state()]
        calls = StatusAwareCalls(probe_error=RuntimeError("native status unavailable"))
        controller = PlayerController(
            calls, state_loader=lambda: list(self.states),
            advance_func=Mock(return_value=None), interval=0.001,
        )
        with self.assertRaisesRegex(RuntimeError, "status probe repeatedly failed"):
            await controller.run()

    async def test_global_reconcile_failure_uses_exponential_backoff(self):
        import asyncio

        controller = self.controller
        controller.reconcile_once = AsyncMock(
            side_effect=[RuntimeError("database unavailable"), asyncio.CancelledError()]
        )

        with patch("app.player_controller.asyncio.sleep", new_callable=AsyncMock) as sleep:
            with self.assertRaises(asyncio.CancelledError):
                await controller.run()

        sleep.assert_awaited_once_with(1.0)
        self.assertEqual(controller._reconcile_failure_attempts, 1)

    async def test_successful_reconciliation_resets_global_failure_backoff(self):
        import asyncio

        controller = self.controller
        controller._reconcile_failure_attempts = 3
        controller.reconcile_once = AsyncMock(side_effect=[None, asyncio.CancelledError()])

        with patch("app.player_controller.asyncio.sleep", new_callable=AsyncMock) as sleep:
            with self.assertRaises(asyncio.CancelledError):
                await controller.run()

        sleep.assert_awaited_once_with(controller.interval)
        self.assertEqual(controller._reconcile_failure_attempts, 0)

    async def test_initial_playing_state_starts_stream(self):
        self.states = [state()]
        await self.controller.reconcile_once()
        self.calls.play.assert_awaited_once_with(
            -1001, "https://example.test/a.mp3"
        )

    async def test_failed_play_is_retried_on_next_reconcile(self):
        self.states = [state()]
        self.calls.play.side_effect = [RuntimeError("temporary failure"), None]
        await self.controller.reconcile_once()
        self.assertNotIn(-1001, self.controller._observed)
        self.controller._retry_after[-1001] = time.monotonic() - 1
        await self.controller.reconcile_once()
        self.assertEqual(self.calls.play.await_count, 2)
        self.assertEqual(self.controller._observed[-1001], ("playing", 1))

    async def test_saved_group_volume_is_applied_and_updated(self):
        self.states = [dict(state(), volume=65)]
        await self.controller.reconcile_once()
        self.calls.change_volume_call.assert_awaited_once_with(-1001, 65)
        self.states = [dict(state(), volume=120)]
        await self.controller.reconcile_once()
        self.calls.change_volume_call.assert_awaited_with(-1001, 120)
        self.assertEqual(self.controller._observed_volume[-1001], 120)

    async def test_failed_volume_update_is_retried(self):
        self.states = [dict(state(), volume=40)]
        self.calls.change_volume_call.side_effect = [RuntimeError("temporary"), None]
        await self.controller.reconcile_once()
        self.assertNotIn(-1001, self.controller._observed_volume)
        self.assertEqual(self.calls.change_volume_call.await_count, 1)
        self.controller._volume_retry_after[-1001] = time.monotonic() - 1
        await self.controller.reconcile_once()
        self.calls.change_volume_call.assert_awaited_with(-1001, 40)
        self.assertEqual(self.controller._observed_volume[-1001], 40)

    async def test_failed_volume_update_uses_backoff_without_blocking_playback(self):
        self.states = [dict(state(), volume=40)]
        self.calls.change_volume_call.side_effect = [RuntimeError("temporary"), None]

        await self.controller.reconcile_once()
        self.assertEqual(self.calls.change_volume_call.await_count, 1)
        self.assertEqual(self.controller._volume_retry_attempts[-1001], 1)
        self.assertNotIn(-1001, self.controller._observed_volume)

        await self.controller.reconcile_once()
        self.assertEqual(self.calls.change_volume_call.await_count, 1)
        self.assertEqual(self.controller._observed[-1001], ("playing", 1))

        self.controller._volume_retry_after[-1001] = time.monotonic() - 1
        await self.controller.reconcile_once()
        self.assertEqual(self.calls.change_volume_call.await_count, 2)
        self.assertEqual(self.controller._observed_volume[-1001], 40)
        self.assertNotIn(-1001, self.controller._volume_retry_after)

    async def test_volume_is_reapplied_when_a_new_track_starts(self):
        self.states = [dict(state(), volume=75)]
        await self.controller.reconcile_once()
        self.states = [dict(state(item_id=2, source="https://example.test/b.mp3"), volume=75)]
        await self.controller.reconcile_once()
        self.assertEqual(self.calls.change_volume_call.await_count, 2)
        self.calls.change_volume_call.assert_awaited_with(-1001, 75)

    async def test_pause_and_resume_are_applied_to_active_call(self):
        self.states = [state()]
        await self.controller.reconcile_once()
        self.states = [state(status="paused")]
        await self.controller.reconcile_once()
        self.calls.pause.assert_awaited_once_with(-1001)
        self.states = [state(status="playing")]
        await self.controller.reconcile_once()
        self.calls.resume.assert_awaited_once_with(-1001)

    async def test_failed_initial_pause_retries_without_restarting_stream(self):
        self.states = [state(status="paused")]
        self.calls.pause.side_effect = [RuntimeError("temporary pause failure"), None]

        await self.controller.reconcile_once()
        self.assertEqual(self.calls.play.await_count, 1)
        self.assertEqual(self.controller._observed[-1001], ("playing", 1))
        self.controller._retry_after[-1001] = time.monotonic() - 1

        await self.controller.reconcile_once()
        self.assertEqual(self.calls.play.await_count, 1)
        self.assertEqual(self.calls.pause.await_count, 2)
        self.assertEqual(self.controller._observed[-1001], ("paused", 1))

    async def test_changed_item_replaces_current_stream(self):
        self.states = [state()]
        await self.controller.reconcile_once()
        self.states = [state(item_id=2, source="https://example.test/b.mp3")]
        await self.controller.reconcile_once()
        self.assertEqual(self.calls.play.await_count, 2)
        self.calls.play.assert_awaited_with(-1001, "https://example.test/b.mp3")

    async def test_idle_state_leaves_group_call(self):
        self.states = [state()]
        await self.controller.reconcile_once()
        self.states = [state(status="idle", item_id=None, source=None)]
        await self.controller.reconcile_once()
        self.calls.leave_call.assert_awaited_once_with(-1001)

    async def test_failed_leave_is_retried_on_next_reconcile(self):
        self.states = [state()]
        await self.controller.reconcile_once()
        self.states = [state(status="idle", item_id=None, source=None)]
        self.calls.leave_call.side_effect = [RuntimeError("temporary"), None]
        await self.controller.reconcile_once()
        self.assertEqual(self.controller._observed[-1001], ("playing", 1))
        self.controller._retry_after[-1001] = time.monotonic() - 1
        await self.controller.reconcile_once()
        self.assertEqual(self.controller._observed[-1001], ("idle", None))
        self.assertEqual(self.calls.leave_call.await_count, 2)

    async def test_removed_group_leave_failure_uses_backoff(self):
        self.states = [state()]
        await self.controller.reconcile_once()
        self.states = []
        self.calls.leave_call.side_effect = [RuntimeError("temporary"), None]
        await self.controller.reconcile_once()
        self.assertIn(-1001, self.controller._observed)
        self.assertEqual(self.controller._retry_attempts[-1001], 1)
        await self.controller.reconcile_once()
        self.calls.leave_call.assert_awaited_once_with(-1001)
        self.controller._retry_after[-1001] = time.monotonic() - 1
        await self.controller.reconcile_once()
        self.assertNotIn(-1001, self.controller._observed)
        self.assertEqual(self.calls.leave_call.await_count, 2)

    async def test_idle_leave_failure_uses_backoff(self):
        self.states = [state()]
        await self.controller.reconcile_once()
        self.states = [state(status="idle", item_id=None, source=None)]
        self.calls.leave_call.side_effect = [RuntimeError("temporary"), None]
        await self.controller.reconcile_once()
        self.assertEqual(self.controller._retry_attempts[-1001], 1)
        await self.controller.reconcile_once()
        self.calls.leave_call.assert_awaited_once_with(-1001)
        self.controller._retry_after[-1001] = time.monotonic() - 1
        await self.controller.reconcile_once()
        self.assertEqual(self.calls.leave_call.await_count, 2)
        self.assertEqual(self.controller._observed[-1001], ("idle", None))

    async def test_pause_failure_retries_without_restarting_stream(self):
        self.states = [state()]
        await self.controller.reconcile_once()
        self.states = [state(status="paused")]
        self.calls.pause.side_effect = [RuntimeError("temporary"), None]
        await self.controller.reconcile_once()
        self.assertEqual(self.controller._observed[-1001], ("playing", 1))
        self.controller._retry_after[-1001] = time.monotonic() - 1
        await self.controller.reconcile_once()
        self.calls.play.assert_awaited_once()
        self.calls.pause.assert_awaited_with(-1001)
        self.assertEqual(self.controller._observed[-1001], ("paused", 1))

    async def test_resume_failure_retries_without_restarting_stream(self):
        self.states = [state(status="paused")]
        await self.controller.reconcile_once()
        self.states = [state(status="playing")]
        self.calls.resume.side_effect = [RuntimeError("temporary"), None]
        await self.controller.reconcile_once()
        self.assertEqual(self.controller._observed[-1001], ("paused", 1))
        self.controller._retry_after[-1001] = time.monotonic() - 1
        await self.controller.reconcile_once()
        self.calls.play.assert_awaited_once()
        self.calls.resume.assert_awaited_with(-1001)
        self.assertEqual(self.controller._observed[-1001], ("playing", 1))

    async def test_shutdown_leaves_active_group_call(self):
        self.states = [state()]
        await self.controller.reconcile_once()
        await self.controller.shutdown()
        self.calls.leave_call.assert_awaited_once_with(-1001)
        self.assertEqual(self.controller._observed, {})
        self.assertEqual(self.controller._started_at, {})

    async def test_shutdown_retries_transient_leave_failure(self):
        self.states = [state()]
        await self.controller.reconcile_once()
        self.calls.leave_call.side_effect = [RuntimeError("temporary"), None]

        await self.controller.shutdown()

        self.assertEqual(self.calls.leave_call.await_count, 2)
        self.calls.leave_call.assert_awaited_with(-1001)
        self.assertEqual(self.controller._observed, {})

    async def test_call_removed_update_invalidates_observed_state_and_schedules_retry(self):
        self.states = [state()]
        await self.controller.reconcile_once()
        self.assertTrue(await self.controller.handle_chat_update(-1001))
        self.assertNotIn(-1001, self.controller._observed)
        self.assertNotIn(-1001, self.controller._observed_volume)
        self.assertGreater(self.controller._retry_after[-1001], time.monotonic())

    async def test_call_removed_update_for_unauthorized_group_is_ignored(self):
        self.assertFalse(await self.controller.handle_chat_update(-1002))
        self.assertNotIn(-1002, self.controller._retry_after)

    async def test_reconcile_respects_call_recovery_backoff_then_retries(self):
        self.states = [state()]
        self.controller._retry_after[-1001] = time.monotonic() + 60
        await self.controller.reconcile_once()
        self.calls.play.assert_not_awaited()
        self.controller._retry_after[-1001] = time.monotonic() - 1
        await self.controller.reconcile_once()
        self.calls.play.assert_awaited_once_with(-1001, "https://example.test/a.mp3")
        self.assertNotIn(-1001, self.controller._retry_after)

    async def test_recent_transition_stream_end_is_ignored(self):
        self.states = [state()]
        await self.controller.reconcile_once()
        result = await self.controller.handle_stream_end(-1001)
        self.assertFalse(result)
        self.controller.advance_func.assert_not_called()
        self.calls.play.assert_awaited_once()

    async def test_stream_end_advances_expected_current_item(self):
        self.states = [state()]
        await self.controller.reconcile_once()
        self.controller._started_at[-1001] = time.monotonic() - 2
        next_state = state(item_id=2, source="https://example.test/next.mp3")
        def advance(chat_id, expected_item_id):
            self.assertEqual(chat_id, -1001)
            self.assertEqual(expected_item_id, 1)
            self.states = [next_state]
            return {"id": 2}
        self.controller.advance_func = advance
        result = await self.controller.handle_stream_end(-1001)
        self.assertEqual(result, {"id": 2})
        self.assertEqual(self.calls.play.await_count, 2)
        self.calls.play.assert_awaited_with(-1001, "https://example.test/next.mp3")

    async def test_stale_stream_end_does_not_advance_new_item(self):
        self.states = [state()]
        await self.controller.reconcile_once()
        self.controller._started_at[-1001] = time.monotonic() - 2
        self.states = [state(item_id=2, source="https://example.test/new.mp3")]
        self.controller.advance_func = Mock(return_value=False)
        result = await self.controller.handle_stream_end(-1001)
        self.assertFalse(result)
        self.controller.advance_func.assert_called_once_with(-1001, 1)
        self.calls.play.assert_awaited_with(-1001, "https://example.test/new.mp3")


    async def test_duplicate_stream_end_events_advance_only_once(self):
        self.states = [state()]
        await self.controller.reconcile_once()
        self.controller._started_at[-1001] = time.monotonic() - 2
        next_state = state(item_id=2, source="https://example.test/next.mp3")
        def advance(chat_id, expected_item_id):
            self.assertEqual((chat_id, expected_item_id), (-1001, 1))
            self.states = [next_state]
            return {"id": 2}
        self.controller.advance_func = Mock(side_effect=advance)

        results = await __import__("asyncio").gather(
            self.controller.handle_stream_end(-1001),
            self.controller.handle_stream_end(-1001),
        )

        self.assertEqual(sum(result is not False for result in results), 1)
        self.controller.advance_func.assert_called_once_with(-1001, 1)
        self.assertEqual(self.controller._observed[-1001], ("playing", 2))
        self.assertEqual(self.calls.play.await_count, 2)

    async def test_concurrent_reconciliation_does_not_start_same_stream_twice(self):
        import asyncio
        self.states = [state()]
        await asyncio.gather(
            self.controller.reconcile_once(),
            self.controller.reconcile_once(),
        )
        self.calls.play.assert_awaited_once_with(
            -1001, "https://example.test/a.mp3"
        )

    async def test_reconcile_ignores_state_for_another_group(self):
        self.states = [dict(state(), chat_id=-1002)]
        await self.controller.reconcile_once()
        self.calls.play.assert_not_awaited()
        self.calls.change_volume_call.assert_not_awaited()
        self.assertNotIn(-1002, self.controller._observed)

    async def test_stream_end_database_failure_is_retried_by_reconciliation(self):
        self.states = [state()]
        await self.controller.reconcile_once()
        self.controller._started_at[-1001] = time.monotonic() - 2
        next_state = state(item_id=2, source="https://example.test/next.mp3")

        attempts = {"count": 0}

        def advance(chat_id, expected_item_id):
            self.assertEqual((chat_id, expected_item_id), (-1001, 1))
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise RuntimeError("temporary database failure")
            self.states = [next_state]
            return {"id": 2}

        self.controller.advance_func = Mock(side_effect=advance)
        result = await self.controller.handle_stream_end(-1001)

        self.assertFalse(result)
        self.assertEqual(self.controller._pending_advances[-1001], 1)
        self.assertEqual(self.controller.advance_func.call_count, 1)

        self.controller._advance_retry_after[-1001] = time.monotonic() - 1
        await self.controller.reconcile_once()

        self.assertEqual(self.controller.advance_func.call_count, 2)
        self.assertNotIn(-1001, self.controller._pending_advances)
        self.assertEqual(self.controller._observed[-1001], ("playing", 2))
        self.calls.play.assert_awaited_with(
            -1001, "https://example.test/next.mp3"
        )

    async def test_pending_stream_end_advance_is_discarded_when_item_is_stale(self):
        self.states = [state()]
        await self.controller.reconcile_once()
        self.controller._started_at[-1001] = time.monotonic() - 2
        self.controller.advance_func = Mock(
            side_effect=[RuntimeError("temporary database failure"), False]
        )

        await self.controller.handle_stream_end(-1001)
        self.states = [state(item_id=2, source="https://example.test/skipped.mp3")]
        self.controller._advance_retry_after[-1001] = time.monotonic() - 1
        await self.controller.reconcile_once()

        self.assertNotIn(-1001, self.controller._pending_advances)
        self.assertEqual(self.controller._observed[-1001], ("playing", 2))
        self.calls.play.assert_awaited_with(
            -1001, "https://example.test/skipped.mp3"
        )

    async def test_stale_stream_end_is_ignored_when_replacement_capture_is_active(self):
        calls = StatusAwareCalls({-1001: "ACTIVE"})
        advance = Mock(return_value={"id": 2})
        controller = PlayerController(
            calls,
            state_loader=lambda: [state(item_id=2, source="https://example.test/next.mp3")],
            advance_func=advance,
        )
        await controller.reconcile_once()
        controller._started_at[-1001] = time.monotonic() - 10

        result = await controller.handle_stream_end(-1001)

        self.assertFalse(result)
        advance.assert_not_called()
        self.assertEqual(controller._observed[-1001], ("playing", 2))
        self.assertEqual(calls.play.await_count, 1)

    async def test_stream_end_probe_failure_fails_closed(self):
        calls = StatusAwareCalls(probe_error=RuntimeError("capture probe unavailable"))
        advance = Mock(return_value={"id": 2})
        controller = PlayerController(
            calls, state_loader=lambda: [state()], advance_func=advance
        )
        await controller.reconcile_once()
        controller._started_at[-1001] = time.monotonic() - 10
        # The reconciliation probe itself must succeed to establish current state.
        calls.probe_error = None
        await controller.reconcile_once()
        calls.probe_error = RuntimeError("capture probe unavailable")

        result = await controller.handle_stream_end(-1001)

        self.assertFalse(result)
        advance.assert_not_called()
        self.assertEqual(controller._observed[-1001], ("playing", 1))
        self.assertEqual(controller._pending_advances[-1001], 1)

        # Once the status probe recovers and confirms no active outgoing
        # source, reconciliation safely processes the deferred event.
        calls.probe_error = None
        controller._advance_retry_after[-1001] = time.monotonic() - 1
        await controller.reconcile_once()
        advance.assert_called_once_with(-1001, 1)
        self.assertNotIn(-1001, controller._pending_advances)

    async def test_stream_end_from_another_group_does_not_advance(self):
        self.controller.advance_func = Mock(return_value={"id": 2})
        result = await self.controller.handle_stream_end(-1002)
        self.assertFalse(result)
        self.controller.advance_func.assert_not_called()
        self.calls.play.assert_not_awaited()

    async def test_multiple_groups_keep_independent_live_playback(self):
        with patch.object(
            group_access_common, "ALLOWED_GROUP_IDS", frozenset({-1001, -1002})
        ):
            self.states = [
                state(chat_id=-1001, item_id=11),
                state(chat_id=-1002, item_id=22, source="https://example.test/b.mp3"),
            ]
            await self.controller.reconcile_once()
        self.calls.play.assert_any_await(-1001, "https://example.test/a.mp3")
        self.calls.play.assert_any_await(-1002, "https://example.test/b.mp3")
        self.assertEqual(self.controller._observed[-1001], ("playing", 11))
        self.assertEqual(self.controller._observed[-1002], ("playing", 22))

    async def test_newly_unauthorized_group_is_forced_to_leave(self):
        self.states = [state(chat_id=-1002)]
        with patch.object(
            group_access_common, "ALLOWED_GROUP_IDS", frozenset({-1001, -1002})
        ):
            await self.controller.reconcile_once()
        self.assertIn(-1002, self.controller._observed)
        with patch.object(group_access_common, "ALLOWED_GROUP_IDS", frozenset()):
            self.states = [state(chat_id=-1002)]
            await self.controller.reconcile_once()
        self.calls.leave_call.assert_awaited_with(-1002)
        self.assertNotIn(-1002, self.controller._observed)

    async def test_removed_group_call_is_released_after_allowlist_revocation(self):
        self.states = [state(chat_id=-1002)]
        with patch.object(
            group_access_common, "ALLOWED_GROUP_IDS", frozenset({-1001, -1002})
        ):
            await self.controller.reconcile_once()
        self.states = []
        with patch.object(group_access_common, "ALLOWED_GROUP_IDS", frozenset()):
            await self.controller.reconcile_once()
        self.calls.leave_call.assert_awaited_with(-1002)
        self.assertNotIn(-1002, self.controller._observed)

    async def test_failed_leave_after_revocation_is_retried(self):
        self.states = [state(chat_id=-1002)]
        with patch.object(
            group_access_common, "ALLOWED_GROUP_IDS", frozenset({-1001, -1002})
        ):
            await self.controller.reconcile_once()
        self.calls.leave_call.side_effect = [RuntimeError("temporary"), None]
        with patch.object(group_access_common, "ALLOWED_GROUP_IDS", frozenset()):
            self.states = [state(chat_id=-1002)]
            await self.controller.reconcile_once()
            self.assertIn(-1002, self.controller._observed)
            self.controller._retry_after[-1002] = time.monotonic() - 1
            await self.controller.reconcile_once()
        self.assertEqual(self.calls.leave_call.await_count, 2)
        self.assertNotIn(-1002, self.controller._observed)

    async def test_shutdown_releases_group_even_after_allowlist_revocation(self):
        self.states = [state(chat_id=-1002)]
        with patch.object(
            group_access_common, "ALLOWED_GROUP_IDS", frozenset({-1001, -1002})
        ):
            await self.controller.reconcile_once()
        with patch.object(group_access_common, "ALLOWED_GROUP_IDS", frozenset()):
            await self.controller.shutdown()
        self.calls.leave_call.assert_awaited_with(-1002)
        self.assertEqual(self.controller._observed, {})



    async def test_registration_handles_closed_voice_chat_and_self_participant_exit(self):
        import sys
        import types
        from enum import IntFlag
        from types import SimpleNamespace

        class ChatStatus(IntFlag):
            KICKED = 1
            LEFT_GROUP = 2
            CLOSED_VOICE_CHAT = 4

        class ParticipantAction(IntFlag):
            LEFT = 1
            KICKED = 2

        class ChatUpdate:
            Status = ChatStatus

        class GroupCallParticipant:
            Action = ParticipantAction

        filters = SimpleNamespace(
            stream_end=lambda: "stream_end",
            chat_update=lambda flags: ("chat_update", flags),
            call_participant=lambda flags: ("call_participant", flags),
        )
        pytgcalls_module = types.ModuleType("pytgcalls")
        pytgcalls_module.filters = filters
        types_module = types.ModuleType("pytgcalls.types")
        types_module.ChatUpdate = ChatUpdate
        types_module.GroupCallParticipant = GroupCallParticipant

        handlers = {}

        def on_update(filter_value):
            def register(handler):
                handlers[filter_value] = handler
                return handler
            return register

        calls = Mock()
        calls.on_update = on_update
        calls.mtproto_client = Mock()
        calls.mtproto_client.get_me = AsyncMock(
            return_value=SimpleNamespace(id=777)
        )
        controller = Mock()
        controller.handle_chat_update = AsyncMock()

        with patch.dict(sys.modules, {
            "pytgcalls": pytgcalls_module,
            "pytgcalls.types": types_module,
        }):
            from app.player_controller import register_stream_end_handler
            register_stream_end_handler(calls, controller)

        expected_chat_flags = (
            ChatStatus.KICKED | ChatStatus.LEFT_GROUP
            | ChatStatus.CLOSED_VOICE_CHAT
        )
        chat_handler = handlers[("chat_update", expected_chat_flags)]
        await chat_handler(calls, SimpleNamespace(chat_id=-1001))
        controller.handle_chat_update.assert_awaited_once_with(-1001)

        participant_flags = ParticipantAction.LEFT | ParticipantAction.KICKED
        participant_handler = handlers[("call_participant", participant_flags)]
        controller.handle_chat_update.reset_mock()

        await participant_handler(
            calls,
            SimpleNamespace(
                chat_id=-1001, participant=SimpleNamespace(user_id=888)
            ),
        )
        controller.handle_chat_update.assert_not_awaited()

        await participant_handler(
            calls,
            SimpleNamespace(
                chat_id=-1001, participant=SimpleNamespace(user_id=777)
            ),
        )
        controller.handle_chat_update.assert_awaited_once_with(-1001)
        calls.mtproto_client.get_me.assert_awaited_once_with()

if __name__ == "__main__":
    unittest.main()
