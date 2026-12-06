"""Defense-in-depth tests for bot command access checks."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app import guard_bot, player_bot


class BotAccessTests(unittest.TestCase):
    def make_message(self, chat_id=-100123, chat_type="supergroup"):
        bot = SimpleNamespace(
            get_chat_member=AsyncMock(
                return_value=SimpleNamespace(status="administrator")
            )
        )
        return SimpleNamespace(
            chat=SimpleNamespace(id=chat_id, type=chat_type),
            from_user=SimpleNamespace(id=42),
            bot=bot,
            reply=AsyncMock(),
        )

    def test_guard_admin_check_rejects_non_authorized_group_without_api_call(self):
        message = self.make_message(chat_id=-100999)
        with patch.object(guard_bot, "is_allowed_group", return_value=False):
            self.assertFalse(asyncio.run(guard_bot.is_group_admin(message)))
        message.bot.get_chat_member.assert_not_awaited()

    def test_guard_require_admin_rejects_non_authorized_group(self):
        message = self.make_message(chat_id=-100999)
        with patch.object(guard_bot, "is_allowed_group", return_value=False):
            self.assertFalse(asyncio.run(guard_bot.require_admin(message)))
        message.bot.get_chat_member.assert_not_awaited()
        message.reply.assert_not_awaited()

    def test_player_admin_check_rejects_non_authorized_group_without_api_call(self):
        message = self.make_message(chat_id=-100999)
        with patch.object(player_bot, "is_allowed_group", return_value=False):
            self.assertFalse(asyncio.run(player_bot.is_group_admin(message)))
        message.bot.get_chat_member.assert_not_awaited()

    def test_player_require_admin_rejects_non_authorized_group(self):
        message = self.make_message(chat_id=-100999)
        with patch.object(player_bot, "is_allowed_group", return_value=False):
            self.assertFalse(asyncio.run(player_bot.require_group_admin(message)))
        message.bot.get_chat_member.assert_not_awaited()
        message.reply.assert_not_awaited()

    def test_authorized_admin_is_still_checked_with_telegram(self):
        message = self.make_message(chat_id=-100123)
        with patch.object(guard_bot, "is_allowed_group", return_value=True):
            self.assertTrue(asyncio.run(guard_bot.is_group_admin(message)))
        message.bot.get_chat_member.assert_awaited_once_with(-100123, 42)


if __name__ == "__main__":
    unittest.main()
