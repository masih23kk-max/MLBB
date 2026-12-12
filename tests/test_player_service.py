"""Tests for the isolated asynchronous PLAYER MTProto service."""
import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from app import player_service
from app.player_service import build_runtime, run_service


class PlayerServiceTests(unittest.IsolatedAsyncioTestCase):
    def test_build_runtime_requires_credentials(self):
        with self.assertRaises(ValueError):
            build_runtime("", "", "unused", Mock(), Mock())

    def test_build_runtime_validates_api_id(self):
        with self.assertRaises(ValueError):
            build_runtime("not-a-number", "1234567890abcdef1234567890abcdef", "unused", Mock(), Mock())

    def test_build_runtime_rejects_malformed_api_hash(self):
        with self.assertRaises(ValueError):
            build_runtime("12345", "not-a-valid-hash", "unused", Mock(), Mock())

    def test_build_runtime_creates_session_path_and_clients(self):
        client_cls = Mock(return_value="client")
        calls_cls = Mock(return_value="calls")
        with tempfile.TemporaryDirectory() as temp_dir:
            session_path = Path(temp_dir) / "private" / "mlbb"
            result = build_runtime(
                "12345", "1234567890abcdef1234567890abcdef", session_path,
                client_cls, calls_cls,
            )
            self.assertEqual(result, ("client", "calls"))
            self.assertTrue(session_path.parent.is_dir())
        client_cls.assert_called_once_with(
            str(session_path), 12345, "1234567890abcdef1234567890abcdef",
            auto_reconnect=True, connection_retries=5, retry_delay=2,
        )
        calls_cls.assert_called_once_with("client")

    async def test_run_service_fails_loudly_after_telethon_disconnects(self):
        client = Mock()
        client.start = AsyncMock()
        client.disconnect = AsyncMock()
        client.disconnected = asyncio.get_running_loop().create_future()
        calls = Mock()
        calls.start = AsyncMock()

        async def keep_waiting():
            await asyncio.Event().wait()

        service_task = asyncio.create_task(
            run_service(client, calls, keep_waiting)
        )
        await asyncio.sleep(0)
        client.disconnected.set_result(None)
        with self.assertRaisesRegex(RuntimeError, "disconnected unexpectedly"):
            await service_task
        client.disconnect.assert_awaited_once_with()

    async def test_connection_monitor_reconciles_after_transient_reconnect(self):
        client = Mock()
        connection_states = iter([False, True])
        client.is_connected = Mock(
            side_effect=lambda: next(connection_states, True)
        )
        controller = Mock()
        controller.reconcile_once = AsyncMock()

        task = asyncio.create_task(
            player_service._watch_telethon_connection(
                client, controller, interval=0.001
            )
        )
        try:
            await asyncio.sleep(0.01)
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

        controller.reconcile_once.assert_awaited_once_with()

    async def test_connection_monitor_does_not_reconcile_without_reconnect(self):
        client = Mock()
        client.is_connected = Mock(return_value=True)
        controller = Mock()
        controller.reconcile_once = AsyncMock()

        task = asyncio.create_task(
            player_service._watch_telethon_connection(
                client, controller, interval=0.001
            )
        )
        try:
            await asyncio.sleep(0.005)
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

        controller.reconcile_once.assert_not_awaited()

    async def test_connection_monitor_failure_stops_service_and_cleans_up(self):
        client = Mock()
        client.start = AsyncMock()
        client.disconnect = AsyncMock()
        client.is_connected = Mock(side_effect=RuntimeError("monitor failed"))
        calls = Mock()
        calls.start = AsyncMock()

        async def keep_waiting():
            await asyncio.Event().wait()

        with self.assertRaisesRegex(RuntimeError, "monitor failed"):
            await run_service(client, calls, keep_waiting)

        client.disconnect.assert_awaited_once_with()

    async def test_run_service_starts_and_cleans_up_in_order(self):
        client = Mock()
        client.start = AsyncMock()
        client.disconnect = AsyncMock()
        calls = Mock()
        calls.start = AsyncMock()
        wait_fn = AsyncMock()
        await run_service(client, calls, wait_fn)
        client.start.assert_awaited_once_with()
        calls.start.assert_awaited_once_with()
        wait_fn.assert_awaited_once_with()
        client.disconnect.assert_awaited_once_with()

    @unittest.skipUnless(__import__("os").name == "posix", "POSIX file permissions only")
    async def test_run_service_restricts_telethon_session_file_permissions(self):
        import os
        import stat
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory() as temp_dir:
            session_file = Path(temp_dir) / "mlbb_player.session"
            client = Mock()
            observed_modes = []
            async def create_session():
                session_file.write_text("sensitive session", encoding="utf-8")
                observed_modes.append(stat.S_IMODE(session_file.stat().st_mode))
            client.start = AsyncMock(side_effect=create_session)
            client.disconnect = AsyncMock()
            client.session = SimpleNamespace(filename=str(session_file))
            calls = Mock()
            calls.start = AsyncMock()

            previous_umask = os.umask(0)
            try:
                await run_service(client, calls, AsyncMock())
            finally:
                os.umask(previous_umask)

            self.assertEqual(observed_modes, [0o600])
            self.assertEqual(stat.S_IMODE(session_file.stat().st_mode), 0o600)
            client.disconnect.assert_awaited_once_with()

    async def test_run_service_cleans_up_after_wait_error(self):
        client = Mock()
        client.start = AsyncMock()
        client.disconnect = AsyncMock()
        calls = Mock()
        calls.start = AsyncMock()
        async def fail_wait():
            raise RuntimeError("wait failed")
        with self.assertRaises(RuntimeError):
            await run_service(client, calls, fail_wait)
        client.disconnect.assert_awaited_once_with()

    async def test_service_disconnects_client_without_nonexistent_engine_stop(self):
        client = Mock()
        client.start = AsyncMock()
        client.disconnect = AsyncMock()
        calls = Mock()
        calls.start = AsyncMock()
        await run_service(client, calls, AsyncMock())
        client.disconnect.assert_awaited_once_with()

    async def test_run_service_calls_controller_shutdown(self):
        client = Mock()
        client.start = AsyncMock()
        client.disconnect = AsyncMock()
        calls = Mock()
        calls.start = AsyncMock()
        controller = Mock()
        async def keep_running():
            await asyncio.Event().wait()
        controller.run = keep_running
        controller.shutdown = AsyncMock()
        await run_service(client, calls, AsyncMock(), controller)
        controller.shutdown.assert_awaited_once_with()
        client.disconnect.assert_awaited_once_with()

    async def test_controller_task_failure_does_not_skip_shutdown(self):
        client = Mock()
        client.start = AsyncMock()
        client.disconnect = AsyncMock()
        calls = Mock()
        calls.start = AsyncMock()
        controller = Mock()
        async def broken_run():
            raise RuntimeError("controller crashed")
        controller.run = broken_run
        controller.shutdown = AsyncMock()

        async def allow_controller_to_start():
            await asyncio.sleep(0.01)

        with self.assertRaisesRegex(RuntimeError, "controller crashed"):
            await run_service(client, calls, allow_controller_to_start, controller)
        controller.shutdown.assert_awaited_once_with()
        client.disconnect.assert_awaited_once_with()

    async def test_run_service_disconnects_client_if_client_start_fails(self):
        client = Mock()
        client.start = AsyncMock(side_effect=RuntimeError("client start failed"))
        client.disconnect = AsyncMock()
        calls = Mock()
        calls.start = AsyncMock()
        with self.assertRaises(RuntimeError):
            await run_service(client, calls, AsyncMock())
        calls.start.assert_not_awaited()
        client.disconnect.assert_awaited_once_with()

    async def test_run_service_disconnects_client_if_engine_start_fails(self):
        client = Mock()
        client.start = AsyncMock()
        client.disconnect = AsyncMock()
        calls = Mock()
        calls.start = AsyncMock(side_effect=RuntimeError("start failed"))
        with self.assertRaises(RuntimeError):
            await run_service(client, calls, AsyncMock())
        client.disconnect.assert_awaited_once_with()


    async def test_async_main_rejects_missing_group_before_database_or_client_start(self):
        with patch.object(player_service, "ALLOWED_GROUP_IDS", frozenset()), \
             patch.object(player_service, "initialize_database") as initialize, \
             patch.object(player_service, "build_runtime") as build:
            with self.assertRaisesRegex(RuntimeError, "ALLOWED_GROUP_IDS"):
                await player_service.async_main()
        initialize.assert_not_called()
        build.assert_not_called()

    async def test_async_main_initializes_database_before_building_runtime(self):
        events = []
        client = Mock()
        calls = Mock()
        controller = Mock()
        controller.shutdown = AsyncMock()
        async def fake_run_service(given_client, given_calls, controller=None):
            events.append(("run", given_client, given_calls, controller))
        with patch.object(player_service, "ALLOWED_GROUP_IDS", frozenset({-1001})), \
             patch.object(player_service, "initialize_database", side_effect=lambda: events.append(("database",))), \
             patch.object(player_service, "build_runtime", side_effect=lambda *args: (events.append(("build",)) or (client, calls))), \
             patch.object(player_service, "PlayerController", return_value=controller), \
             patch.object(player_service, "register_stream_end_handler") as register, \
             patch.object(player_service, "run_service", side_effect=fake_run_service):
            await player_service.async_main()
        self.assertEqual(events[0], ("database",))
        self.assertEqual(events[1], ("build",))
        self.assertEqual(events[2][0], "run")
        register.assert_called_once_with(calls, controller)


if __name__ == "__main__":
    unittest.main()
