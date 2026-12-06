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
            handler.callback.__name__: handler.callback
            for handler in dispatcher.message_handlers.handlers
        }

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
            with mock.patch.object(guard_bot, "ensure_group"), \\
                 mock.patch.object(guard_bot, "get_setting", return_value="1"), \\
                 mock.patch.object(guard_bot, "is_sender_admin",
                                   new=mock.AsyncMock(return_value=True)) as is_admin, \\
                 mock.patch.object(guard_bot, "safe_delete",
                                   new=mock.AsyncMock()) as delete:
                await self.handlers["moderate_media"](message)
                is_admin.assert_awaited_once_with(message)
                delete.assert_not_awaited()
        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
