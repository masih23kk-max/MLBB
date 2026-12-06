"""Tests for the isolated PLAYER MTProto service."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from app.player_service import build_runtime, run_service


class PlayerServiceTests(unittest.TestCase):
    def test_build_runtime_requires_credentials(self):
        with self.assertRaises(ValueError):
            build_runtime("", "", "unused", Mock(), Mock(), Mock())

    def test_build_runtime_validates_api_id(self):
        with self.assertRaises(ValueError):
            build_runtime("not-a-number", "1234567890", "unused", Mock(), Mock(), Mock())

    def test_build_runtime_rejects_malformed_api_hash(self):
        with self.assertRaises(ValueError):
            build_runtime("12345", "not-a-valid-hash", "unused", Mock(), Mock(), Mock())

    def test_build_runtime_creates_session_path_and_clients(self):
        client_cls = Mock(return_value="client")
        calls_cls = Mock(return_value="calls")
        idle_fn = Mock()
        with tempfile.TemporaryDirectory() as temp_dir:
            session_path = Path(temp_dir) / "private" / "mlbb"
            result = build_runtime(
                "12345", "1234567890abcdef1234567890abcdef", session_path,
                client_cls, calls_cls, idle_fn,
            )
            self.assertEqual(result, ("client", "calls", idle_fn))
            self.assertTrue(session_path.parent.is_dir())
        client_cls.assert_called_once_with(str(session_path), 12345, "1234567890abcdef1234567890abcdef")
        calls_cls.assert_called_once_with("client")

    def test_run_service_starts_and_cleans_up_in_order(self):
        client = Mock()
        calls = Mock()
        idle_fn = Mock()
        run_service(client, calls, idle_fn)
        client.start.assert_called_once_with()
        calls.start.assert_called_once_with()
        idle_fn.assert_called_once_with()
        calls.stop.assert_called_once_with()
        client.disconnect.assert_called_once_with()

    def test_run_service_cleans_up_after_idle_interrupt(self):
        client = Mock()
        calls = Mock()
        def interrupt():
            raise KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            run_service(client, calls, interrupt)
        calls.stop.assert_called_once_with()
        client.disconnect.assert_called_once_with()

    def test_run_service_does_not_stop_engine_if_start_fails(self):
        client = Mock()
        calls = Mock()
        calls.start.side_effect = RuntimeError("start failed")
        with self.assertRaises(RuntimeError):
            run_service(client, calls, Mock())
        calls.stop.assert_not_called()
        client.disconnect.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
