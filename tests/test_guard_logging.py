"""Tests for resilient moderation audit logging."""
import sqlite3
import unittest
from unittest import mock

from app import guard_bot


class SafeLogActionTests(unittest.TestCase):
    def test_returns_true_when_log_is_saved(self):
        with mock.patch.object(guard_bot, "log_action") as save:
            self.assertTrue(guard_bot.safe_log_action(1, 2, 3, "mute", "10m"))
            save.assert_called_once_with(1, 2, 3, "mute", "10m")

    def test_database_error_does_not_escape_after_action(self):
        with mock.patch.object(
            guard_bot, "log_action", side_effect=sqlite3.OperationalError("disk unavailable")
        ):
            with self.assertLogs("app.guard_bot", level="ERROR"):
                self.assertFalse(guard_bot.safe_log_action(1, 2, 3, "ban", "permanent"))


if __name__ == "__main__":
    unittest.main()
