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
        self.assertEqual(len(self.router.message.handlers), 3)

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


if __name__ == "__main__":
    unittest.main()
