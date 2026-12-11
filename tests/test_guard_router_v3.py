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
        allowlist = patch.object(self.module, "is_allowed_group", return_value=True)
        allowlist.start()
        self.addCleanup(allowlist.stop)
        self.router = guard_router_v3.create_guard_router()

    def make_message(self, sender_chat=None, user_id=55):
        bot = SimpleNamespace(
            id=999,
            get_chat_member=AsyncMock(
                return_value=SimpleNamespace(status="administrator")
            ),
            get_chat=AsyncMock(
                return_value=SimpleNamespace(permissions=SimpleNamespace())
            ),
            restrict_chat_member=AsyncMock(),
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

    def observer_handler(self, observer_name, name):
        observer = getattr(self.router, observer_name)
        return next(
            item.callback for item in observer.handlers
            if item.callback.__name__ == name
        )

    def test_router_registers_and_attaches_to_dispatcher(self):
        dispatcher = Dispatcher()
        dispatcher.include_router(self.router)
        self.assertIs(self.router.parent_router, dispatcher)
        self.assertEqual(self.router.name, "mlbb_guard")
        self.assertEqual(len(self.router.message.handlers), 17)
        self.assertEqual(len(self.router.my_chat_member.handlers), 1)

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


    def test_non_allowlisted_group_is_denied_before_telegram_lookup(self):
        message = self.make_message()
        with patch.object(self.module, "is_allowed_group", return_value=False):
            self.assertFalse(asyncio.run(self.module.is_group_admin(message)))
        message.bot.get_chat_member.assert_not_awaited()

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


    def add_target_reply(self, message, target_id=88, is_bot=False, sender_chat=None):
        target = SimpleNamespace(
            id=target_id, is_bot=is_bot, full_name="Target Member"
        )
        message.reply_to_message = SimpleNamespace(
            sender_chat=sender_chat, from_user=target
        )
        return target

    def test_warn_records_only_active_non_admin_target_and_audits(self):
        message = self.make_message()
        message.text = "/warn repeated spam"
        self.add_target_reply(message)
        message.bot.get_chat_member.side_effect = [
            SimpleNamespace(status="administrator"),
            SimpleNamespace(status="member"),
        ]
        with patch.object(self.module, "add_warning") as add, patch.object(
            self.module, "count_warnings", return_value=3
        ), patch.object(
            self.module, "get_setting", return_value="3"
        ), patch.object(self.module, "log_action") as log:
            asyncio.run(self.handler("warn_user")(message))
        add.assert_called_once_with(-100123, 88, 55, "repeated spam")
        log.assert_called_once_with(-100123, 55, 88, "warn", "repeated spam")
        response = message.answer.await_args.args[0]
        self.assertIn("Target Member", response)
        self.assertIn("3/3", response)
        self.assertIn("به سقف اخطار رسیده است", response)

    def test_warn_rejects_admin_target(self):
        message = self.make_message()
        message.text = "/warn reason"
        self.add_target_reply(message)
        message.bot.get_chat_member.side_effect = [
            SimpleNamespace(status="administrator"),
            SimpleNamespace(status="administrator"),
        ]
        with patch.object(self.module, "add_warning") as add:
            asyncio.run(self.handler("warn_user")(message))
        add.assert_not_called()
        self.assertIn("برای مدیران گروه", message.answer.await_args.args[0])

    def test_warn_rejects_inactive_target(self):
        message = self.make_message()
        message.text = "/warn reason"
        self.add_target_reply(message)
        message.bot.get_chat_member.side_effect = [
            SimpleNamespace(status="administrator"),
            SimpleNamespace(status="left"),
        ]
        with patch.object(self.module, "add_warning") as add:
            asyncio.run(self.handler("warn_user")(message))
        add.assert_not_called()
        self.assertIn("عضو فعال گروه نیست", message.answer.await_args.args[0])

    def test_warn_fails_closed_when_target_role_lookup_fails(self):
        class TelegramUnavailable(Exception):
            pass
        message = self.make_message()
        message.text = "/warn reason"
        self.add_target_reply(message)
        message.bot.get_chat_member.side_effect = TelegramUnavailable("offline")
        with patch.object(self.module, "is_group_admin", new=AsyncMock(return_value=True)), patch.object(
            self.module, "TelegramAPIError", TelegramUnavailable
        ), patch.object(self.module, "add_warning") as add:
            asyncio.run(self.handler("warn_user")(message))
        add.assert_not_called()
        self.assertIn("هیچ اخطاری ثبت نشد", message.answer.await_args.args[0])

    def test_warn_requires_reply_to_a_real_user_message(self):
        message = self.make_message()
        message.text = "/warn"
        message.reply_to_message = SimpleNamespace(
            sender_chat=SimpleNamespace(id=-100777), from_user=None
        )
        with patch.object(self.module, "add_warning") as add:
            asyncio.run(self.handler("warn_user")(message))
        add.assert_not_called()
        self.assertIn("روی پیام کاربر ریپلای", message.answer.await_args.args[0])

    def test_warn_reports_storage_failure_without_claiming_success(self):
        import sqlite3
        message = self.make_message()
        message.text = "/warn reason"
        self.add_target_reply(message)
        message.bot.get_chat_member.side_effect = [
            SimpleNamespace(status="administrator"),
            SimpleNamespace(status="member"),
        ]
        with patch.object(
            self.module, "add_warning",
            side_effect=sqlite3.OperationalError("offline"),
        ):
            asyncio.run(self.handler("warn_user")(message))
        self.assertIn("ثبت اخطار", message.answer.await_args.args[0])
        self.assertNotIn("اخطار ثبت شد", message.answer.await_args.args[0])

    def test_warnlimit_accepts_range_and_audits_setting(self):
        message = self.make_message()
        message.text = "/warnlimit 5"
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module, "set_setting"
        ) as setting, patch.object(self.module, "log_action") as log:
            asyncio.run(self.handler("set_warning_limit")(message))
        setting.assert_called_once_with(-100123, "warning_limit", "5")
        log.assert_called_once_with(-100123, 55, None, "set_warning_limit", "5")
        self.assertIn("روی 5 تنظیم شد", message.answer.await_args.args[0])

    def test_warnlimit_rejects_out_of_range_value_without_writing(self):
        message = self.make_message()
        message.text = "/warnlimit 11"
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module, "set_setting"
        ) as setting:
            asyncio.run(self.handler("set_warning_limit")(message))
        setting.assert_not_called()
        self.assertIn("بین ۲ تا ۱۰", message.answer.await_args.args[0])

    def test_warns_shows_group_scoped_warning_history(self):
        message = self.make_message()
        message.text = "/warns"
        self.add_target_reply(message)
        with patch.object(self.module, "count_warnings", return_value=2) as count, patch.object(
            self.module, "get_warning_history",
            return_value=[{"reason": "spam", "created_at": "2026-12-11"}],
        ) as history:
            asyncio.run(self.handler("warning_management")(message))
        count.assert_called_once_with(-100123, 88)
        history.assert_called_once_with(-100123, 88, limit=5)
        self.assertIn("تعداد کل اخطارها: 2", message.answer.await_args.args[0])
        self.assertIn("spam", message.answer.await_args.args[0])

    def test_clearwarns_removes_only_target_group_history_and_audits(self):
        message = self.make_message()
        message.text = "/clearwarns@MLBBGuardBot"
        self.add_target_reply(message)
        with patch.object(self.module, "clear_warnings", return_value=4) as clear, patch.object(
            self.module, "log_action"
        ) as log:
            asyncio.run(self.handler("warning_management")(message))
        clear.assert_called_once_with(-100123, 88)
        log.assert_called_once_with(
            -100123, 55, 88, "clear_warnings", "removed=4"
        )
        self.assertIn("تعداد 4 اخطار", message.answer.await_args.args[0])

    def test_warns_rejects_bot_target(self):
        message = self.make_message()
        message.text = "/warns"
        self.add_target_reply(message, is_bot=True)
        with patch.object(self.module, "get_warning_history") as history:
            asyncio.run(self.handler("warning_management")(message))
        history.assert_not_called()
        self.assertIn("برای ربات‌ها", message.answer.await_args.args[0])


    def make_mute_message(self, duration="/mute 10m", target_id=88):
        message = self.make_message()
        message.text = duration
        message.reply_to_message = SimpleNamespace(
            sender_chat=None,
            from_user=SimpleNamespace(
                id=target_id, is_bot=False, full_name="Target Member"
            ),
        )
        return message

    def test_mute_saves_exact_snapshot_before_restriction_and_audits(self):
        message = self.make_mute_message()
        message.bot.get_chat_member.side_effect = [
            SimpleNamespace(status="administrator"),
            SimpleNamespace(status="member"),
        ]
        snapshot = {"can_send_messages": True, "can_send_photos": True}
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module, "build_unmute_permissions", return_value=snapshot
        ), patch.object(self.module, "save_mute_permissions") as save, patch.object(
            self.module, "log_action"
        ) as audit:
            asyncio.run(self.handler("mute_user")(message))
        save.assert_called_once_with(-100123, 88, snapshot)
        message.bot.restrict_chat_member.assert_awaited_once()
        audit.assert_called_once_with(
            -100123, 55, 88, "mute", "duration_seconds=600"
        )
        self.assertIn("به مدت 10m بی‌صدا شد", message.answer.await_args.args[0])

    def test_mute_refuses_existing_restricted_target_without_snapshot(self):
        message = self.make_mute_message()
        message.bot.get_chat_member.side_effect = [
            SimpleNamespace(status="administrator"),
            SimpleNamespace(status="restricted", is_member=True),
        ]
        with patch.object(self.module, "save_mute_permissions") as save:
            asyncio.run(self.handler("mute_user")(message))
        save.assert_not_called()
        message.bot.restrict_chat_member.assert_not_awaited()
        self.assertIn("از قبل محدودیت", message.answer.await_args.args[0])

    def test_mute_invalid_duration_does_not_query_or_write(self):
        message = self.make_mute_message("/mute 5s")
        with patch.object(self.module, "save_mute_permissions") as save:
            asyncio.run(self.handler("mute_user")(message))
        message.bot.get_chat_member.assert_awaited_once_with(-100123, 55)
        save.assert_not_called()
        self.assertIn("مدت نامعتبر", message.answer.await_args.args[0])

    def test_mute_keeps_snapshot_when_telegram_outcome_is_ambiguous(self):
        class TelegramUnavailable(Exception):
            pass
        message = self.make_mute_message()
        message.bot.get_chat_member.side_effect = [
            SimpleNamespace(status="administrator"),
            SimpleNamespace(status="member"),
        ]
        message.bot.restrict_chat_member.side_effect = TelegramUnavailable("timeout")
        with patch.object(self.module, "TelegramAPIError", TelegramUnavailable), patch.object(
            self.module, "ensure_group"
        ), patch.object(
            self.module, "build_unmute_permissions",
            return_value={"can_send_messages": True},
        ), patch.object(
            self.module, "save_mute_permissions"
        ) as save, patch.object(
            self.module, "delete_mute_permissions"
        ) as delete:
            asyncio.run(self.handler("mute_user")(message))
        save.assert_called_once()
        delete.assert_not_called()
        self.assertIn("سابقه دسترسی قبلی حفظ شده", message.answer.await_args.args[0])

    def test_mute_removes_snapshot_after_definitive_telegram_rejection(self):
        from aiogram.exceptions import TelegramBadRequest
        message = self.make_mute_message()
        message.bot.get_chat_member.side_effect = [
            SimpleNamespace(status="administrator"),
            SimpleNamespace(status="member"),
        ]
        message.bot.restrict_chat_member.side_effect = TelegramBadRequest(
            method=SimpleNamespace(), message="rejected"
        )
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module, "build_unmute_permissions",
            return_value={"can_send_messages": True},
        ), patch.object(
            self.module, "save_mute_permissions"
        ), patch.object(
            self.module, "delete_mute_permissions"
        ) as delete:
            asyncio.run(self.handler("mute_user")(message))
        delete.assert_called_once_with(-100123, 88)
        self.assertIn("درخواست سکوت", message.answer.await_args.args[0])

    def test_mute_does_not_target_anonymous_or_channel_messages(self):
        message = self.make_message()
        message.text = "/mute 10m"
        message.reply_to_message = SimpleNamespace(
            sender_chat=SimpleNamespace(id=-100777), from_user=None
        )
        with patch.object(self.module, "save_mute_permissions") as save:
            asyncio.run(self.handler("mute_user")(message))
        save.assert_not_called()
        message.bot.restrict_chat_member.assert_not_awaited()
        self.assertIn("روی پیام عضو ریپلای", message.answer.await_args.args[0])


    def test_ban_active_member_and_audits_group_action(self):
        message = self.make_message()
        message.text = "/ban"
        self.add_target_reply(message)
        message.bot.get_chat_member = AsyncMock(
            return_value=SimpleNamespace(status="member")
        )
        message.bot.ban_chat_member = AsyncMock(return_value=True)
        with patch.object(self.module, "is_group_admin", new=AsyncMock(return_value=True)), patch.object(
            self.module, "log_action"
        ) as log:
            asyncio.run(self.handler("ban_user")(message))
        message.bot.ban_chat_member.assert_awaited_once_with(
            -100123, 88, revoke_messages=False
        )
        log.assert_called_once_with(-100123, 55, 88, "ban", "permanent")
        self.assertIn("از گروه مسدود شد", message.answer.await_args.args[0])

    def test_ban_rejects_admin_and_inactive_targets(self):
        for status, expected in (
            ("administrator", "مدیران گروه"),
            ("left", "عضو فعال گروه نیست"),
        ):
            message = self.make_message()
            message.text = "/ban"
            self.add_target_reply(message)
            message.bot.get_chat_member = AsyncMock(
                return_value=SimpleNamespace(status=status)
            )
            message.bot.ban_chat_member = AsyncMock()
            with patch.object(self.module, "is_group_admin", new=AsyncMock(return_value=True)):
                asyncio.run(self.handler("ban_user")(message))
            message.bot.ban_chat_member.assert_not_awaited()
            self.assertIn(expected, message.answer.await_args.args[0])

    def test_ban_does_not_repeat_ambiguous_request_when_postcondition_is_confirmed(self):
        class TelegramUnavailable(Exception):
            pass
        message = self.make_message()
        message.text = "/ban"
        self.add_target_reply(message)
        message.bot.get_chat_member = AsyncMock(side_effect=[
            SimpleNamespace(status="member"),
            SimpleNamespace(status="kicked"),
        ])
        message.bot.ban_chat_member = AsyncMock(
            side_effect=TelegramUnavailable("timeout")
        )
        with patch.object(self.module, "is_group_admin", new=AsyncMock(return_value=True)), patch.object(
            self.module, "TelegramAPIError", TelegramUnavailable
        ), patch.object(self.module, "log_action") as log:
            asyncio.run(self.handler("ban_user")(message))
        message.bot.ban_chat_member.assert_awaited_once()
        log.assert_called_once_with(
            -100123, 55, 88, "ban",
            "permanent; confirmed_after_ambiguous_response",
        )
        self.assertIn("تأیید شد", message.answer.await_args.args[0])

    def test_ban_reports_unknown_outcome_without_claiming_success(self):
        class TelegramUnavailable(Exception):
            pass
        message = self.make_message()
        message.text = "/ban"
        self.add_target_reply(message)
        message.bot.get_chat_member = AsyncMock(side_effect=[
            SimpleNamespace(status="member"),
            TelegramUnavailable("verify timeout"),
        ])
        message.bot.ban_chat_member = AsyncMock(
            side_effect=TelegramUnavailable("request timeout")
        )
        with patch.object(self.module, "is_group_admin", new=AsyncMock(return_value=True)), patch.object(
            self.module, "TelegramAPIError", TelegramUnavailable
        ):
            asyncio.run(self.handler("ban_user")(message))
        self.assertIn("نامشخص است", message.answer.await_args.args[0])
        self.assertNotIn("مسدود شد", message.answer.await_args.args[0])

    def test_unban_requires_banned_target_and_restores_access(self):
        message = self.make_message()
        message.text = "/unban"
        self.add_target_reply(message)
        message.bot.get_chat_member = AsyncMock(
            return_value=SimpleNamespace(status="kicked")
        )
        message.bot.unban_chat_member = AsyncMock(return_value=True)
        with patch.object(self.module, "is_group_admin", new=AsyncMock(return_value=True)), patch.object(
            self.module, "log_action"
        ) as log:
            asyncio.run(self.handler("unban_user")(message))
        message.bot.unban_chat_member.assert_awaited_once_with(
            -100123, 88, only_if_banned=True
        )
        log.assert_called_once_with(-100123, 55, 88, "unban", "only_if_banned")
        self.assertIn("مسدودی", message.answer.await_args.args[0])

    def test_unban_does_not_call_telegram_for_non_banned_target(self):
        message = self.make_message()
        message.text = "/unban"
        self.add_target_reply(message)
        message.bot.get_chat_member = AsyncMock(
            return_value=SimpleNamespace(status="member")
        )
        message.bot.unban_chat_member = AsyncMock()
        with patch.object(self.module, "is_group_admin", new=AsyncMock(return_value=True)):
            asyncio.run(self.handler("unban_user")(message))
        message.bot.unban_chat_member.assert_not_awaited()
        self.assertIn("مسدود نیست", message.answer.await_args.args[0])

    def test_unban_confirms_ambiguous_response_by_checking_member_state(self):
        class TelegramUnavailable(Exception):
            pass
        message = self.make_message()
        message.text = "/unban"
        self.add_target_reply(message)
        message.bot.get_chat_member = AsyncMock(side_effect=[
            SimpleNamespace(status="kicked"),
            SimpleNamespace(status="left"),
        ])
        message.bot.unban_chat_member = AsyncMock(
            side_effect=TelegramUnavailable("timeout")
        )
        with patch.object(self.module, "is_group_admin", new=AsyncMock(return_value=True)), patch.object(
            self.module, "TelegramAPIError", TelegramUnavailable
        ), patch.object(self.module, "log_action") as log:
            asyncio.run(self.handler("unban_user")(message))
        message.bot.unban_chat_member.assert_awaited_once()
        log.assert_called_once_with(
            -100123, 55, 88, "unban",
            "only_if_banned; confirmed_after_ambiguous_response",
        )
        self.assertIn("تأیید شد", message.answer.await_args.args[0])

    def test_ban_and_unban_deny_non_admin_before_member_lookup(self):
        for command, handler_name in (("/ban", "ban_user"), ("/unban", "unban_user")):
            message = self.make_message()
            message.text = command
            self.add_target_reply(message)
            message.bot.get_chat_member = AsyncMock()
            with patch.object(self.module, "is_group_admin", new=AsyncMock(return_value=False)):
                asyncio.run(self.handler(handler_name)(message))
            message.bot.get_chat_member.assert_not_awaited()
            self.assertIn("فقط برای مدیران", message.answer.await_args.args[0])


    def test_unmute_restores_exact_saved_permissions_and_clears_snapshot(self):
        message = self.make_message()
        message.text = "/unmute"
        self.add_target_reply(message)
        message.bot.get_chat_member = AsyncMock(side_effect=[
            SimpleNamespace(status="administrator"),
            SimpleNamespace(status="restricted", is_member=True),
        ])
        snapshot = {"can_send_messages": True, "can_send_audios": False}
        with patch.object(self.module, "get_mute_permissions", return_value=snapshot), patch.object(
            self.module, "delete_mute_permissions"
        ) as delete, patch.object(self.module, "log_action") as log:
            asyncio.run(self.handler("unmute_user")(message))
        message.bot.restrict_chat_member.assert_awaited_once()
        sent_permissions = message.bot.restrict_chat_member.await_args.kwargs["permissions"]
        self.assertEqual(sent_permissions.model_dump(exclude_none=True), snapshot)
        delete.assert_called_once_with(-100123, 88)
        log.assert_called_once_with(
            -100123, 55, 88, "unmute", "restored_pre_mute_permissions"
        )
        self.assertIn("دسترسی‌های قبلی", message.answer.await_args.args[0])

    def test_unmute_fails_closed_without_saved_permission_snapshot(self):
        message = self.make_message()
        message.text = "/unmute"
        self.add_target_reply(message)
        message.bot.get_chat_member = AsyncMock(side_effect=[
            SimpleNamespace(status="administrator"),
            SimpleNamespace(status="restricted", is_member=True),
        ])
        with patch.object(self.module, "get_mute_permissions", return_value=None):
            asyncio.run(self.handler("unmute_user")(message))
        message.bot.restrict_chat_member.assert_not_awaited()
        self.assertIn("سابقه امن", message.answer.await_args.args[0])

    def test_unmute_cleans_expired_snapshot_without_changing_member_permissions(self):
        message = self.make_message()
        message.text = "/unmute"
        self.add_target_reply(message)
        message.bot.get_chat_member = AsyncMock(side_effect=[
            SimpleNamespace(status="administrator"),
            SimpleNamespace(status="member"),
        ])
        with patch.object(self.module, "delete_mute_permissions", return_value=True) as delete, patch.object(
            self.module, "log_action"
        ) as log:
            asyncio.run(self.handler("unmute_user")(message))
        delete.assert_called_once_with(-100123, 88)
        message.bot.restrict_chat_member.assert_not_awaited()
        log.assert_called_once_with(
            -100123, 55, 88, "mute_snapshot_expired_cleanup",
            "member_no_longer_restricted",
        )
        self.assertIn("دسترسی‌هایش تغییر نکرد", message.answer.await_args.args[0])

    def test_unmute_verifies_ambiguous_telegram_result_before_cleanup(self):
        class TelegramUnavailable(Exception):
            pass
        message = self.make_message()
        message.text = "/unmute"
        self.add_target_reply(message)
        snapshot = {"can_send_messages": True, "can_send_audios": False}
        member_after = SimpleNamespace(
            status="restricted", is_member=True,
            can_send_messages=True, can_send_audios=False,
        )
        message.bot.get_chat_member = AsyncMock(side_effect=[
            SimpleNamespace(status="administrator"),
            SimpleNamespace(status="restricted", is_member=True),
            member_after,
        ])
        message.bot.restrict_chat_member = AsyncMock(
            side_effect=TelegramUnavailable("timeout")
        )
        with patch.object(self.module, "TelegramAPIError", TelegramUnavailable), patch.object(
            self.module, "get_mute_permissions", return_value=snapshot
        ), patch.object(
            self.module, "delete_mute_permissions"
        ) as delete, patch.object(
            self.module, "log_action"
        ) as log:
            asyncio.run(self.handler("unmute_user")(message))
        delete.assert_called_once_with(-100123, 88)
        log.assert_called_once()
        self.assertIn("با بررسی مجدد تأیید شد", message.answer.await_args.args[0])

    def test_unmute_keeps_snapshot_when_restored_permissions_are_not_confirmed(self):
        class TelegramUnavailable(Exception):
            pass
        message = self.make_message()
        message.text = "/unmute"
        self.add_target_reply(message)
        snapshot = {"can_send_messages": True, "can_send_audios": False}
        message.bot.get_chat_member = AsyncMock(side_effect=[
            SimpleNamespace(status="administrator"),
            SimpleNamespace(status="restricted", is_member=True),
            SimpleNamespace(
                status="restricted", is_member=True,
                can_send_messages=False, can_send_audios=False,
            ),
        ])
        message.bot.restrict_chat_member = AsyncMock(
            side_effect=TelegramUnavailable("timeout")
        )
        with patch.object(self.module, "TelegramAPIError", TelegramUnavailable), patch.object(
            self.module, "get_mute_permissions", return_value=snapshot
        ), patch.object(
            self.module, "delete_mute_permissions"
        ) as delete:
            asyncio.run(self.handler("unmute_user")(message))
        delete.assert_not_called()
        self.assertIn("رفع سکوت کامل نشده", message.answer.await_args.args[0])


    def test_new_members_welcome_only_human_members_when_enabled(self):
        message = self.make_message()
        message.new_chat_members = [
            SimpleNamespace(is_bot=False, full_name="New Member"),
            SimpleNamespace(is_bot=True, full_name="Helper Bot"),
        ]
        with patch.object(self.module, "ensure_group") as ensure, patch.object(
            self.module, "get_setting", return_value="1"
        ):
            asyncio.run(self.handler("welcome_new_members")(message))
        ensure.assert_called_once_with(-100123, "Test")
        message.answer.assert_awaited_once_with("خوش اومدی New Member! 🌱")

    def test_new_members_respects_disabled_welcome_setting(self):
        message = self.make_message()
        message.new_chat_members = [SimpleNamespace(is_bot=False, full_name="Member")]
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module, "get_setting", return_value="0"
        ):
            asyncio.run(self.handler("welcome_new_members")(message))
        message.answer.assert_not_awaited()

    def test_new_members_ignores_unlisted_group(self):
        message = self.make_message()
        message.new_chat_members = [SimpleNamespace(is_bot=False, full_name="Member")]
        with patch.object(self.module, "is_allowed_group", return_value=False), patch.object(
            self.module, "ensure_group"
        ) as ensure:
            asyncio.run(self.handler("welcome_new_members")(message))
        ensure.assert_not_called()
        message.answer.assert_not_awaited()

    def test_bot_membership_added_initializes_only_allowlisted_group(self):
        update = SimpleNamespace(
            chat=SimpleNamespace(id=-100123, title="Test", type="supergroup"),
            new_chat_member=SimpleNamespace(status="administrator"),
        )
        with patch.object(self.module, "ensure_group") as ensure:
            asyncio.run(self.observer_handler("my_chat_member", "bot_membership_changed")(update))
        ensure.assert_called_once_with(-100123, "Test")

    def test_bot_membership_removed_preserves_existing_group_data(self):
        update = SimpleNamespace(
            chat=SimpleNamespace(id=-100123, title="Test", type="supergroup"),
            new_chat_member=SimpleNamespace(status="kicked"),
        )
        with patch.object(self.module, "ensure_group") as ensure:
            asyncio.run(self.observer_handler("my_chat_member", "bot_membership_changed")(update))
        ensure.assert_not_called()

    def test_bot_membership_event_ignores_private_and_unlisted_chats(self):
        for chat in (
            SimpleNamespace(id=55, title=None, type="private"),
            SimpleNamespace(id=-100777, title="Other", type="supergroup"),
        ):
            update = SimpleNamespace(
                chat=chat,
                new_chat_member=SimpleNamespace(status="administrator"),
            )
            with patch.object(self.module, "is_allowed_group", return_value=False), patch.object(
                self.module, "ensure_group"
            ) as ensure:
                asyncio.run(self.observer_handler("my_chat_member", "bot_membership_changed")(update))
            ensure.assert_not_called()


    def test_welcome_greets_human_members_and_skips_bots(self):
        message = self.make_message()
        message.new_chat_members = [
            SimpleNamespace(is_bot=False, full_name="New Member"),
            SimpleNamespace(is_bot=True, full_name="New Bot"),
        ]
        with patch.object(self.module, "ensure_group") as ensure, patch.object(
            self.module, "get_setting", return_value="1"
        ):
            asyncio.run(self.handler("welcome_new_members")(message))
        ensure.assert_called_once_with(-100123, "Test")
        message.answer.assert_awaited_once_with("خوش اومدی New Member! 🌱")

    def test_welcome_setting_off_sends_no_message(self):
        message = self.make_message()
        message.new_chat_members = [SimpleNamespace(is_bot=False, full_name="New Member")]
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module, "get_setting", return_value="0"
        ):
            asyncio.run(self.handler("welcome_new_members")(message))
        message.answer.assert_not_awaited()

    def test_welcome_ignores_non_allowlisted_group(self):
        message = self.make_message()
        message.new_chat_members = [SimpleNamespace(is_bot=False, full_name="New Member")]
        with patch.object(self.module, "is_allowed_group", return_value=False), patch.object(
            self.module, "ensure_group"
        ) as ensure:
            asyncio.run(self.handler("welcome_new_members")(message))
        ensure.assert_not_called()
        message.answer.assert_not_awaited()

    def test_bot_membership_join_initializes_group(self):
        update = SimpleNamespace(
            chat=SimpleNamespace(id=-100123, title="Test", type="supergroup"),
            new_chat_member=SimpleNamespace(status="administrator"),
        )
        callback = self.router.my_chat_member.handlers[0].callback
        with patch.object(self.module, "ensure_group") as ensure:
            asyncio.run(callback(update))
        ensure.assert_called_once_with(-100123, "Test")

    def test_bot_membership_removal_preserves_group_data(self):
        update = SimpleNamespace(
            chat=SimpleNamespace(id=-100123, title="Test", type="supergroup"),
            new_chat_member=SimpleNamespace(status="kicked"),
        )
        callback = self.router.my_chat_member.handlers[0].callback
        with patch.object(self.module, "ensure_group") as ensure:
            asyncio.run(callback(update))
        ensure.assert_not_called()

    def test_bot_membership_event_ignores_non_allowlisted_group(self):
        update = SimpleNamespace(
            chat=SimpleNamespace(id=-100123, title="Test", type="supergroup"),
            new_chat_member=SimpleNamespace(status="administrator"),
        )
        callback = self.router.my_chat_member.handlers[0].callback
        with patch.object(self.module, "is_allowed_group", return_value=False), patch.object(
            self.module, "ensure_group"
        ) as ensure:
            asyncio.run(callback(update))
        ensure.assert_not_called()

    def make_moderation_message(self, text="hello", sender_chat=None):
        message = self.make_message(sender_chat=sender_chat)
        message.text = text
        message.caption = None
        message.entities = []
        message.caption_entities = []
        message.content_type = "text"
        message.delete = AsyncMock()
        return message

    def test_text_word_filter_deletes_and_audits_matching_message(self):
        message = self.make_moderation_message("blocked phrase")
        message.bot.get_chat_member.return_value = SimpleNamespace(status="member")
        settings = {"guard_enabled": "1", "wordfilter_enabled": "1"}
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module, "get_setting",
            side_effect=lambda chat_id, key, default="0": settings.get(key, default),
        ), patch.object(
            self.module, "get_blocked_words", return_value=["blocked"]
        ), patch.object(
            self.module, "contains_blocked_word", return_value="blocked"
        ), patch.object(self.module, "_safe_log_action") as audit:
            asyncio.run(self.handler("moderate_text")(message))
        message.delete.assert_awaited_once()
        audit.assert_called_once_with(-100123, 999, 55, "delete_blocked_word", "matched=blocked")

    def test_moderation_identity_returns_unknown_on_admin_lookup_failure(self):
        class TelegramUnavailable(Exception):
            pass
        message = self.make_moderation_message("blocked phrase")
        message.bot.get_chat_member.side_effect = TelegramUnavailable("offline")
        with patch.object(self.module, "TelegramAPIError", TelegramUnavailable):
            result = asyncio.run(self.module._is_sender_admin(message))
        self.assertIsNone(result)

    def test_text_filter_skips_messages_when_admin_lookup_fails(self):
        class TelegramUnavailable(Exception):
            pass
        message = self.make_moderation_message("blocked phrase")
        message.bot.get_chat_member.side_effect = TelegramUnavailable("offline")
        settings = {"guard_enabled": "1", "wordfilter_enabled": "1"}
        with patch.object(self.module, "TelegramAPIError", TelegramUnavailable), patch.object(self.module, "ensure_group"), patch.object(
            self.module, "get_setting",
            side_effect=lambda chat_id, key, default="0": settings.get(key, default),
        ), patch.object(
            self.module, "contains_blocked_word", return_value="blocked"
        ):
            asyncio.run(self.handler("moderate_text")(message))
        message.delete.assert_not_awaited()

    def test_channel_sender_chat_does_not_inherit_admin_from_compat_user(self):
        message = self.make_moderation_message(
            "blocked phrase", sender_chat=SimpleNamespace(id=-100777)
        )
        settings = {"guard_enabled": "1", "wordfilter_enabled": "1"}
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module, "get_setting",
            side_effect=lambda chat_id, key, default="0": settings.get(key, default),
        ), patch.object(
            self.module, "get_blocked_words", return_value=[]
        ), patch.object(
            self.module, "contains_blocked_word", return_value="blocked"
        ), patch.object(self.module, "_safe_log_action"):
            asyncio.run(self.handler("moderate_text")(message))
        message.bot.get_chat_member.assert_not_awaited()
        message.delete.assert_awaited_once()

    def test_text_filter_ignores_unlisted_group(self):
        message = self.make_moderation_message("blocked phrase")
        with patch.object(self.module, "is_allowed_group", return_value=False), patch.object(
            self.module, "ensure_group"
        ) as ensure:
            asyncio.run(self.handler("moderate_text")(message))
        ensure.assert_not_called()
        message.delete.assert_not_awaited()

    def test_text_filter_respects_global_guard_switch(self):
        message = self.make_moderation_message("blocked phrase")
        with patch.object(self.module, "ensure_group"), patch.object(self.module, "get_setting", return_value="0"), patch.object(
            self.module, "contains_blocked_word", return_value="blocked"
        ):
            asyncio.run(self.handler("moderate_text")(message))
        message.bot.get_chat_member.assert_not_awaited()
        message.delete.assert_not_awaited()

    def test_media_lock_deletes_media_for_regular_member(self):
        message = self.make_moderation_message()
        message.text = None
        message.caption = None
        message.content_type = "photo"
        message.photo = [SimpleNamespace(file_unique_id="photo-1")]
        message.bot.get_chat_member.return_value = SimpleNamespace(status="member")
        settings = {"guard_enabled": "1", "medialock_enabled": "1"}
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module, "get_setting",
            side_effect=lambda chat_id, key, default="0": settings.get(key, default),
        ):
            asyncio.run(self.handler("moderate_media")(message))
        message.delete.assert_awaited_once()

    def test_media_caption_link_filter_deletes_caption(self):
        message = self.make_moderation_message()
        message.text = None
        message.caption = "visit https://example.com"
        message.content_type = "photo"
        message.photo = [SimpleNamespace(file_unique_id="photo-2")]
        message.bot.get_chat_member.return_value = SimpleNamespace(status="member")
        settings = {"guard_enabled": "1", "antilink_enabled": "1"}
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module, "get_setting",
            side_effect=lambda chat_id, key, default="0": settings.get(key, default),
        ), patch.object(
            self.module, "contains_link", return_value=True
        ):
            asyncio.run(self.handler("moderate_media")(message))
        message.delete.assert_awaited_once()

    def test_media_filter_exempts_group_admin(self):
        message = self.make_moderation_message()
        message.text = None
        message.content_type = "photo"
        message.photo = [SimpleNamespace(file_unique_id="photo-3")]
        message.bot.get_chat_member.return_value = SimpleNamespace(status="administrator")
        settings = {"guard_enabled": "1", "medialock_enabled": "1"}
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module, "get_setting",
            side_effect=lambda chat_id, key, default="0": settings.get(key, default),
        ):
            asyncio.run(self.handler("moderate_media")(message))
        message.delete.assert_not_awaited()

    def test_media_antispam_uses_stable_media_fingerprint(self):
        message = self.make_moderation_message()
        message.text = None
        message.caption = None
        message.content_type = "photo"
        message.photo = [SimpleNamespace(file_unique_id="photo-stable")]
        message.bot.get_chat_member.return_value = SimpleNamespace(status="member")
        settings = {"guard_enabled": "1", "antispam_enabled": "1"}
        with patch.object(self.module, "ensure_group"), patch.object(
            self.module, "get_setting",
            side_effect=lambda chat_id, key, default="0": settings.get(key, default),
        ), patch.object(
            self.module, "record_message", return_value="spam"
        ) as record:
            asyncio.run(self.handler("moderate_media")(message))
        record.assert_called_once_with(-100123, 55, "[media:photo-stable]")
        message.delete.assert_awaited_once()

    def test_target_moderation_lock_serializes_same_member_and_cleans_entry(self):
        async def exercise():
            active = 0
            max_active = 0
            entered = asyncio.Event()
            release = asyncio.Event()

            async def handler(message):
                nonlocal active, max_active
                active += 1
                max_active = max(max_active, active)
                if active == 1:
                    entered.set()
                    await release.wait()
                active -= 1

            wrapped = self.module.serialize_target_moderation(handler)
            messages = []
            for _ in range(2):
                message = self.make_message()
                message.reply_to_message = SimpleNamespace(
                    sender_chat=None,
                    from_user=SimpleNamespace(id=88),
                )
                messages.append(message)
            first = asyncio.create_task(wrapped(messages[0]))
            await entered.wait()
            second = asyncio.create_task(wrapped(messages[1]))
            await asyncio.sleep(0)
            release.set()
            await asyncio.gather(first, second)
            return max_active

        max_active = asyncio.run(exercise())
        self.assertEqual(max_active, 1)
        self.assertEqual(self.module._moderation_target_locks, {})

    def test_target_moderation_lock_cleans_entry_after_handler_error(self):
        async def failing_handler(message):
            raise RuntimeError("moderation failed")

        wrapped = self.module.serialize_target_moderation(failing_handler)
        message = self.make_message()
        message.reply_to_message = SimpleNamespace(
            sender_chat=None,
            from_user=SimpleNamespace(id=88),
        )
        with self.assertRaisesRegex(RuntimeError, "moderation failed"):
            asyncio.run(wrapped(message))
        self.assertEqual(self.module._moderation_target_locks, {})


if __name__ == "__main__":
    unittest.main()
