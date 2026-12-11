"""Security regression tests for PLAYER administrator identity checks."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram.utils.exceptions import TelegramAPIError

from app import group_access, player_bot


class PlayerGroupAdminIdentityTests(unittest.TestCase):
    def _message(self, sender_chat=None, from_user=None, member_status=None):
        bot = SimpleNamespace(
            get_chat_member=AsyncMock(
                return_value=SimpleNamespace(status=member_status)
            )
        )
        return SimpleNamespace(
            chat=SimpleNamespace(id=-1001, type="supergroup"),
            sender_chat=sender_chat,
            from_user=from_user,
            bot=bot,
        )

    def test_anonymous_group_admin_is_accepted_only_for_same_group_sender_chat(self):
        message = self._message(
            sender_chat=SimpleNamespace(id=-1001),
            from_user=None,
        )
        with patch.object(group_access, "ALLOWED_GROUP_IDS", frozenset({-1001})):
            self.assertTrue(asyncio.run(player_bot.is_group_admin(message)))
        message.sender_chat.id = -2002
        with patch.object(group_access, "ALLOWED_GROUP_IDS", frozenset({-1001})):
            self.assertFalse(asyncio.run(player_bot.is_group_admin(message)))

    def test_channel_sender_cannot_inherit_admin_from_compatibility_user(self):
        message = self._message(
            sender_chat=SimpleNamespace(id=-2002),
            from_user=SimpleNamespace(id=77),
            member_status="administrator",
        )
        with patch.object(group_access, "ALLOWED_GROUP_IDS", frozenset({-1001})):
            self.assertFalse(asyncio.run(player_bot.is_group_admin(message)))
        message.bot.get_chat_member.assert_not_awaited()

    def test_personal_group_administrator_is_verified_with_telegram(self):
        message = self._message(
            from_user=SimpleNamespace(id=77),
            member_status="administrator",
        )
        with patch.object(group_access, "ALLOWED_GROUP_IDS", frozenset({-1001})):
            self.assertTrue(asyncio.run(player_bot.is_group_admin(message)))
        message.bot.get_chat_member.assert_awaited_once_with(-1001, 77)

    def test_personal_member_is_not_treated_as_administrator(self):
        message = self._message(
            from_user=SimpleNamespace(id=77),
            member_status="member",
        )
        with patch.object(group_access, "ALLOWED_GROUP_IDS", frozenset({-1001})):
            self.assertFalse(asyncio.run(player_bot.is_group_admin(message)))

    def test_telegram_lookup_failure_fails_closed(self):
        message = self._message(from_user=SimpleNamespace(id=77))
        message.bot.get_chat_member.side_effect = TelegramAPIError("lookup failed")
        with patch.object(group_access, "ALLOWED_GROUP_IDS", frozenset({-1001})):
            self.assertFalse(asyncio.run(player_bot.is_group_admin(message)))

    def test_private_chat_is_never_an_admin_context(self):
        message = self._message(from_user=SimpleNamespace(id=77), member_status="creator")
        message.chat.type = "private"
        with patch.object(group_access, "ALLOWED_GROUP_IDS", frozenset({-1001})):
            self.assertFalse(asyncio.run(player_bot.is_group_admin(message)))
        message.bot.get_chat_member.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
