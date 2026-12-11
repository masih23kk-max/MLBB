"""Tests for the isolated aiogram 3 GUARD router migration."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import aiogram
from aiogram import Dispatcher


@unittest.skipUnless(
    aiogram.__version__.split(".", 1)[0] == "3",
    "GUARD router migration is validated in the isolated aiogram 3 CI job",
)
class GuardRouterV3Tests(unittest.TestCase):
    def setUp(self):
        from app import guard_router_v3
        self.module = guard_router_v3
        self.router = guard_router_v3.create_guard_router()

    def make_message(self, sender_chat=None, user_id=55):
        bot = SimpleNamespace(
            id=999,
            get_chat_member=AsyncMock(
                return_value=SimpleNamespace(status="administrator")
            ),
        )
        message = SimpleNamespace(
            chat=SimpleNamespace(id=-100123, title="Test", type="supergroup"),
            bot=bot,
            from_user=SimpleNamespace(id=user_id) if user_id is not None else None,
            sender_chat=sender_chat,
            answer=AsyncMock(),
            text="/guard_status",
        )
        return message

    def handler(self, name):
        return next(
            item.callback for item in self.router.message.handlers
            if item.callback.__name__ == name
        )

    def test_router_registers_and_attaches_to_dispatcher(self):
        dispatcher = Dispatcher()
        dispatcher.include_router(self.router)
        self.assertIs(self.router.parent_router, dispatcher)
        self.assertEqual(self.router.name, "mlbb_guard")
        self.assertEqual(len(self.router.message.handlers), 7)

    def test_start_help_handler_preserves_existing_help_response(self):
        from app.guard_router_v3 import GUARD_HELP_TEXT
        message = self.make_message()
        asyncio.run(self.handler("start_help")(message))
        message.answer.assert_awaited_once_with(GUARD_HELP_TEXT)
        self.assertIn("/guard_status", GUARD_HELP_TEXT)
        self.assertIn("/mute 10m و /unmute", GUARD_HELP_TEXT)
        self.assertIn("/ban و /unban", GUARD_HELP_TEXT)

    def test_personal_group_admin_is_verified_with_telegram(self):
        message = self.make_message()
        self.assertTrue(asyncio.run(self.module.is_group_admin(message)))
        message.bot.get_chat_member.assert_awaited_once_with(-100123, 55)

    def test_regular_member_is_not_admin(self):
        message = self.make_message()
        message.bot.get_chat_member.return_value = SimpleNamespace(status="member")
        self.assertFalse(asyncio.run(self.module.is_group_admin(message)))

    def test_admin_lookup_failure_fails_closed(self):
        class TelegramUnavailable(Exception):
            pass
        message = self.make_message()
        message.bot.get_chat_member.side_effect = TelegramUnavailable("offline")
        with patch.object(self.module, "TelegramAPIError", TelegramUnavailable):
            self.assertFalse(asyncio.run(self.module.is_group_admin(message)))

    def test_anonymous_admin_is_accepted_only_for_its_own_group(self):
        message = self.make_message(sender_chat=SimpleNamespace(id=-100123))
        self.assertTrue(asyncio.run(self.module.is_group_admin(message)))
        message.bot.get_chat_member.assert_not_awaited()

    def test_channel_sender_cannot_inherit_compatibility_user_admin(self):
        message = self.make_message(sender_chat=SimpleNamespace(id=-100777))
        self.assertFalse(asyncio.run(self.module.is_group_admin(message)))
        message.bot.get_chat_member.assert_not_awaited()

    def test_private_chat_is_not_an_admin_context(self):
        message = self.make_message()
        message.chat.type = "private"
        self.assertFalse(asyncio.run(self.module.is_group_admin(message)))
        message.bot.get_chat_member.assert_not_awaited()

    def test_guard_status_requires_admin_before_reading_settings(self):
        message = self.make_message()
        message.bot.get_chat_member.return_value = SimpleNamespace(status="member")
        with patch.object(self.module, "ensure_group") as ensure, patch.object(
            self.module, "get_setting"
        ) as get_setting:
            asyncio.run(self.handler("guard_status")(message))
        ensure.assert_not_called()
        get_setting.assert_not_called()
        message.answer.assert_awaited_once_with("این دستور فقط برای مدیران گروه است.")

    def test_guard_status_reports_group_settings(self):
        message = self.make_message()
        settings = {
            "guard_enabled": "1", "antilink_enabled": "1",
            "antispam_enabled": "0", "medialock_enabled": "0",
            "wordfilter_enabled": "0", "adfilter_enabled": "1",
            "forwardlock_enabled": "0", "welcome_enabled": "1",
        }
        with patch.object(self.module, "ensure_group") as ensure, patch.object(
            self.module, "get_setting",
            side_effect=lambda chat_id, key, default: settings.get(key, default),
        ):
            asyncio.run(self.handler("guard_status")(message))
        ensure.assert_called_once_with(-100123, "Test")
        response = message.answer.await_args.args[0]
        self.assertIn("محافظت: روشن", response)
        self.assertIn("ضدلینک: روشن", response)
        self.assertIn("ضداسپم: خاموش", response)
        self.assertIn("فیلتر تبلیغات: روشن", response)

    def test_guard_permissions_reports_bot_capabilities(self):
        message = self.make_message()
        message.bot.get_chat_member.side_effect = [
            SimpleNamespace(status="administrator"),
            SimpleNamespace(
                status="administrator",
                can_delete_messages=True,
                can_restrict_members=False,
            ),
        ]
        asyncio.run(self.handler("guard_permissions")(message))
        self.assertIn("مدیر گروه: دارد", message.answer.await_args.args[0])
        self.assertIn("حذف پیام: دارد", message.answer.await_args.args[0])
        self.assertIn("محدودسازی اعضا: ندارد", message.answer.await_args.args[0])

    def test_guard_permissions_reports_telegram_lookup_failure(self):
        class TelegramUnavailable(Exception):
            pass
        message = self.make_message()
        message.bot.get_chat_member.side_effect = [
            SimpleNamespace(status="administrator"),
            TelegramUnavailable("offline"),
        ]
        with patch.object(self.module, "TelegramAPIError", TelegramUnavailable):
            asyncio.run(self.handler("guard_permissions")(message))
        self.assertIn("ناموفق بود", message.answer.await_args.args[0])


    def test_guard_stats_reports_group_scoped_counts_and_active_filters(self):
        message = self.make_message()
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module, "get_group_stats",
            return_value={"actions": 12, "warnings": 4, "blocked_words": 3},
        ), patch.object(
            self.module, "get_setting",
            side_effect=lambda chat_id, key, default: (
                "1" if key in ("guard_enabled", "antilink_enabled") else default
            ),
        ):
            asyncio.run(self.handler("guard_stats")(message))
        response = message.answer.await_args.args[0]
        self.assertIn("تعداد عملیات مدیریتی ثبت‌شده: 12", response)
        self.assertIn("تعداد اخطارهای ثبت‌شده: 4", response)
        self.assertIn("تعداد عبارات ممنوعه: 3", response)
        self.assertIn("محافظت کلی، ضدلینک", response)

    def test_guard_stats_does_not_read_database_for_non_admin(self):
        message = self.make_message()
        message.bot.get_chat_member.return_value = SimpleNamespace(status="member")
        with patch.object(self.module, "get_group_stats") as stats:
            asyncio.run(self.handler("guard_stats")(message))
        stats.assert_not_called()
        self.assertIn("فقط برای مدیران", message.answer.await_args.args[0])

    def test_modlog_parses_limit_and_formats_untrusted_entries(self):
        message = self.make_message()
        message.text = "/modlog 7"
        entries = [{
            "action": "delete_link",
            "created_at": "2026-12-11",
            "details": "first line\nsecond line " + ("😀" * 200),
        }]
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module, "get_moderation_log", return_value=entries
        ) as get_log:
            asyncio.run(self.handler("show_moderation_log")(message))
        get_log.assert_called_once_with(-100123, 7)
        response = message.answer.await_args.args[0]
        self.assertIn("delete_link", response)
        self.assertNotIn("\n", response.split("delete_link", 1)[-1].split("|", 1)[-1])
        self.assertLessEqual(len(response.encode("utf-16-le")) // 2, 3500)

    def test_modlog_rejects_out_of_range_limit_without_querying(self):
        message = self.make_message()
        message.text = "/modlog 21"
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module, "get_moderation_log"
        ) as get_log:
            asyncio.run(self.handler("show_moderation_log")(message))
        get_log.assert_not_called()
        self.assertIn("بین ۱ تا ۲۰", message.answer.await_args.args[0])

    def test_modlog_reports_empty_group_log(self):
        message = self.make_message()
        message.text = "/modlog"
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module, "get_moderation_log", return_value=[]
        ) as get_log:
            asyncio.run(self.handler("show_moderation_log")(message))
        get_log.assert_called_once_with(-100123, 10)
        self.assertIn("هنوز رویداد مدیریتی", message.answer.await_args.args[0])


    def test_toggle_settings_updates_setting_and_audits_actor(self):
        message = self.make_message()
        message.text = "/antilink_on@MLBBGuardBot"
        with patch.object(self.module, "ensure_group") as ensure, patch.object(
            self.module, "set_setting"
        ) as set_setting, patch.object(self.module, "log_action") as log:
            asyncio.run(self.handler("toggle_settings")(message))
        ensure.assert_called_once_with(-100123, "Test")
        set_setting.assert_called_once_with(-100123, "antilink_enabled", "1")
        log.assert_called_once_with(
            -100123, 55, None, "antilink_on", "setting=1"
        )
        self.assertIn("روشن شد", message.answer.await_args.args[0])

    def test_toggle_settings_records_anonymous_group_actor(self):
        message = self.make_message(sender_chat=SimpleNamespace(id=-100123))
        message.text = "/guard_off"
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module, "set_setting"
        ), patch.object(self.module, "log_action") as log:
            asyncio.run(self.handler("toggle_settings")(message))
        self.assertEqual(log.call_args.args[1], -100123)

    def test_toggle_settings_denies_non_admin_before_writing(self):
        message = self.make_message()
        message.bot.get_chat_member.return_value = SimpleNamespace(status="member")
        with patch.object(self.module, "set_setting") as set_setting, patch.object(
            self.module, "log_action"
        ) as log:
            asyncio.run(self.handler("toggle_settings")(message))
        set_setting.assert_not_called()
        log.assert_not_called()

    def test_toggle_settings_reports_database_write_failure(self):
        import sqlite3
        message = self.make_message()
        message.text = "/welcome_off"
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module, "set_setting", side_effect=sqlite3.OperationalError("offline")
        ) as set_setting, patch.object(self.module, "log_action") as log:
            asyncio.run(self.handler("toggle_settings")(message))
        set_setting.assert_called_once()
        log.assert_not_called()
        self.assertIn("ذخیره تنظیمات انجام نشد", message.answer.await_args.args[0])

    def test_toggle_settings_warns_when_audit_write_fails_after_setting_change(self):
        import sqlite3
        message = self.make_message()
        message.text = "/adfilter_off"
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module, "set_setting"
        ) as set_setting, patch.object(
            self.module, "log_action", side_effect=sqlite3.OperationalError("offline")
        ) as log:
            asyncio.run(self.handler("toggle_settings")(message))
        set_setting.assert_called_once_with(-100123, "adfilter_enabled", "0")
        log.assert_called_once()
        self.assertIn("تغییر کرد، اما ثبت گزارش", message.answer.await_args.args[0])


    def test_addword_persists_group_word_and_audits_actor(self):
        message = self.make_message()
        message.text = "/addword تبلیغ مزاحم"
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module, "add_blocked_word", return_value=True
        ) as add, patch.object(self.module, "log_action") as log:
            asyncio.run(self.handler("manage_blocked_words")(message))
        add.assert_called_once_with(-100123, "تبلیغ مزاحم", 55)
        log.assert_called_once_with(
            -100123, 55, None, "add_blocked_word", "تبلیغ مزاحم"
        )
        self.assertIn("اضافه شد", message.answer.await_args.args[0])

    def test_delword_removes_word_and_audits_actor(self):
        message = self.make_message()
        message.text = "/delword واژه"
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module, "remove_blocked_word", return_value=True
        ) as remove, patch.object(self.module, "log_action") as log:
            asyncio.run(self.handler("manage_blocked_words")(message))
        remove.assert_called_once_with(-100123, "واژه")
        log.assert_called_once_with(
            -100123, 55, None, "remove_blocked_word", "واژه"
        )
        self.assertIn("حذف شد", message.answer.await_args.args[0])

    def test_addword_records_anonymous_group_identity(self):
        message = self.make_message(sender_chat=SimpleNamespace(id=-100123))
        message.text = "/addword واژه"
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module, "add_blocked_word", return_value=True
        ) as add, patch.object(self.module, "log_action") as log:
            asyncio.run(self.handler("manage_blocked_words")(message))
        self.assertEqual(add.call_args.args[2], -100123)
        self.assertEqual(log.call_args.args[1], -100123)

    def test_words_lists_only_current_group_words(self):
        message = self.make_message()
        message.text = "/words@MLBBGuardBot"
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module, "list_blocked_words", return_value=["تبلیغ", "اسپم"]
        ) as list_words:
            asyncio.run(self.handler("manage_blocked_words")(message))
        list_words.assert_called_once_with(-100123, limit=1000)
        response = message.answer.await_args.args[0]
        self.assertIn("تبلیغ", response)
        self.assertIn("اسپم", response)

    def test_words_empty_list_has_clear_response(self):
        message = self.make_message()
        message.text = "/words"
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module, "list_blocked_words", return_value=[]
        ):
            asyncio.run(self.handler("manage_blocked_words")(message))
        self.assertIn("خالی است", message.answer.await_args.args[0])

    def test_addword_rejects_empty_or_overlong_input(self):
        for command in ("/addword", "/addword " + ("x" * 61)):
            message = self.make_message()
            message.text = command
            with patch.object(self.module, "ensure_group"), patch.object(
                self.module, "add_blocked_word"
            ) as add:
                asyncio.run(self.handler("manage_blocked_words")(message))
            add.assert_not_called()
            self.assertIn("تا ۶۰ نویسه", message.answer.await_args.args[0])

    def test_addword_duplicate_does_not_claim_success_or_audit(self):
        message = self.make_message()
        message.text = "/addword duplicate"
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module, "add_blocked_word", return_value=False
        ), patch.object(self.module, "log_action") as log:
            asyncio.run(self.handler("manage_blocked_words")(message))
        log.assert_not_called()
        self.assertIn("قبلاً ثبت شده", message.answer.await_args.args[0])

    def test_non_admin_cannot_mutate_blocked_words(self):
        message = self.make_message()
        message.text = "/addword restricted"
        message.bot.get_chat_member.return_value = SimpleNamespace(status="member")
        with patch.object(self.module, "add_blocked_word") as add, patch.object(
            self.module, "remove_blocked_word"
        ) as remove:
            asyncio.run(self.handler("manage_blocked_words")(message))
        add.assert_not_called()
        remove.assert_not_called()

    def test_blocked_word_audit_failure_is_reported_after_successful_change(self):
        import sqlite3
        message = self.make_message()
        message.text = "/addword audit-fail"
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module, "add_blocked_word", return_value=True
        ), patch.object(
            self.module, "log_action",
            side_effect=sqlite3.OperationalError("offline"),
        ):
            asyncio.run(self.handler("manage_blocked_words")(message))
        response = message.answer.await_args.args[0]
        self.assertIn("اضافه شد", response)
        self.assertIn("ثبت گزارش مدیریتی", response)

    def test_format_blocked_words_is_single_line_per_entry_and_utf16_bounded(self):
        result = self.module.format_blocked_words([
            "first\nsecond",
            "😀" * 100,
            "third",
        ])
        self.assertNotIn("first\nsecond", result)
        self.assertLessEqual(len(result.encode("utf-16-le")) // 2, 3500)


if __name__ == "__main__":
    unittest.main()
