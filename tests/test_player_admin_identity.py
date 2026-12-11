"""Tests for PLAYER group-admin identity and attributable queue requests."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest import mock

from aiogram.utils.exceptions import TelegramAPIError

from app import player_bot


class PlayerAdminIdentityTests(unittest.TestCase):
    def make_message(self, sender_chat=None, from_user=None):
        return SimpleNamespace(
            chat=SimpleNamespace(id=-100123, type="supergroup"),
            sender_chat=sender_chat,
            from_user=from_user,
            bot=SimpleNamespace(get_chat_member=mock.AsyncMock()),
        )

    def test_anonymous_group_admin_is_recognized(self):
        message = self.make_message(
            sender_chat=SimpleNamespace(id=-100123),
            from_user=SimpleNamespace(id=108796882),
        )

        async def run():
            with mock.patch.object(player_bot, "is_allowed_group", return_value=True):
                self.assertTrue(await player_bot.is_group_admin(message))
            message.bot.get_chat_member.assert_not_awaited()

        asyncio.run(run())

    def test_channel_sender_chat_is_not_an_admin(self):
        message = self.make_message(
            sender_chat=SimpleNamespace(id=-100999),
            from_user=SimpleNamespace(id=55),
        )

        async def run():
            with mock.patch.object(player_bot, "is_allowed_group", return_value=True):
                self.assertFalse(await player_bot.is_group_admin(message))
            message.bot.get_chat_member.assert_not_awaited()

        asyncio.run(run())

    def test_regular_telegram_admin_is_verified(self):
        message = self.make_message(from_user=SimpleNamespace(id=55))
        message.bot.get_chat_member.return_value = SimpleNamespace(
            status="administrator"
        )

        async def run():
            with mock.patch.object(player_bot, "is_allowed_group", return_value=True):
                self.assertTrue(await player_bot.is_group_admin(message))
            message.bot.get_chat_member.assert_awaited_once_with(-100123, 55)

        asyncio.run(run())

    def test_regular_member_is_not_an_admin(self):
        message = self.make_message(from_user=SimpleNamespace(id=55))
        message.bot.get_chat_member.return_value = SimpleNamespace(status="member")

        async def run():
            with mock.patch.object(player_bot, "is_allowed_group", return_value=True):
                self.assertFalse(await player_bot.is_group_admin(message))

        asyncio.run(run())

    def test_missing_sender_identity_is_not_an_admin(self):
        message = self.make_message()

        async def run():
            with mock.patch.object(player_bot, "is_allowed_group", return_value=True):
                self.assertFalse(await player_bot.is_group_admin(message))
            message.bot.get_chat_member.assert_not_awaited()

        asyncio.run(run())

    def test_telegram_lookup_failure_denies_admin_privileges(self):
        message = self.make_message(from_user=SimpleNamespace(id=55))
        message.bot.get_chat_member.side_effect = TelegramAPIError("temporary")

        async def run():
            with mock.patch.object(player_bot, "is_allowed_group", return_value=True):
                self.assertFalse(await player_bot.is_group_admin(message))

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
