"""Focused safety tests for MLBB GUARD moderation commands."""
import asyncio
import sqlite3
import unittest
from types import SimpleNamespace
from unittest import mock

from aiogram import Bot

from app import guard_bot


class GuardModerationCommandTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        dispatcher = guard_bot.build_dispatcher(
            Bot(token="123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi")
        )
        cls.handlers = {
            handler.callback.__name__: handler.callback
            for handler in dispatcher.message_handlers.handlers
        }

    def make_message(self, command, target, args="", reply_sender_chat=None):
        bot = SimpleNamespace(
            id=999,
            get_chat_member=mock.AsyncMock(),
            get_chat=mock.AsyncMock(return_value=SimpleNamespace(permissions=None)),
            restrict_chat_member=mock.AsyncMock(),
            ban_chat_member=mock.AsyncMock(),
            unban_chat_member=mock.AsyncMock(),
        )
        message = SimpleNamespace(
            chat=SimpleNamespace(id=-100123, title="Test", type="supergroup"),
            from_user=SimpleNamespace(id=55),
            bot=bot,
            reply_to_message=SimpleNamespace(from_user=target, sender_chat=reply_sender_chat),
            reply=mock.AsyncMock(),
            get_args=lambda: args,
            get_command=lambda: "/" + command,
        )
        return message

    def run_with_admin(self, handler_name, message):
        async def run():
            with mock.patch.object(
                guard_bot, "require_admin", new=mock.AsyncMock(return_value=True)
            ), mock.patch.object(guard_bot, "safe_log_action"):
                await self.handlers[handler_name](message)
        asyncio.run(run())

    def test_mute_fails_closed_when_telegram_cannot_verify_target(self):
        class TelegramUnavailable(Exception):
            pass

        target = SimpleNamespace(id=77, is_bot=False, full_name="Member")
        message = self.make_message("mute", target, "10m")
        message.bot.get_chat_member.side_effect = TelegramUnavailable("offline")

        with mock.patch.object(guard_bot, "TelegramAPIError", TelegramUnavailable):
            self.run_with_admin("mute_user", message)

        message.bot.restrict_chat_member.assert_not_awaited()
        message.reply.assert_awaited_once()

    def test_mute_refuses_group_administrator(self):
        target = SimpleNamespace(id=77, is_bot=False, full_name="Admin")
        message = self.make_message("mute", target, "10m")
        message.bot.get_chat_member.return_value = SimpleNamespace(status="administrator")

        self.run_with_admin("mute_user", message)

        message.bot.restrict_chat_member.assert_not_awaited()
        message.reply.assert_awaited_once()

    def test_mute_refuses_departed_member(self):
        target = SimpleNamespace(id=77, is_bot=False, full_name="Former member")
        message = self.make_message("mute", target, "10m")
        message.bot.get_chat_member.return_value = SimpleNamespace(
            status="left", is_member=False
        )

        self.run_with_admin("mute_user", message)

        message.bot.restrict_chat_member.assert_not_awaited()
        message.reply.assert_awaited_once()

    def test_ban_refuses_existing_group_administrator(self):
        target = SimpleNamespace(id=77, is_bot=False, full_name="Admin")
        message = self.make_message("ban", target)
        message.bot.get_chat_member.return_value = SimpleNamespace(status="creator")

        self.run_with_admin("ban_user", message)

        message.bot.ban_chat_member.assert_not_awaited()
        message.reply.assert_awaited_once()

    def test_ban_refuses_user_already_banned(self):
        target = SimpleNamespace(id=77, is_bot=False, full_name="Banned")
        message = self.make_message("ban", target)
        message.bot.get_chat_member.return_value = SimpleNamespace(status="kicked")

        self.run_with_admin("ban_user", message)

        message.bot.ban_chat_member.assert_not_awaited()
        message.reply.assert_awaited_once()

    def test_ban_refuses_departed_member(self):
        target = SimpleNamespace(id=77, is_bot=False, full_name="Former member")
        message = self.make_message("ban", target)
        message.bot.get_chat_member.return_value = SimpleNamespace(
            status="left", is_member=False
        )

        self.run_with_admin("ban_user", message)

        message.bot.ban_chat_member.assert_not_awaited()
        message.reply.assert_awaited_once()

    def test_unmute_fails_closed_when_group_default_permissions_are_missing(self):
        target = SimpleNamespace(id=77, is_bot=False, full_name="Member")
        message = self.make_message("unmute", target)
        message.bot.get_chat_member.return_value = SimpleNamespace(
            status="member", is_member=True
        )
        message.bot.get_chat.return_value = SimpleNamespace(permissions=None)

        self.run_with_admin("unmute_user", message)

        message.bot.restrict_chat_member.assert_not_awaited()
        message.reply.assert_awaited_once()
        self.assertIn("مجوزهای پیش‌فرض", message.reply.await_args.args[0])

    def test_unmute_refuses_partial_modern_group_permissions(self):
        target = SimpleNamespace(id=77, is_bot=False, full_name="Member")
        message = self.make_message("unmute", target)
        message.bot.get_chat_member.return_value = SimpleNamespace(
            status="member", is_member=True
        )
        message.bot.get_chat.return_value = SimpleNamespace(
            permissions=SimpleNamespace(
                can_send_messages=True,
                can_send_polls=True,
                can_send_other_messages=True,
                can_add_web_page_previews=True,
                can_send_audios=True,
                can_send_documents=False,
                can_send_photos=True,
                can_send_videos=False,
                can_send_video_notes=True,
                # Telegram response is incomplete: voice-note permission absent.
            )
        )

        self.run_with_admin("unmute_user", message)

        message.bot.restrict_chat_member.assert_not_awaited()
        message.reply.assert_awaited_once()
        self.assertIn("مجوزهای پیش‌فرض", message.reply.await_args.args[0])

    def test_unban_refuses_user_who_is_not_banned(self):
        target = SimpleNamespace(id=77, is_bot=False, full_name="Member")
        message = self.make_message("unban", target)
        message.bot.get_chat_member.return_value = SimpleNamespace(status="member")

        self.run_with_admin("unban_user", message)

        message.bot.unban_chat_member.assert_not_awaited()
        message.reply.assert_awaited_once()

    def test_unban_refuses_group_administrator(self):
        target = SimpleNamespace(id=77, is_bot=False, full_name="Admin")
        message = self.make_message("unban", target)
        message.bot.get_chat_member.return_value = SimpleNamespace(status="administrator")

        self.run_with_admin("unban_user", message)

        message.bot.unban_chat_member.assert_not_awaited()
        message.reply.assert_awaited_once()


    def test_mute_refuses_bot_and_commanding_admin(self):
        for target in (
            SimpleNamespace(id=77, is_bot=True, full_name="Bot"),
            SimpleNamespace(id=55, is_bot=False, full_name="Commanding admin"),
        ):
            with self.subTest(target=target.full_name):
                message = self.make_message("mute", target, "10m")
                self.run_with_admin("mute_user", message)
                message.bot.get_chat_member.assert_not_awaited()
                message.bot.restrict_chat_member.assert_not_awaited()
                message.reply.assert_awaited_once()

    def test_ban_refuses_bot_and_commanding_admin(self):
        for target in (
            SimpleNamespace(id=77, is_bot=True, full_name="Bot"),
            SimpleNamespace(id=55, is_bot=False, full_name="Commanding admin"),
        ):
            with self.subTest(target=target.full_name):
                message = self.make_message("ban", target)
                self.run_with_admin("ban_user", message)
                message.bot.get_chat_member.assert_not_awaited()
                message.bot.ban_chat_member.assert_not_awaited()
                message.reply.assert_awaited_once()

    def test_unban_refuses_bot_and_commanding_admin(self):
        for target in (
            SimpleNamespace(id=77, is_bot=True, full_name="Bot"),
            SimpleNamespace(id=55, is_bot=False, full_name="Commanding admin"),
        ):
            with self.subTest(target=target.full_name):
                message = self.make_message("unban", target)
                self.run_with_admin("unban_user", message)
                message.bot.get_chat_member.assert_not_awaited()
                message.bot.unban_chat_member.assert_not_awaited()
                message.reply.assert_awaited_once()



    def test_warn_reports_database_failure_without_claiming_success(self):
        target = SimpleNamespace(id=77, is_bot=False, full_name="Member")
        message = self.make_message("warn", target, "test reason")
        message.bot.get_chat_member.return_value = SimpleNamespace(
            status="member", is_member=True
        )
        async def run():
            with mock.patch.object(
                guard_bot, "require_admin", new=mock.AsyncMock(return_value=True)
            ), mock.patch.object(
                guard_bot, "add_warning", side_effect=sqlite3.OperationalError("disk error")
            ):
                await self.handlers["warn_user"](message)
        asyncio.run(run())
        message.reply.assert_awaited_once()
        self.assertIn("ثبت اخطار", message.reply.await_args.args[0])
        self.assertNotIn("به Member اخطار داده شد", message.reply.await_args.args[0])

    def test_clearwarns_reports_database_failure(self):
        target = SimpleNamespace(id=77, is_bot=False, full_name="Member")
        message = self.make_message("clearwarns", target)
        async def run():
            with mock.patch.object(
                guard_bot, "require_admin", new=mock.AsyncMock(return_value=True)
            ), mock.patch.object(
                guard_bot, "clear_warnings", side_effect=sqlite3.OperationalError("disk error")
            ):
                await self.handlers["warning_management"](message)
        asyncio.run(run())
        message.reply.assert_awaited_once()
        self.assertIn("پاک‌کردن سوابق", message.reply.await_args.args[0])

    def test_warns_reports_database_read_failure(self):
        target = SimpleNamespace(id=77, is_bot=False, full_name="Member")
        message = self.make_message("warns", target)
        async def run():
            with mock.patch.object(
                guard_bot, "require_admin", new=mock.AsyncMock(return_value=True)
            ), mock.patch.object(
                guard_bot, "count_warnings", side_effect=sqlite3.OperationalError("disk error")
            ):
                await self.handlers["warning_management"](message)
        asyncio.run(run())
        message.reply.assert_awaited_once()
        self.assertIn("خواندن سوابق", message.reply.await_args.args[0])


    def test_warning_commands_refuse_anonymous_reply_without_user_id(self):
        for command, handler_name in (
            ("warn", "warn_user"),
            ("warns", "warning_management"),
            ("clearwarns", "warning_management"),
        ):
            with self.subTest(command=command):
                message = self.make_message(command, None)
                async def run():
                    with mock.patch.object(
                        guard_bot, "require_admin",
                        new=mock.AsyncMock(return_value=True)
                    ), mock.patch.object(guard_bot, "add_warning") as add_warning, \
                       mock.patch.object(guard_bot, "count_warnings") as count_warnings, \
                       mock.patch.object(guard_bot, "clear_warnings") as clear_warnings:
                        await self.handlers[handler_name](message)
                        add_warning.assert_not_called()
                        count_warnings.assert_not_called()
                        clear_warnings.assert_not_called()
                asyncio.run(run())
                message.bot.get_chat_member.assert_not_awaited()
                message.reply.assert_awaited_once()


    def test_member_moderation_refuses_sender_chat_even_with_compatibility_user(self):
        target = SimpleNamespace(id=108796882, is_bot=False, full_name="Compatibility user")
        sender_chat = SimpleNamespace(id=-100777)
        cases = (
            ("warn", "warn_user", "10m"),
            ("warns", "warning_management", ""),
            ("clearwarns", "warning_management", ""),
            ("mute", "mute_user", "10m"),
            ("unmute", "unmute_user", ""),
            ("ban", "ban_user", ""),
            ("unban", "unban_user", ""),
        )
        for command, handler_name, args in cases:
            with self.subTest(command=command):
                message = self.make_message(
                    command, target, args, reply_sender_chat=sender_chat
                )
                async def run():
                    with mock.patch.object(
                        guard_bot, "require_admin",
                        new=mock.AsyncMock(return_value=True)
                    ), mock.patch.object(guard_bot, "add_warning") as add_warning, \
                       mock.patch.object(guard_bot, "count_warnings") as count_warnings, \
                       mock.patch.object(guard_bot, "clear_warnings") as clear_warnings:
                        await self.handlers[handler_name](message)
                        add_warning.assert_not_called()
                        count_warnings.assert_not_called()
                        clear_warnings.assert_not_called()
                asyncio.run(run())
                message.bot.get_chat_member.assert_not_awaited()
                message.bot.restrict_chat_member.assert_not_awaited()
                message.bot.ban_chat_member.assert_not_awaited()
                message.bot.unban_chat_member.assert_not_awaited()
                message.reply.assert_awaited_once()

if __name__ == "__main__":
    unittest.main()
