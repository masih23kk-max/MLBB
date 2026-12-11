"""Focused tests for GUARD message-handler decisions."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest import mock

from aiogram import Bot

from app import guard_bot


class GuardHandlerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        dispatcher = guard_bot.build_dispatcher(Bot(token="123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi"))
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

    def make_message(self, **overrides):
        values = {
            "chat": SimpleNamespace(id=-100123, title="Test", type="supergroup"),
            "from_user": SimpleNamespace(id=55),
            "sender_chat": None,
            "text": "visit example.com",
            "entities": [],
            "caption": None,
            "caption_entities": [],
            "forward_date": None,
            "forward_from": None,
            "forward_from_chat": None,
            "forward_sender_name": None,
            "delete": mock.AsyncMock(),
        }
        values.update(overrides)
        return SimpleNamespace(**values)

    def run_handler(self, name, message, settings):
        async def run():
            with mock.patch.object(guard_bot, "ensure_group"), \
                 mock.patch.object(guard_bot, "get_setting",
                                   side_effect=lambda chat_id, key, default=None:
                                   settings.get(key, default)), \
                 mock.patch.object(guard_bot, "is_sender_admin",
                                   new=mock.AsyncMock(return_value=False)), \
                 mock.patch.object(guard_bot, "safe_delete",
                                   new=mock.AsyncMock()) as delete, \
                 mock.patch.object(guard_bot, "get_blocked_words", return_value=[]), \
                 mock.patch.object(guard_bot, "record_message", return_value=None):
                await self.handlers[name](message)
                return delete
        return asyncio.run(run())

    def test_text_handler_deletes_hidden_telegram_link_when_antilink_is_on(self):
        message = self.make_message(
            text="برای دیدن اینجا کلیک کن",
            entities=[SimpleNamespace(type="text_link", url="https://example.com")],
        )
        deleted = self.run_handler("moderate_text", message, {
            "guard_enabled": "1", "forwardlock_enabled": "0",
            "wordfilter_enabled": "0", "adfilter_enabled": "0",
            "antilink_enabled": "1", "antispam_enabled": "0",
        })
        deleted.assert_awaited_once()
        self.assertEqual(deleted.await_args.args[1], "delete_link")

    def test_media_handler_deletes_caption_with_hidden_link(self):
        message = self.make_message(
            caption="برای خرید اینجا کلیک کن",
            caption_entities=[SimpleNamespace(type="text_link", url="https://shop.example")],
        )
        deleted = self.run_handler("moderate_media", message, {
            "guard_enabled": "1", "forwardlock_enabled": "0",
            "medialock_enabled": "0", "wordfilter_enabled": "0",
            "adfilter_enabled": "0", "antilink_enabled": "1",
            "antispam_enabled": "0",
        })
        deleted.assert_awaited_once()
        self.assertEqual(deleted.await_args.args[1], "delete_link")

    def test_antispam_checks_media_without_caption(self):
        async def run():
            message = self.make_message(
                caption=None,
                photo=[SimpleNamespace(file_unique_id="photo-unique")],
                from_user=SimpleNamespace(id=55),
            )
            settings = {
                "guard_enabled": "1",
                "forwardlock_enabled": "0",
                "medialock_enabled": "0",
                "antispam_enabled": "1",
            }
            with mock.patch.object(guard_bot, "ensure_group"), \
                 mock.patch.object(guard_bot, "get_setting",
                                   side_effect=lambda chat_id, key, default=None:
                                   settings.get(key, default)), \
                 mock.patch.object(guard_bot, "is_sender_admin",
                                   new=mock.AsyncMock(return_value=False)), \
                 mock.patch.object(guard_bot, "record_message",
                                   return_value="duplicate") as record, \
                 mock.patch.object(guard_bot, "safe_delete",
                                   new=mock.AsyncMock()) as delete:
                await self.handlers["moderate_media"](message)
                record.assert_called_once_with(-100123, 55, "[media:photo-unique]")
                delete.assert_awaited_once_with(message, "delete_duplicate", "duplicate")
        asyncio.run(run())

    def test_antispam_media_caption_includes_media_identity(self):
        async def run():
            message = self.make_message(
                caption="same caption",
                photo=[SimpleNamespace(file_unique_id="photo-abc")],
                from_user=SimpleNamespace(id=55),
            )
            settings = {
                "guard_enabled": "1",
                "forwardlock_enabled": "0",
                "medialock_enabled": "0",
                "wordfilter_enabled": "0",
                "adfilter_enabled": "0",
                "antilink_enabled": "0",
                "antispam_enabled": "1",
            }
            with mock.patch.object(guard_bot, "ensure_group"), \
                 mock.patch.object(guard_bot, "get_setting",
                                   side_effect=lambda chat_id, key, default=None:
                                   settings.get(key, default)), \
                 mock.patch.object(guard_bot, "is_sender_admin",
                                   new=mock.AsyncMock(return_value=False)), \
                 mock.patch.object(guard_bot, "record_message",
                                   return_value=None) as record:
                await self.handlers["moderate_media"](message)
                record.assert_called_once_with(
                    -100123, 55, "[media:photo-abc] same caption"
                )
        asyncio.run(run())

    def test_media_handler_does_not_lookup_admin_when_no_filter_applies(self):
        async def run():
            message = self.make_message(caption=None)
            with mock.patch.object(guard_bot, "ensure_group"), \
                 mock.patch.object(guard_bot, "get_setting",
                                   side_effect=lambda chat_id, key, default=None:
                                   {"guard_enabled": "1", "forwardlock_enabled": "0",
                                    "medialock_enabled": "0"}.get(key, default)), \
                 mock.patch.object(guard_bot, "is_sender_admin",
                                   new=mock.AsyncMock()) as is_admin, \
                 mock.patch.object(guard_bot, "safe_delete",
                                   new=mock.AsyncMock()) as delete:
                await self.handlers["moderate_media"](message)
                is_admin.assert_not_awaited()
                delete.assert_not_awaited()
        asyncio.run(run())

    def test_admin_is_exempt_from_text_filters(self):
        async def run():
            message = self.make_message(text="https://example.com")
            with mock.patch.object(guard_bot, "ensure_group"), \
                 mock.patch.object(guard_bot, "get_setting", return_value="1"), \
                 mock.patch.object(guard_bot, "is_sender_admin",
                                   new=mock.AsyncMock(return_value=True)) as is_admin, \
                 mock.patch.object(guard_bot, "safe_delete",
                                   new=mock.AsyncMock()) as delete:
                await self.handlers["moderate_text"](message)
                is_admin.assert_awaited_once_with(message)
                delete.assert_not_awaited()
        asyncio.run(run())

    def test_text_ad_filter_does_not_delete_non_promotional_link(self):
        message = self.make_message(text="فروشنده معتبر https://example.com")
        deleted = self.run_handler("moderate_text", message, {
            "guard_enabled": "1", "forwardlock_enabled": "0",
            "wordfilter_enabled": "0", "adfilter_enabled": "1",
            "antilink_enabled": "0", "antispam_enabled": "0",
        })
        deleted.assert_not_awaited()

    def test_forward_lock_deletes_forwarded_media(self):
        message = self.make_message(
            forward_from_chat=SimpleNamespace(id=-2001)
        )
        deleted = self.run_handler("moderate_media", message, {
            "guard_enabled": "1", "forwardlock_enabled": "1",
            "medialock_enabled": "0", "wordfilter_enabled": "0",
            "adfilter_enabled": "0", "antilink_enabled": "0",
            "antispam_enabled": "0",
        })
        deleted.assert_awaited_once()
        self.assertEqual(deleted.await_args.args[1], "delete_forwarded")

    def test_admin_is_exempt_from_media_caption_and_media_lock(self):
        async def run():
            message = self.make_message(caption="https://example.com")
            with mock.patch.object(guard_bot, "ensure_group"), \
                 mock.patch.object(guard_bot, "get_setting", return_value="1"), \
                 mock.patch.object(guard_bot, "is_sender_admin",
                                   new=mock.AsyncMock(return_value=True)) as is_admin, \
                 mock.patch.object(guard_bot, "safe_delete",
                                   new=mock.AsyncMock()) as delete:
                await self.handlers["moderate_media"](message)
                is_admin.assert_awaited_once_with(message)
                delete.assert_not_awaited()
        asyncio.run(run())

    def test_welcome_handler_registers_group_and_welcomes_human_members(self):
        async def run():
            dispatcher = guard_bot.build_dispatcher(
                Bot(token="123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi")
            )
            handler = next(
                item.handler for item in dispatcher.message_handlers.handlers
                if item.callback.__name__ == "new_members"
            )
            human = SimpleNamespace(is_bot=False, full_name="Test User")
            bot_user = SimpleNamespace(is_bot=True, full_name="Another Bot")
            message = self.make_message(new_chat_members=[human, bot_user])
            message.reply = mock.AsyncMock()
            with mock.patch.object(guard_bot, "ensure_group") as ensure, \
                 mock.patch.object(guard_bot, "get_setting", return_value="1"):
                await handler(message)
                ensure.assert_called_once_with(-100123, "Test")
                message.reply.assert_awaited_once_with("خوش اومدی Test User! 🌱")
        asyncio.run(run())

    def test_welcome_handler_stays_silent_when_disabled(self):
        async def run():
            dispatcher = guard_bot.build_dispatcher(
                Bot(token="123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi")
            )
            handler = next(
                item.callback for item in dispatcher.message_handlers.handlers
                if item.callback.__name__ == "new_members"
            )
            message = self.make_message(
                new_chat_members=[SimpleNamespace(is_bot=False, full_name="Test User")]
            )
            message.reply = mock.AsyncMock()
            with mock.patch.object(guard_bot, "ensure_group"), \
                 mock.patch.object(guard_bot, "get_setting", return_value="0"):
                await handler(message)
                message.reply.assert_not_awaited()
        asyncio.run(run())



    def test_toggle_handler_accepts_command_with_bot_username(self):
        async def run():
            dispatcher = guard_bot.build_dispatcher(
                Bot(token="123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi")
            )
            handler = next(
                item.callback for item in dispatcher.message_handlers.handlers
                if item.callback.__name__ == "toggle_settings"
            )
            message = self.make_message()
            message.get_command = lambda: "/antilink_on@MLBBGuardBot"
            message.from_user = SimpleNamespace(id=55)
            message.reply = mock.AsyncMock()
            with mock.patch.object(
                guard_bot, "require_admin", new=mock.AsyncMock(return_value=True)
            ), mock.patch.object(guard_bot, "ensure_group"), mock.patch.object(
                guard_bot, "set_setting"
            ) as set_setting, mock.patch.object(guard_bot, "safe_log_action"):
                await handler(message)
                set_setting.assert_called_once_with(-100123, "antilink_enabled", "1")
        asyncio.run(run())


    def test_normalized_command_removes_slash_and_bot_username(self):
        message = SimpleNamespace(
            get_command=lambda: "/antilink_on@MLBBGuardBot"
        )
        self.assertEqual(
            guard_bot.get_normalized_command(message), "antilink_on"
        )

    def test_normalized_command_handles_plain_slash_command(self):
        message = SimpleNamespace(get_command=lambda: "/clearwarns")
        self.assertEqual(
            guard_bot.get_normalized_command(message), "clearwarns"
        )


    def test_moderation_actor_prefers_sender_chat_over_compatibility_user(self):
        message = SimpleNamespace(
            from_user=SimpleNamespace(id=108796882),
            sender_chat=SimpleNamespace(id=-100987654),
        )
        self.assertEqual(guard_bot.get_moderation_actor_id(message), -100987654)

    def test_moderation_actor_falls_back_to_user_when_no_sender_chat(self):
        message = SimpleNamespace(
            from_user=SimpleNamespace(id=55),
            sender_chat=None,
        )
        self.assertEqual(guard_bot.get_moderation_actor_id(message), 55)

    def test_antispam_uses_sender_chat_id_when_compatibility_user_is_present(self):
        async def run():
            message = self.make_message(
                text="same post",
                sender_chat=SimpleNamespace(id=-100987654),
                from_user=SimpleNamespace(id=108796882),
            )
            with mock.patch.object(guard_bot, "ensure_group"), \
                 mock.patch.object(guard_bot, "get_setting",
                                   side_effect=lambda chat_id, key, default=None:
                                   {"guard_enabled": "1", "antispam_enabled": "1"}.get(key, default)), \
                 mock.patch.object(guard_bot, "is_sender_admin",
                                   new=mock.AsyncMock(return_value=False)), \
                 mock.patch.object(guard_bot, "record_message", return_value=None) as record:
                await self.handlers["moderate_text"](message)
                record.assert_called_once_with(-100123, -100987654, "same post")
        asyncio.run(run())

if __name__ == "__main__":
    unittest.main()
