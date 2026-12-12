import argparse
import unittest

from scripts.player_observer import parse_args, positive_float, positive_int


class PlayerObserverCliTests(unittest.TestCase):
    def test_parses_required_group_and_player_ids(self):
        args = parse_args([
            "--chat-id", "-100123",
            "--player-user-id", "456",
        ])
        self.assertEqual(args.chat_id, -100123)
        self.assertEqual(args.player_user_id, 456)
        self.assertEqual(args.interval, 2.0)
        self.assertEqual(args.stale_after, 5.0)

    def test_parses_custom_polling_and_stale_threshold(self):
        args = parse_args([
            "--chat-id", "-100123",
            "--player-user-id", "456",
            "--interval", "1.5",
            "--stale-after", "4",
        ])
        self.assertEqual(args.interval, 1.5)
        self.assertEqual(args.stale_after, 4.0)

    def test_rejects_positive_chat_id_and_non_finite_intervals(self):
        with self.assertRaises(SystemExit):
            parse_args(["--chat-id", "100", "--player-user-id", "456"])
        for value in ("nan", "inf", "-inf"):
            with self.subTest(value=value):
                with self.assertRaises(argparse.ArgumentTypeError):
                    positive_float(value)

    def test_rejects_non_positive_values(self):
        for value in ("0", "-1", "nope"):
            with self.subTest(value=value):
                with self.assertRaises(argparse.ArgumentTypeError):
                    positive_int(value)
                with self.assertRaises(Exception):
                    positive_float(value)

    def test_connected_observer_is_allowed_to_emit_snapshot(self):
        from unittest.mock import Mock
        from scripts.player_observer import ensure_observer_connected

        client = Mock()
        client.is_connected.return_value = True
        ensure_observer_connected(client)
        client.is_connected.assert_called_once_with()

    def test_disconnected_observer_fails_closed(self):
        from unittest.mock import Mock
        from scripts.player_observer import ensure_observer_connected

        client = Mock()
        client.is_connected.return_value = False
        monitor = __import__("app.player_observer", fromlist=["ObserverFrameMonitor"]).ObserverFrameMonitor(-100123)
        with self.assertRaisesRegex(RuntimeError, "connection was lost"):
            ensure_observer_connected(client, monitor)
        self.assertFalse(monitor.snapshot()["connected"])
        client.is_connected.assert_called_once_with()

    def test_cleanup_leaves_call_before_disconnecting(self):
        import asyncio
        from unittest.mock import AsyncMock, Mock
        from scripts.player_observer import cleanup_observer

        calls = Mock()
        calls.leave_call = AsyncMock()
        client = Mock()
        client.disconnect = AsyncMock()

        asyncio.run(cleanup_observer(calls, client, -100123, True))

        calls.leave_call.assert_awaited_once_with(-100123)
        client.disconnect.assert_awaited_once_with()

    def test_cleanup_disconnects_even_when_leaving_call_fails(self):
        import asyncio
        from unittest.mock import AsyncMock, Mock
        from scripts.player_observer import cleanup_observer

        calls = Mock()
        calls.leave_call = AsyncMock(side_effect=RuntimeError("leave failed"))
        client = Mock()
        client.disconnect = AsyncMock()

        asyncio.run(cleanup_observer(calls, client, -100123, True))

        calls.leave_call.assert_awaited_once_with(-100123)
        client.disconnect.assert_awaited_once_with()

    def test_cleanup_skips_leave_when_no_call_was_started(self):
        import asyncio
        from unittest.mock import AsyncMock, Mock
        from scripts.player_observer import cleanup_observer

        calls = Mock()
        calls.leave_call = AsyncMock()
        client = Mock()
        client.disconnect = AsyncMock()

        asyncio.run(cleanup_observer(calls, client, -100123, False))

        calls.leave_call.assert_not_awaited()
        client.disconnect.assert_awaited_once_with()


if __name__ == "__main__":
    unittest.main()
