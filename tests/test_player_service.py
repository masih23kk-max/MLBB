"""Tests for the isolated asynchronous PLAYER MTProto service."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock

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
            str(session_path), 12345, "1234567890abcdef1234567890abcdef"
        )
        calls_cls.assert_called_once_with("client")

    async def test_run_service_starts_and_cleans_up_in_order(self):
        client = Mock()
        client.start = AsyncMock()
        client.disconnect = AsyncMock()
        calls = Mock()
        calls.start = AsyncMock()
        calls.stop = AsyncMock()
        wait_fn = AsyncMock()
        await run_service(client, calls, wait_fn)
        client.start.assert_awaited_once_with()
        calls.start.assert_awaited_once_with()
        wait_fn.assert_awaited_once_with()
        calls.stop.assert_awaited_once_with()
        client.disconnect.assert_awaited_once_with()

    async def test_run_service_cleans_up_after_wait_error(self):
        client = Mock()
        client.start = AsyncMock()
        client.disconnect = AsyncMock()
        calls = Mock()
        calls.start = AsyncMock()
        calls.stop = AsyncMock()
        async def fail_wait():
            raise RuntimeError("wait failed")
        with self.assertRaises(RuntimeError):
            await run_service(client, calls, fail_wait)
        calls.stop.assert_awaited_once_with()
        client.disconnect.assert_awaited_once_with()

    async def test_client_disconnects_even_if_engine_stop_fails(self):
        client = Mock()
        client.start = AsyncMock()
        client.disconnect = AsyncMock()
        calls = Mock()
        calls.start = AsyncMock()
        calls.stop = AsyncMock(side_effect=RuntimeError("stop failed"))
        await run_service(client, calls, AsyncMock())
        calls.stop.assert_awaited_once_with()
        client.disconnect.assert_awaited_once_with()

    async def test_run_service_does_not_stop_engine_if_start_fails(self):
        client = Mock()
        client.start = AsyncMock()
        client.disconnect = AsyncMock()
        calls = Mock()
        calls.start = AsyncMock(side_effect=RuntimeError("start failed"))
        calls.stop = AsyncMock()
        with self.assertRaises(RuntimeError):
            await run_service(client, calls, AsyncMock())
        calls.stop.assert_not_awaited()
        client.disconnect.assert_awaited_once_with()


if __name__ == "__main__":
    unittest.main()
