"""Tests for Telegram group-admin identity, including anonymous admins."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest import mock

from app import guard_bot


class GroupAdminIdentityTests(unittest.TestCase):
    def make_message(self, sender_chat=None, from_user=None):
        return SimpleNamespace(
            chat=SimpleNamespace(id=-100123, type="supergroup"),
            sender_chat=sender_chat,
            from_user=from_user,
            bot=SimpleNamespace(get_chat_member=mock.AsyncMock()),
        )

    def test_anonymous_group_admin_is_recognized_from_group_sender_chat(self):
        message = self.make_message(
            sender_chat=SimpleNamespace(id=-100123),
            from_user=SimpleNamespace(id=108796882),
        )

        async def run():
            with mock.patch.object(guard_bot, "is_allowed_group", return_value=True):
                result = await guard_bot.is_group_admin(message)
            self.assertTrue(result)
            message.bot.get_chat_member.assert_not_awaited()

        asyncio.run(run())

    def test_channel_sender_chat_does_not_inherit_group_admin_privileges(self):
        message = self.make_message(
            sender_chat=SimpleNamespace(id=-100999),
            # Telegram may include a compatibility user; it is not the
            # authenticated identity of a message sent on behalf of a channel.
            from_user=SimpleNamespace(id=55),
        )

        async def run():
            with mock.patch.object(guard_bot, "is_allowed_group", return_value=True):
                result = await guard_bot.is_group_admin(message)
            self.assertFalse(result)
            message.bot.get_chat_member.assert_not_awaited()

        asyncio.run(run())

    def test_regular_user_admin_status_is_checked_with_telegram(self):
        message = self.make_message(
            from_user=SimpleNamespace(id=55),
        )
        message.bot.get_chat_member.return_value = SimpleNamespace(
            status="administrator"
        )

        async def run():
            with mock.patch.object(guard_bot, "is_allowed_group", return_value=True):
                result = await guard_bot.is_group_admin(message)
            self.assertTrue(result)
            message.bot.get_chat_member.assert_awaited_once_with(-100123, 55)

        asyncio.run(run())

    def test_regular_member_is_not_admin(self):
        message = self.make_message(
            from_user=SimpleNamespace(id=55),
        )
        message.bot.get_chat_member.return_value = SimpleNamespace(status="member")

        async def run():
            with mock.patch.object(guard_bot, "is_allowed_group", return_value=True):
                result = await guard_bot.is_group_admin(message)
            self.assertFalse(result)

        asyncio.run(run())

    def test_moderation_audit_actor_uses_anonymous_group_identity(self):
        message = self.make_message(
            sender_chat=SimpleNamespace(id=-100123),
            from_user=SimpleNamespace(id=108796882),
        )
        self.assertEqual(guard_bot.get_moderation_actor_id(message), -100123)

    def test_moderation_filter_accepts_anonymous_group_admin(self):
        message = self.make_message(sender_chat=SimpleNamespace(id=-100123))
        async def run():
            result = await guard_bot.is_sender_admin(message)
            self.assertTrue(result)
            message.bot.get_chat_member.assert_not_awaited()
        asyncio.run(run())

    def test_moderation_filter_does_not_exempt_channel_sender_chat(self):
        message = self.make_message(
            sender_chat=SimpleNamespace(id=-100999),
            from_user=SimpleNamespace(id=55),
        )
        async def run():
            result = await guard_bot.is_sender_admin(message)
            self.assertFalse(result)
            message.bot.get_chat_member.assert_not_awaited()
        asyncio.run(run())

    def test_moderation_filter_supports_messages_without_sender_chat_attribute(self):
        message = SimpleNamespace(
            chat=SimpleNamespace(id=-100123, type="supergroup"),
            from_user=SimpleNamespace(id=55),
            bot=SimpleNamespace(get_chat_member=mock.AsyncMock(
                return_value=SimpleNamespace(status="administrator")
            )),
        )
        async def run():
            result = await guard_bot.is_sender_admin(message)
            self.assertTrue(result)
            message.bot.get_chat_member.assert_awaited_once_with(-100123, 55)
        asyncio.run(run())


    def test_telegram_lookup_failure_does_not_grant_group_admin_access(self):
        message = self.make_message(from_user=SimpleNamespace(id=55))
        message.bot.get_chat_member.side_effect = guard_bot.TelegramAPIError(
            "lookup failed"
        )

        async def run():
            with mock.patch.object(guard_bot, "is_allowed_group", return_value=True):
                result = await guard_bot.is_group_admin(message)
            self.assertFalse(result)
            message.bot.get_chat_member.assert_awaited_once_with(-100123, 55)

        asyncio.run(run())

    def test_private_chat_is_not_a_group_admin_context(self):
        message = self.make_message(from_user=SimpleNamespace(id=55))
        message.chat.type = "private"

        async def run():
            with mock.patch.object(guard_bot, "is_allowed_group", return_value=True):
                result = await guard_bot.is_group_admin(message)
            self.assertFalse(result)
            message.bot.get_chat_member.assert_not_awaited()

        asyncio.run(run())

    def test_non_allowlisted_group_is_not_an_admin_context(self):
        message = self.make_message(from_user=SimpleNamespace(id=55))

        async def run():
            with mock.patch.object(guard_bot, "is_allowed_group", return_value=False):
                result = await guard_bot.is_group_admin(message)
            self.assertFalse(result)
            message.bot.get_chat_member.assert_not_awaited()

        asyncio.run(run())


    def test_moderation_filter_skips_destructive_checks_when_admin_lookup_fails(self):
        message = self.make_message(from_user=SimpleNamespace(id=55))
        message.bot.get_chat_member.side_effect = guard_bot.TelegramAPIError(
            "temporary Telegram outage"
        )

        async def run():
            # Deliberate safety trade-off: command authorization fails closed,
            # while automatic moderation avoids deleting an administrator's
            # messages when Telegram cannot verify the sender's role.
            result = await guard_bot.is_sender_admin(message)
            self.assertTrue(result)
            message.bot.get_chat_member.assert_awaited_once_with(-100123, 55)

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
