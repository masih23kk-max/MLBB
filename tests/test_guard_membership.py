"""Tests for member status and safe administrator verification."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest import mock

from app import guard_bot
from app.guard_bot import (
    get_moderation_actor_id,
    is_active_group_member,
    is_banned_group_member,
)


class ModerationActorIdTests(unittest.TestCase):
    def test_sender_chat_is_preserved_as_origin_when_present(self):
        message = SimpleNamespace(
            from_user=SimpleNamespace(id=123),
            sender_chat=SimpleNamespace(id=-1001),
        )
        self.assertEqual(get_moderation_actor_id(message), -1001)

    def test_uses_sender_chat_id_for_channel_posts(self):
        message = SimpleNamespace(from_user=None, sender_chat=SimpleNamespace(id=-1001))
        self.assertEqual(get_moderation_actor_id(message), -1001)

    def test_returns_none_without_an_actor(self):
        self.assertIsNone(get_moderation_actor_id(
            SimpleNamespace(from_user=None, sender_chat=None)
        ))


class BannedGroupMemberTests(unittest.TestCase):
    def test_only_kicked_status_is_banned(self):
        self.assertTrue(is_banned_group_member(SimpleNamespace(status="kicked")))
        for status in ("member", "restricted", "left", "administrator", "creator"):
            with self.subTest(status=status):
                self.assertFalse(is_banned_group_member(SimpleNamespace(status=status)))


class ActiveGroupMemberTests(unittest.TestCase):
    def test_regular_member_is_active(self):
        self.assertTrue(is_active_group_member(SimpleNamespace(status="member")))

    def test_restricted_member_is_active_only_when_still_in_group(self):
        self.assertTrue(is_active_group_member(
            SimpleNamespace(status="restricted", is_member=True)
        ))
        self.assertFalse(is_active_group_member(
            SimpleNamespace(status="restricted", is_member=False)
        ))

    def test_left_and_kicked_users_are_not_active(self):
        for status in ("left", "kicked", "administrator", "creator"):
            with self.subTest(status=status):
                self.assertFalse(is_active_group_member(
                    SimpleNamespace(status=status, is_member=True)
                ))


class AdminVerificationTests(unittest.TestCase):
    def test_admin_check_fails_closed_when_telegram_lookup_fails(self):
        class TelegramUnavailable(Exception):
            pass

        async def run():
            message = SimpleNamespace(
                chat=SimpleNamespace(type="supergroup", id=-1001),
                from_user=SimpleNamespace(id=55),
                bot=SimpleNamespace(
                    get_chat_member=mock.AsyncMock(
                        side_effect=TelegramUnavailable("offline")
                    )
                ),
            )
            with mock.patch.object(guard_bot, "TelegramAPIError", TelegramUnavailable):
                self.assertFalse(await guard_bot.is_group_admin(message))

        asyncio.run(run())

    def test_automatic_filter_skips_deletion_when_admin_lookup_fails(self):
        class TelegramUnavailable(Exception):
            pass

        async def run():
            message = SimpleNamespace(
                chat=SimpleNamespace(type="supergroup", id=-1001),
                from_user=SimpleNamespace(id=55),
                sender_chat=None,
                bot=SimpleNamespace(
                    get_chat_member=mock.AsyncMock(
                        side_effect=TelegramUnavailable("offline")
                    )
                ),
            )
            with mock.patch.object(guard_bot, "TelegramAPIError", TelegramUnavailable):
                with self.assertLogs("app.guard_bot", level="WARNING"):
                    self.assertIsNone(await guard_bot.is_sender_admin(message))

        asyncio.run(run())

    def test_anonymous_group_sender_is_exempt_but_other_channel_is_not(self):
        async def run():
            bot = SimpleNamespace()
            group_message = SimpleNamespace(
                chat=SimpleNamespace(id=-1001),
                sender_chat=SimpleNamespace(id=-1001),
                from_user=None,
                bot=bot,
            )
            channel_message = SimpleNamespace(
                chat=SimpleNamespace(id=-1001),
                sender_chat=SimpleNamespace(id=-2002),
                from_user=None,
                bot=bot,
            )
            self.assertTrue(await guard_bot.is_sender_admin(group_message))
            self.assertFalse(await guard_bot.is_sender_admin(channel_message))

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
