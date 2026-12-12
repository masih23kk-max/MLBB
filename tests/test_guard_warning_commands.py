"""Focused tests for GUARD warning and warning-limit commands."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest import mock

from aiogram import Bot

from app import guard_bot


class GuardWarningCommandTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        dispatcher = guard_bot.build_dispatcher(
            Bot(token="123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi")
        )
        cls.handlers = {
            handler.handler.__name__: handler.handler
            for handler in dispatcher.message_handlers.handlers
        }

    def make_message(self, command="warn", target=None, args=""):
        target = target or SimpleNamespace(
            id=77, is_bot=False, full_name="Target"
        )
        return SimpleNamespace(
            chat=SimpleNamespace(id=-100123, title="Test", type="supergroup"),
            from_user=SimpleNamespace(id=55),
            bot=SimpleNamespace(
                get_chat_member=mock.AsyncMock(
                    return_value=SimpleNamespace(status="member")
                )
            ),
            reply_to_message=SimpleNamespace(from_user=target, sender_chat=None),
            reply=mock.AsyncMock(),
            get_args=lambda: args,
            get_command=lambda: "/" + command,
        )

    def run_handler(self, name, message):
        async def run():
            with mock.patch.object(
                guard_bot, "require_admin", new=mock.AsyncMock(return_value=True)
            ):
                await self.handlers[name](message)
        asyncio.run(run())

    def test_warn_records_only_verified_active_member(self):
        message = self.make_message(args="Repeated spam")
        with mock.patch.object(guard_bot, "add_warning") as add_warning, \
             mock.patch.object(guard_bot, "count_warnings", return_value=1), \
             mock.patch.object(guard_bot, "get_setting", return_value="3"), \
             mock.patch.object(guard_bot, "safe_log_action") as log_action:
            self.run_handler("warn_user", message)
        add_warning.assert_called_once_with(
            -100123, 77, 55, "Repeated spam"
        )
        log_action.assert_called_once()
        message.reply.assert_awaited_once()

    def test_warn_refuses_administrator(self):
        message = self.make_message()
        message.bot.get_chat_member.return_value = SimpleNamespace(
            status="administrator"
        )
        with mock.patch.object(guard_bot, "add_warning") as add_warning:
            self.run_handler("warn_user", message)
        add_warning.assert_not_called()
        message.reply.assert_awaited_once()

    def test_warn_refuses_departed_member(self):
        message = self.make_message()
        message.bot.get_chat_member.return_value = SimpleNamespace(
            status="left", is_member=False
        )
        with mock.patch.object(guard_bot, "add_warning") as add_warning:
            self.run_handler("warn_user", message)
        add_warning.assert_not_called()
        message.reply.assert_awaited_once()

    def test_warn_fails_closed_when_telegram_member_lookup_fails(self):
        class TelegramUnavailable(Exception):
            pass

        message = self.make_message()
        message.bot.get_chat_member.side_effect = TelegramUnavailable("offline")
        with mock.patch.object(guard_bot, "TelegramAPIError", TelegramUnavailable), \
             mock.patch.object(guard_bot, "add_warning") as add_warning:
            self.run_handler("warn_user", message)
        add_warning.assert_not_called()
        message.reply.assert_awaited_once()

    def test_warn_refuses_bot_and_commanding_admin_without_lookup(self):
        targets = (
            SimpleNamespace(id=77, is_bot=True, full_name="Bot"),
            SimpleNamespace(id=55, is_bot=False, full_name="Commanding admin"),
        )
        for target in targets:
            with self.subTest(target=target.full_name):
                message = self.make_message(target=target)
                with mock.patch.object(guard_bot, "add_warning") as add_warning:
                    self.run_handler("warn_user", message)
                message.bot.get_chat_member.assert_not_awaited()
                add_warning.assert_not_called()
                message.reply.assert_awaited_once()

    def test_warning_limit_accepts_boundary_values(self):
        for value in ("2", "10"):
            with self.subTest(value=value):
                message = self.make_message(command="warnlimit", args=value)
                with mock.patch.object(guard_bot, "ensure_group"), \
                     mock.patch.object(guard_bot, "set_setting") as set_setting, \
                     mock.patch.object(guard_bot, "safe_log_action"):
                    self.run_handler("set_warning_limit", message)
                set_setting.assert_called_once_with(-100123, "warning_limit", value)
                message.reply.assert_awaited_once()

    def test_warning_limit_rejects_out_of_range_and_invalid_values(self):
        for value in ("1", "11", "abc", ""):
            with self.subTest(value=value):
                message = self.make_message(command="warnlimit", args=value)
                with mock.patch.object(guard_bot, "ensure_group"), \
                     mock.patch.object(guard_bot, "set_setting") as set_setting:
                    self.run_handler("set_warning_limit", message)
                set_setting.assert_not_called()
                message.reply.assert_awaited_once()


    def test_warning_limit_handles_missing_argument_without_crashing(self):
        message = self.make_message(command="warnlimit", args=None)
        with mock.patch.object(guard_bot, "ensure_group"), \
             mock.patch.object(guard_bot, "set_setting") as set_setting:
            self.run_handler("set_warning_limit", message)
        set_setting.assert_not_called()
        message.reply.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
