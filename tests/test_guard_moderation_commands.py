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
            handler.handler.__name__: handler.handler
            for handler in dispatcher.message_handlers.handlers
        }

    def setUp(self):
        self._allowed_group_patcher = mock.patch.object(
            guard_bot, "is_allowed_group", return_value=True
        )
        self._allowed_group_patcher.start()

    def tearDown(self):
        self._allowed_group_patcher.stop()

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
            status="restricted", is_member=True
        )
        message.bot.get_chat.return_value = SimpleNamespace(permissions=None)

        with mock.patch.object(guard_bot, "get_mute_permissions", return_value=None):
            self.run_with_admin("unmute_user", message)

        message.bot.restrict_chat_member.assert_not_awaited()
        message.reply.assert_awaited_once()
        self.assertIn("سابقه امن", message.reply.await_args.args[0])

    def test_unmute_refuses_partial_modern_group_permissions(self):
        target = SimpleNamespace(id=77, is_bot=False, full_name="Member")
        message = self.make_message("unmute", target)
        message.bot.get_chat_member.return_value = SimpleNamespace(
            status="restricted", is_member=True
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

        with mock.patch.object(guard_bot, "get_mute_permissions", return_value=None):
            self.run_with_admin("unmute_user", message)

        message.bot.restrict_chat_member.assert_not_awaited()
        message.reply.assert_awaited_once()
        self.assertIn("سابقه امن", message.reply.await_args.args[0])

    def test_unmute_verifies_success_after_ambiguous_telegram_response(self):
        class TelegramUnavailable(Exception):
            pass

        target = SimpleNamespace(id=77, is_bot=False, full_name="Member")
        message = self.make_message("unmute", target)
        permissions = {
            "can_send_messages": True,
            "can_send_polls": True,
            "can_send_other_messages": True,
            "can_add_web_page_previews": True,
            "can_send_audios": True,
            "can_send_documents": True,
            "can_send_photos": True,
            "can_send_videos": True,
            "can_send_video_notes": True,
            "can_send_voice_notes": True,
        }
        message.bot.get_chat_member.side_effect = [
            SimpleNamespace(status="restricted", is_member=True),
            SimpleNamespace(status="member", is_member=True),
        ]
        message.bot.restrict_chat_member.side_effect = TelegramUnavailable("timeout")

        async def run():
            with mock.patch.object(
                guard_bot, "TelegramAPIError", TelegramUnavailable
            ), mock.patch.object(
                guard_bot, "require_admin", new=mock.AsyncMock(return_value=True)
            ), mock.patch.object(
                guard_bot, "get_mute_permissions", return_value=permissions
            ), mock.patch.object(
                guard_bot, "delete_mute_permissions", return_value=1
            ) as delete_snapshot, mock.patch.object(
                guard_bot, "safe_log_action", return_value=True
            ):
                await self.handlers["unmute_user"](message)
                delete_snapshot.assert_called_once_with(message.chat.id, target.id)

        asyncio.run(run())
        self.assertIn("بازگردانی دسترسی‌های قبلی با بررسی مجدد تأیید شد", message.reply.await_args.args[0])

    def test_unmute_keeps_snapshot_when_ambiguous_result_is_not_confirmed(self):
        class TelegramUnavailable(Exception):
            pass

        target = SimpleNamespace(id=77, is_bot=False, full_name="Member")
        message = self.make_message("unmute", target)
        permissions = {
            "can_send_messages": True,
            "can_send_polls": True,
            "can_send_other_messages": True,
            "can_add_web_page_previews": True,
            "can_send_audios": True,
            "can_send_documents": True,
            "can_send_photos": True,
            "can_send_videos": True,
            "can_send_video_notes": True,
            "can_send_voice_notes": True,
        }
        message.bot.get_chat_member.side_effect = [
            SimpleNamespace(status="restricted", is_member=True),
            SimpleNamespace(status="restricted", is_member=True,
                can_send_messages=False, can_send_polls=True,
                can_send_other_messages=True, can_add_web_page_previews=True,
                can_send_audios=True, can_send_documents=True,
                can_send_photos=True, can_send_videos=True,
                can_send_video_notes=True, can_send_voice_notes=True),
        ]
        message.bot.restrict_chat_member.side_effect = TelegramUnavailable("timeout")

        async def run():
            with mock.patch.object(
                guard_bot, "TelegramAPIError", TelegramUnavailable
            ), mock.patch.object(
                guard_bot, "require_admin", new=mock.AsyncMock(return_value=True)
            ), mock.patch.object(
                guard_bot, "get_mute_permissions", return_value=permissions
            ), mock.patch.object(
                guard_bot, "delete_mute_permissions"
            ) as delete_snapshot:
                await self.handlers["unmute_user"](message)
                delete_snapshot.assert_not_called()

        asyncio.run(run())
        self.assertIn("سابقه امن حفظ شد", message.reply.await_args.args[0])

    def test_unmute_precheck_failure_sends_no_restriction_request(self):
        class TelegramUnavailable(Exception):
            pass

        target = SimpleNamespace(id=77, is_bot=False, full_name="Member")
        message = self.make_message("unmute", target)
        message.bot.get_chat_member.side_effect = TelegramUnavailable("offline")

        async def run():
            with mock.patch.object(
                guard_bot, "TelegramAPIError", TelegramUnavailable
            ), mock.patch.object(
                guard_bot, "require_admin", new=mock.AsyncMock(return_value=True)
            ):
                await self.handlers["unmute_user"](message)

        asyncio.run(run())
        message.bot.restrict_chat_member.assert_not_awaited()
        self.assertIn("هیچ درخواست رفع سکوتی ارسال نشد", message.reply.await_args.args[0])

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


    def make_command_message(self, command, args=""):
        message = self.make_message(command, None, args)
        message.reply_to_message = None
        return message

    def test_toggle_reports_database_initialization_failure(self):
        message = self.make_command_message("antilink_on")
        async def run():
            with mock.patch.object(
                guard_bot, "require_admin", new=mock.AsyncMock(return_value=True)
            ), mock.patch.object(
                guard_bot, "ensure_group", side_effect=sqlite3.OperationalError("disk error")
            ), mock.patch.object(guard_bot, "set_setting") as set_setting:
                await self.handlers["toggle_settings"](message)
                set_setting.assert_not_called()
        asyncio.run(run())
        message.reply.assert_awaited_once()
        self.assertIn("پایگاه‌داده", message.reply.await_args.args[0])

    def test_toggle_does_not_claim_success_when_setting_save_fails(self):
        message = self.make_command_message("antilink_on")
        async def run():
            with mock.patch.object(
                guard_bot, "require_admin", new=mock.AsyncMock(return_value=True)
            ), mock.patch.object(guard_bot, "ensure_group"), mock.patch.object(
                guard_bot, "set_setting", side_effect=sqlite3.OperationalError("disk error")
            ), mock.patch.object(guard_bot, "safe_log_action") as log_action:
                await self.handlers["toggle_settings"](message)
                log_action.assert_not_called()
        asyncio.run(run())
        message.reply.assert_awaited_once()
        self.assertIn("ذخیره تنظیمات انجام نشد", message.reply.await_args.args[0])
        self.assertNotIn("روشن شد", message.reply.await_args.args[0])

    def test_words_reports_database_read_failure(self):
        message = self.make_command_message("words")
        async def run():
            with mock.patch.object(
                guard_bot, "require_admin", new=mock.AsyncMock(return_value=True)
            ), mock.patch.object(guard_bot, "ensure_group"), mock.patch.object(
                guard_bot, "list_blocked_words",
                side_effect=sqlite3.OperationalError("disk error")
            ):
                await self.handlers["manage_blocked_words"](message)
        asyncio.run(run())
        message.reply.assert_awaited_once()
        self.assertIn("خواندن فهرست", message.reply.await_args.args[0])

    def test_words_reads_full_supported_list_and_discloses_truncation(self):
        message = self.make_command_message("words")
        many_words = ["blocked-word-{}-{}".format(index, "x" * 55) for index in range(100)]

        async def run():
            with mock.patch.object(
                guard_bot, "require_admin", new=mock.AsyncMock(return_value=True)
            ), mock.patch.object(guard_bot, "ensure_group"), mock.patch.object(
                guard_bot, "list_blocked_words", return_value=many_words
            ) as list_words:
                await self.handlers["manage_blocked_words"](message)
                list_words.assert_called_once_with(message.chat.id, limit=1000)

        asyncio.run(run())
        response = message.reply.await_args.args[0]
        self.assertIn("ادامه فهرست", response)
        self.assertLessEqual(len(response.encode("utf-16-le")) // 2, 3500)

    def test_addword_reports_database_write_failure_without_success_claim(self):
        message = self.make_command_message("addword", "blocked phrase")
        async def run():
            with mock.patch.object(
                guard_bot, "require_admin", new=mock.AsyncMock(return_value=True)
            ), mock.patch.object(guard_bot, "ensure_group"), mock.patch.object(
                guard_bot, "add_blocked_word",
                side_effect=sqlite3.OperationalError("disk error")
            ), mock.patch.object(guard_bot, "safe_log_action") as log_action:
                await self.handlers["manage_blocked_words"](message)
                log_action.assert_not_called()
        asyncio.run(run())
        message.reply.assert_awaited_once()
        self.assertIn("افزودن عبارت انجام نشد", message.reply.await_args.args[0])
        self.assertNotIn("اضافه شد", message.reply.await_args.args[0])

    def test_warning_limit_save_failure_keeps_old_value(self):
        message = self.make_command_message("warnlimit", "5")
        async def run():
            with mock.patch.object(
                guard_bot, "require_admin", new=mock.AsyncMock(return_value=True)
            ), mock.patch.object(guard_bot, "ensure_group"), mock.patch.object(
                guard_bot, "set_setting", side_effect=sqlite3.OperationalError("disk error")
            ), mock.patch.object(guard_bot, "safe_log_action") as log_action:
                await self.handlers["set_warning_limit"](message)
                log_action.assert_not_called()
        asyncio.run(run())
        message.reply.assert_awaited_once()
        self.assertIn("ذخیره سقف اخطار انجام نشد", message.reply.await_args.args[0])
        self.assertNotIn("روی 5 تنظیم شد", message.reply.await_args.args[0])

    def test_guard_status_reports_database_read_failure(self):
        message = self.make_command_message("guard_status")
        async def run():
            with mock.patch.object(
                guard_bot, "require_admin", new=mock.AsyncMock(return_value=True)
            ), mock.patch.object(guard_bot, "ensure_group"), mock.patch.object(
                guard_bot, "get_setting",
                side_effect=sqlite3.OperationalError("disk error")
            ):
                await self.handlers["guard_status"](message)
        asyncio.run(run())
        message.reply.assert_awaited_once()
        self.assertIn("خواندن وضعیت محافظت", message.reply.await_args.args[0])


    def test_guard_stats_reports_database_failure(self):
        message = self.make_command_message("guard_stats")
        async def run():
            with mock.patch.object(
                guard_bot, "require_admin", new=mock.AsyncMock(return_value=True)
            ), mock.patch.object(guard_bot, "ensure_group"), mock.patch.object(
                guard_bot, "get_group_stats",
                side_effect=sqlite3.OperationalError("disk error")
            ):
                await self.handlers["guard_stats"](message)
        asyncio.run(run())
        message.reply.assert_awaited_once()
        self.assertIn("خواندن آمار گروه", message.reply.await_args.args[0])

    def test_modlog_reports_database_read_failure(self):
        message = self.make_command_message("modlog", "10")
        async def run():
            with mock.patch.object(
                guard_bot, "require_admin", new=mock.AsyncMock(return_value=True)
            ), mock.patch.object(guard_bot, "ensure_group"), mock.patch.object(
                guard_bot, "get_moderation_log",
                side_effect=sqlite3.OperationalError("disk error")
            ):
                await self.handlers["show_moderation_log"](message)
        asyncio.run(run())
        message.reply.assert_awaited_once()
        self.assertIn("خواندن گزارش مدیریتی", message.reply.await_args.args[0])


    def make_automatic_message(self, content_type="text"):
        return SimpleNamespace(
            chat=SimpleNamespace(id=-100123, title="Test", type="supergroup"),
            from_user=SimpleNamespace(id=77, is_bot=False, full_name="Member"),
            sender_chat=None,
            text="ordinary message",
            caption="",
            entities=[],
            caption_entities=[],
            new_chat_members=[],
            reply=mock.AsyncMock(),
            bot=SimpleNamespace(delete_message=mock.AsyncMock()),
            content_type=content_type,
        )

    def test_text_moderation_fails_open_and_logs_when_database_is_unavailable(self):
        message = self.make_automatic_message()
        async def run():
            with mock.patch.object(
                guard_bot, "ensure_group",
                side_effect=sqlite3.OperationalError("disk error")
            ), mock.patch.object(guard_bot, "safe_delete", new=mock.AsyncMock()) as delete:
                await self.handlers["moderate_text"](message)
                delete.assert_not_awaited()
        with self.assertLogs(guard_bot.logger, level="ERROR"):
            asyncio.run(run())

    def test_media_moderation_fails_open_and_logs_when_database_is_unavailable(self):
        message = self.make_automatic_message("photo")
        async def run():
            with mock.patch.object(
                guard_bot, "ensure_group",
                side_effect=sqlite3.OperationalError("disk error")
            ), mock.patch.object(guard_bot, "safe_delete", new=mock.AsyncMock()) as delete:
                await self.handlers["moderate_media"](message)
                delete.assert_not_awaited()
        with self.assertLogs(guard_bot.logger, level="ERROR"):
            asyncio.run(run())

    def test_welcome_handler_does_not_send_welcome_when_database_is_unavailable(self):
        message = self.make_automatic_message()
        message.new_chat_members = [
            SimpleNamespace(is_bot=False, full_name="New member")
        ]
        async def run():
            with mock.patch.object(
                guard_bot, "ensure_group",
                side_effect=sqlite3.OperationalError("disk error")
            ):
                await self.handlers["new_members"](message)
        with self.assertLogs(guard_bot.logger, level="ERROR"):
            asyncio.run(run())
        message.reply.assert_not_awaited()


    def test_mute_keeps_snapshot_when_telegram_restriction_outcome_is_ambiguous(self):
        class TelegramUnavailable(Exception):
            pass

        target = SimpleNamespace(id=77, is_bot=False, full_name="Member")
        message = self.make_message("mute", target, "10m")
        message.bot.get_chat_member.return_value = SimpleNamespace(status="member")
        message.bot.restrict_chat_member.side_effect = TelegramUnavailable("timeout")

        async def run():
            with mock.patch.object(
                guard_bot, "TelegramAPIError", TelegramUnavailable
            ), mock.patch.object(guard_bot, "ensure_group"), mock.patch.object(
                guard_bot, "build_unmute_permissions", return_value={"can_send_messages": True}
            ), mock.patch.object(guard_bot, "save_mute_permissions") as save_snapshot, \
               mock.patch.object(guard_bot, "delete_mute_permissions") as delete_snapshot:
                await self.handlers["mute_user"](message)
                save_snapshot.assert_called_once_with(
                    message.chat.id, target.id, {"can_send_messages": True}
                )
                delete_snapshot.assert_not_called()

        with mock.patch.object(
            guard_bot, "require_admin", new=mock.AsyncMock(return_value=True)
        ), mock.patch.object(guard_bot, "safe_log_action"):
            asyncio.run(run())
        message.reply.assert_awaited_once()
        self.assertIn("پاسخ درخواست سکوت قطعی نبود", message.reply.await_args.args[0])

    def test_mute_keeps_snapshot_when_confirmation_reply_fails_after_success(self):
        class TelegramUnavailable(Exception):
            pass

        target = SimpleNamespace(id=77, is_bot=False, full_name="Member")
        message = self.make_message("mute", target, "10m")
        message.bot.get_chat_member.return_value = SimpleNamespace(status="member")
        message.reply.side_effect = [TelegramUnavailable("reply timeout"), None]

        async def run():
            with mock.patch.object(
                guard_bot, "TelegramAPIError", TelegramUnavailable
            ), mock.patch.object(guard_bot, "ensure_group"), mock.patch.object(
                guard_bot, "build_unmute_permissions", return_value={"can_send_messages": True}
            ), mock.patch.object(guard_bot, "save_mute_permissions") as save_snapshot, \
               mock.patch.object(guard_bot, "delete_mute_permissions") as delete_snapshot:
                await self.handlers["mute_user"](message)
                save_snapshot.assert_called_once()
                delete_snapshot.assert_not_called()

        with mock.patch.object(
            guard_bot, "require_admin", new=mock.AsyncMock(return_value=True)
        ), mock.patch.object(guard_bot, "safe_log_action"):
            asyncio.run(run())
        message.bot.restrict_chat_member.assert_awaited_once()
        self.assertEqual(message.reply.await_count, 1)
        self.assertIn("بی‌صدا شد", message.reply.await_args.args[0])


    def test_ban_confirms_applied_state_after_ambiguous_telegram_error(self):
        class TelegramUnavailable(Exception):
            pass

        target = SimpleNamespace(id=77, is_bot=False, full_name="Member")
        message = self.make_message("ban", target)
        message.bot.get_chat_member.side_effect = [
            SimpleNamespace(status="member"),
            SimpleNamespace(status="kicked"),
        ]
        message.bot.ban_chat_member.side_effect = TelegramUnavailable("timeout")

        async def run():
            with mock.patch.object(
                guard_bot, "TelegramAPIError", TelegramUnavailable
            ), mock.patch.object(
                guard_bot, "require_admin", new=mock.AsyncMock(return_value=True)
            ), mock.patch.object(guard_bot, "safe_log_action") as log_action:
                await self.handlers["ban_user"](message)
                log_action.assert_called_once()
                self.assertEqual(log_action.call_args.args[3], "ban")
        asyncio.run(run())
        self.assertIn("تأیید شد", message.reply.await_args.args[0])

    def test_unban_confirms_applied_state_after_ambiguous_telegram_error(self):
        class TelegramUnavailable(Exception):
            pass

        target = SimpleNamespace(id=77, is_bot=False, full_name="Member")
        message = self.make_message("unban", target)
        message.bot.get_chat_member.side_effect = [
            SimpleNamespace(status="kicked"),
            SimpleNamespace(status="left", is_member=False),
        ]
        message.bot.unban_chat_member.side_effect = TelegramUnavailable("timeout")

        async def run():
            with mock.patch.object(
                guard_bot, "TelegramAPIError", TelegramUnavailable
            ), mock.patch.object(
                guard_bot, "require_admin", new=mock.AsyncMock(return_value=True)
            ), mock.patch.object(guard_bot, "safe_log_action") as log_action:
                await self.handlers["unban_user"](message)
                log_action.assert_called_once()
                self.assertEqual(log_action.call_args.args[3], "unban")
        asyncio.run(run())
        self.assertIn("تأیید شد", message.reply.await_args.args[0])

    def test_ban_does_not_claim_success_when_recheck_shows_member_not_banned(self):
        class TelegramUnavailable(Exception):
            pass

        target = SimpleNamespace(id=77, is_bot=False, full_name="Member")
        message = self.make_message("ban", target)
        message.bot.get_chat_member.side_effect = [
            SimpleNamespace(status="member"),
            SimpleNamespace(status="member"),
        ]
        message.bot.ban_chat_member.side_effect = TelegramUnavailable("timeout")

        async def run():
            with mock.patch.object(
                guard_bot, "TelegramAPIError", TelegramUnavailable
            ), mock.patch.object(
                guard_bot, "require_admin", new=mock.AsyncMock(return_value=True)
            ), mock.patch.object(guard_bot, "safe_log_action") as log_action:
                await self.handlers["ban_user"](message)
                log_action.assert_not_called()
        asyncio.run(run())
        self.assertIn("مسدود نشده", message.reply.await_args.args[0])

    def test_unban_keeps_unknown_outcome_when_recheck_fails(self):
        class TelegramUnavailable(Exception):
            pass

        target = SimpleNamespace(id=77, is_bot=False, full_name="Member")
        message = self.make_message("unban", target)
        message.bot.get_chat_member.side_effect = [
            SimpleNamespace(status="kicked"),
            TelegramUnavailable("lookup timeout"),
        ]
        message.bot.unban_chat_member.side_effect = TelegramUnavailable("request timeout")

        async def run():
            with mock.patch.object(
                guard_bot, "TelegramAPIError", TelegramUnavailable
            ), mock.patch.object(
                guard_bot, "require_admin", new=mock.AsyncMock(return_value=True)
            ), mock.patch.object(guard_bot, "safe_log_action") as log_action:
                await self.handlers["unban_user"](message)
                log_action.assert_not_called()
        with self.assertLogs(guard_bot.logger, level="WARNING"):
            asyncio.run(run())
        self.assertIn("نامشخص", message.reply.await_args.args[0])


    def test_ban_precheck_failure_does_not_claim_or_log_a_ban(self):
        class TelegramUnavailable(Exception):
            pass

        target = SimpleNamespace(id=77, is_bot=False, full_name="Member")
        message = self.make_message("ban", target)
        message.bot.get_chat_member.side_effect = TelegramUnavailable("lookup timeout")

        async def run():
            with mock.patch.object(
                guard_bot, "TelegramAPIError", TelegramUnavailable
            ), mock.patch.object(
                guard_bot, "require_admin", new=mock.AsyncMock(return_value=True)
            ), mock.patch.object(guard_bot, "safe_log_action") as log_action:
                await self.handlers["ban_user"](message)
                log_action.assert_not_called()
        asyncio.run(run())
        message.bot.ban_chat_member.assert_not_awaited()
        self.assertEqual(message.bot.get_chat_member.await_count, 1)
        self.assertIn("هیچ درخواست مسدودسازی ارسال نشد", message.reply.await_args.args[0])

    def test_unban_precheck_failure_does_not_claim_or_log_an_unban(self):
        class TelegramUnavailable(Exception):
            pass

        target = SimpleNamespace(id=77, is_bot=False, full_name="Member")
        message = self.make_message("unban", target)
        message.bot.get_chat_member.side_effect = TelegramUnavailable("lookup timeout")

        async def run():
            with mock.patch.object(
                guard_bot, "TelegramAPIError", TelegramUnavailable
            ), mock.patch.object(
                guard_bot, "require_admin", new=mock.AsyncMock(return_value=True)
            ), mock.patch.object(guard_bot, "safe_log_action") as log_action:
                await self.handlers["unban_user"](message)
                log_action.assert_not_called()
        asyncio.run(run())
        message.bot.unban_chat_member.assert_not_awaited()
        self.assertEqual(message.bot.get_chat_member.await_count, 1)
        self.assertIn("هیچ درخواست رفع مسدودی ارسال نشد", message.reply.await_args.args[0])


    def test_completion_message_discloses_audit_failure_without_reversing_success(self):
        message = SimpleNamespace(
            chat=SimpleNamespace(id=-100123),
            reply=mock.AsyncMock(),
        )

        asyncio.run(
            guard_bot.reply_moderation_completion(
                message, "عضو مسدود شد.", audit_saved=False
            )
        )

        text = message.reply.await_args.args[0]
        self.assertIn("عضو مسدود شد", text)
        self.assertIn("ثبت گزارش مدیریتی", text)

    def test_ban_confirmation_delivery_failure_does_not_recheck_or_misreport_ban(self):
        class TelegramUnavailable(Exception):
            pass

        target = SimpleNamespace(id=77, is_bot=False, full_name="Member")
        message = self.make_message("ban", target)
        message.bot.get_chat_member.return_value = SimpleNamespace(status="member")
        message.reply.side_effect = TelegramUnavailable("reply timeout")

        async def run():
            with mock.patch.object(
                guard_bot, "TelegramAPIError", TelegramUnavailable
            ), mock.patch.object(
                guard_bot, "require_admin", new=mock.AsyncMock(return_value=True)
            ), mock.patch.object(guard_bot, "safe_log_action", return_value=True):
                with self.assertLogs(guard_bot.logger, level="ERROR"):
                    await self.handlers["ban_user"](message)

        asyncio.run(run())
        message.bot.ban_chat_member.assert_awaited_once()
        self.assertEqual(message.bot.get_chat_member.await_count, 1)
        message.reply.assert_awaited_once()

    def test_unmute_reports_restoration_when_snapshot_cleanup_fails(self):
        target = SimpleNamespace(id=77, is_bot=False, full_name="Member")
        message = self.make_message("unmute", target)
        message.bot.get_chat_member.return_value = SimpleNamespace(
            status="restricted", is_member=True
        )

        async def run():
            with mock.patch.object(
                guard_bot, "require_admin", new=mock.AsyncMock(return_value=True)
            ), mock.patch.object(
                guard_bot, "get_mute_permissions",
                return_value={"can_send_messages": True}
            ), mock.patch.object(
                guard_bot, "delete_mute_permissions",
                side_effect=sqlite3.OperationalError("disk error")
            ):
                with self.assertLogs(guard_bot.logger, level="ERROR"):
                    await self.handlers["unmute_user"](message)

        asyncio.run(run())
        message.bot.restrict_chat_member.assert_awaited_once()
        text = message.reply.await_args.args[0]
        self.assertIn("بازگردانده شد", text)
        self.assertIn("پاک‌سازی سابقه", text)
        self.assertNotIn("بازیابی امن دسترسی‌ها به‌دلیل خطای پایگاه‌داده انجام نشد", text)

    def test_mute_precheck_failure_does_not_claim_a_snapshot_was_saved(self):
        class TelegramUnavailable(Exception):
            pass

        target = SimpleNamespace(id=77, is_bot=False, full_name="Member")
        message = self.make_message("mute", target, "10m")
        message.bot.get_chat_member.return_value = SimpleNamespace(status="member")
        message.bot.get_chat.side_effect = TelegramUnavailable("get chat timeout")

        async def run():
            with mock.patch.object(
                guard_bot, "TelegramAPIError", TelegramUnavailable
            ), mock.patch.object(
                guard_bot, "save_mute_permissions"
            ) as save_snapshot:
                await self.handlers["mute_user"](message)
                save_snapshot.assert_not_called()

        with mock.patch.object(
            guard_bot, "require_admin", new=mock.AsyncMock(return_value=True)
        ):
            asyncio.run(run())
        message.bot.restrict_chat_member.assert_not_awaited()
        message.reply.assert_awaited_once()
        self.assertIn("هیچ درخواست سکوتی ارسال نشد", message.reply.await_args.args[0])
        self.assertNotIn("سابقه دسترسی قبلی حفظ شده", message.reply.await_args.args[0])

    def test_unmute_cleans_expired_snapshot_without_changing_member_permissions(self):
        target = SimpleNamespace(id=77, is_bot=False, full_name="Member")
        message = self.make_message("unmute", target)
        message.bot.get_chat_member.return_value = SimpleNamespace(
            status="member", is_member=True
        )

        async def run():
            with mock.patch.object(
                guard_bot, "require_admin", new=mock.AsyncMock(return_value=True)
            ), mock.patch.object(
                guard_bot, "delete_mute_permissions", return_value=1
            ) as delete_snapshot, mock.patch.object(
                guard_bot, "safe_log_action", return_value=True
            ), mock.patch.object(
                guard_bot, "get_mute_permissions"
            ) as get_snapshot:
                await self.handlers["unmute_user"](message)
                delete_snapshot.assert_called_once_with(message.chat.id, target.id)
                get_snapshot.assert_not_called()

        asyncio.run(run())
        message.bot.restrict_chat_member.assert_not_awaited()
        self.assertIn("دسترسی‌هایش تغییر نکرد", message.reply.await_args.args[0])

    def test_unmute_does_not_apply_permissions_when_member_has_no_active_mute(self):
        target = SimpleNamespace(id=77, is_bot=False, full_name="Member")
        message = self.make_message("unmute", target)
        message.bot.get_chat_member.return_value = SimpleNamespace(
            status="member", is_member=True
        )

        async def run():
            with mock.patch.object(
                guard_bot, "require_admin", new=mock.AsyncMock(return_value=True)
            ), mock.patch.object(
                guard_bot, "delete_mute_permissions", return_value=0
            ) as delete_snapshot:
                await self.handlers["unmute_user"](message)
                delete_snapshot.assert_called_once_with(message.chat.id, target.id)

        asyncio.run(run())
        message.bot.restrict_chat_member.assert_not_awaited()
        self.assertIn("محدودیت سکوت ندارد", message.reply.await_args.args[0])

    def test_setting_change_discloses_audit_log_failure(self):
        message = self.make_message("guard_on", None)

        async def run():
            with mock.patch.object(
                guard_bot, "require_admin", new=mock.AsyncMock(return_value=True)
            ), mock.patch.object(
                guard_bot, "ensure_group"
            ), mock.patch.object(
                guard_bot, "set_setting"
            ), mock.patch.object(
                guard_bot, "safe_log_action", return_value=False
            ):
                await self.handlers["toggle_settings"](message)

        asyncio.run(run())
        self.assertIn("روشن شد", message.reply.await_args.args[0])
        self.assertIn("ثبت گزارش مدیریتی", message.reply.await_args.args[0])

    def test_clear_warnings_discloses_audit_log_failure(self):
        target = SimpleNamespace(id=77, is_bot=False, full_name="Member")
        message = self.make_message("clearwarns", target)

        async def run():
            with mock.patch.object(
                guard_bot, "require_admin", new=mock.AsyncMock(return_value=True)
            ), mock.patch.object(
                guard_bot, "clear_warnings", return_value=2
            ), mock.patch.object(
                guard_bot, "safe_log_action", return_value=False
            ):
                await self.handlers["warning_management"](message)

        asyncio.run(run())
        self.assertIn("2", message.reply.await_args.args[0])
        self.assertIn("ثبت گزارش مدیریتی", message.reply.await_args.args[0])


if __name__ == "__main__":
    unittest.main()
