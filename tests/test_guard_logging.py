"""Tests for resilient moderation audit logging."""
import asyncio
import sqlite3
import unittest
from types import SimpleNamespace
from unittest import mock

from aiogram.utils.exceptions import BadRequest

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


class SafeDeleteTests(unittest.TestCase):
    def make_message(self, delete):
        return SimpleNamespace(
            chat=SimpleNamespace(id=-100123),
            bot=SimpleNamespace(id=900),
            from_user=SimpleNamespace(id=55),
            sender_chat=None,
            delete=delete,
        )

    def test_successful_delete_stays_successful_when_audit_database_fails(self):
        async def run():
            delete = mock.AsyncMock()
            message = self.make_message(delete)
            with mock.patch.object(
                guard_bot, "log_action",
                side_effect=sqlite3.OperationalError("disk unavailable"),
            ):
                with self.assertLogs("app.guard_bot", level="ERROR"):
                    result = await guard_bot.safe_delete(
                        message, "delete_link", "link detected"
                    )
            self.assertTrue(result)
            delete.assert_awaited_once_with()

        asyncio.run(run())

    def test_failed_telegram_delete_is_not_logged_as_success(self):
        async def run():
            delete = mock.AsyncMock(side_effect=BadRequest("message cannot be deleted"))
            message = self.make_message(delete)
            with mock.patch.object(guard_bot, "safe_log_action") as save:
                result = await guard_bot.safe_delete(message, "delete_link")
            self.assertFalse(result)
            save.assert_not_called()

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
