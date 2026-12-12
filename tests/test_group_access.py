"""Tests for the explicit multi-group access boundary."""
import asyncio
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

from aiogram import Bot, Dispatcher, types
from aiogram.dispatcher.handler import CancelHandler

from app import group_access


class AllowedGroupTests(unittest.TestCase):
    def test_only_the_configured_group_is_allowed(self):
        with patch.object(group_access, "ALLOWED_GROUP_ID", -1001234567890), patch.object(
            group_access, "ALLOWED_GROUP_IDS", frozenset()
        ):
            self.assertTrue(group_access.is_allowed_group(-1001234567890))
            self.assertFalse(group_access.is_allowed_group(-1009876543210))
            self.assertFalse(group_access.is_allowed_group(1234567890))

    def test_missing_group_id_denies_every_group(self):
        with patch.object(group_access, "ALLOWED_GROUP_ID", None), patch.object(
            group_access, "ALLOWED_GROUP_IDS", frozenset()
        ):
            self.assertFalse(group_access.is_allowed_group(-1001234567890))
            self.assertFalse(group_access.is_allowed_group(-1009876543210))


    def test_message_middleware_cancels_updates_from_other_groups(self):
        middleware = group_access.AllowedGroupMiddleware()
        message = SimpleNamespace(chat=SimpleNamespace(id=-1009876543210, type="supergroup"))
        with patch.object(group_access, "ALLOWED_GROUP_ID", -1001234567890), patch.object(
            group_access, "ALLOWED_GROUP_IDS", frozenset()
        ):
            with self.assertRaises(CancelHandler):
                asyncio.run(middleware.on_process_message(message, {}))

    def test_message_middleware_allows_only_the_configured_group(self):
        middleware = group_access.AllowedGroupMiddleware()
        message = SimpleNamespace(chat=SimpleNamespace(id=-1001234567890, type="supergroup"))
        with patch.object(group_access, "ALLOWED_GROUP_ID", -1001234567890), patch.object(
            group_access, "ALLOWED_GROUP_IDS", frozenset()
        ):
            asyncio.run(middleware.on_process_message(message, {}))

    def test_membership_update_is_cancelled_before_handler_dispatch(self):
        middleware = group_access.AllowedGroupMiddleware()
        chat = SimpleNamespace(id=-1009876543210, type="supergroup")
        update = SimpleNamespace(
            message=None,
            edited_message=None,
            my_chat_member=SimpleNamespace(chat=chat),
            callback_query=None,
        )
        with patch.object(group_access, "ALLOWED_GROUP_ID", -1001234567890), patch.object(
            group_access, "ALLOWED_GROUP_IDS", frozenset()
        ):
            with self.assertRaises(CancelHandler):
                asyncio.run(middleware.on_pre_process_update(update, {}))

    def test_pre_dispatch_rejects_all_message_update_variants_outside_group(self):
        middleware = group_access.AllowedGroupMiddleware()
        denied_chat = SimpleNamespace(id=-1009876543210, type="supergroup")
        variants = (
            "message", "edited_message", "channel_post", "edited_channel_post"
        )
        with patch.object(group_access, "ALLOWED_GROUP_ID", -1001234567890), patch.object(
            group_access, "ALLOWED_GROUP_IDS", frozenset()
        ):
            for variant in variants:
                with self.subTest(update_field=variant):
                    source = SimpleNamespace(chat=denied_chat)
                    update = SimpleNamespace(**{
                        name: (source if name == variant else None)
                        for name in variants
                    }, my_chat_member=None, callback_query=None)
                    with self.assertRaises(CancelHandler):
                        asyncio.run(middleware.on_pre_process_update(update, {}))

    def test_pre_dispatch_rejects_callback_from_another_group(self):
        middleware = group_access.AllowedGroupMiddleware()
        update = SimpleNamespace(
            message=None,
            edited_message=None,
            channel_post=None,
            edited_channel_post=None,
            my_chat_member=None,
            callback_query=SimpleNamespace(
                message=SimpleNamespace(chat=SimpleNamespace(id=-1009876543210, type="supergroup"))
            ),
        )
        with patch.object(group_access, "ALLOWED_GROUP_ID", -1001234567890), patch.object(
            group_access, "ALLOWED_GROUP_IDS", frozenset()
        ):
            with self.assertRaises(CancelHandler):
                asyncio.run(middleware.on_pre_process_update(update, {}))

    def test_pre_dispatch_allows_callback_from_authorized_group(self):
        middleware = group_access.AllowedGroupMiddleware()
        update = SimpleNamespace(
            message=None,
            edited_message=None,
            channel_post=None,
            edited_channel_post=None,
            my_chat_member=None,
            callback_query=SimpleNamespace(
                message=SimpleNamespace(chat=SimpleNamespace(id=-1001234567890, type="supergroup"))
            ),
        )
        with patch.object(group_access, "ALLOWED_GROUP_ID", -1001234567890), patch.object(
            group_access, "ALLOWED_GROUP_IDS", frozenset()
        ):
            asyncio.run(middleware.on_pre_process_update(update, {}))

    def test_dispatcher_message_pipeline_blocks_unlisted_group_before_handlers(self):
        bot = Bot(token="123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi")
        dispatcher = Dispatcher(bot)
        dispatcher.middleware.setup(group_access.AllowedGroupMiddleware())
        message = types.Message(
            message_id=1,
            date=int(datetime.now().timestamp()),
            chat=types.Chat(id=-1009876543210, type="supergroup"),
            from_user=types.User(id=55, is_bot=False, first_name="Member"),
        )
        update = types.Update(update_id=1, message=message)
        # Aiogram 2 may re-parse nested Telegram objects while constructing
        # Update; restore the required sender on the parsed message fixture.
        update.message.from_user = types.User(
            id=55, is_bot=False, first_name="Member"
        )
        handler_called = []

        async def handler(_message):
            handler_called.append(True)

        dispatcher.register_message_handler(handler)
        with patch.object(group_access, "ALLOWED_GROUP_ID", -1001234567890), patch.object(
            group_access, "ALLOWED_GROUP_IDS", frozenset()
        ):
            # Exercise the real update pipeline so the pre-dispatch allowlist
            # middleware runs before Aiogram's FSM/state filters.
            result = asyncio.run(dispatcher.process_update(update))

        self.assertEqual(handler_called, [])

    def test_multiple_explicitly_allowlisted_groups_are_accepted(self):
        middleware = group_access.AllowedGroupMiddleware()
        for chat_id in (-1001234567890, -1009876543210):
            with self.subTest(chat_id=chat_id):
                update = SimpleNamespace(
                    message=SimpleNamespace(
                        chat=SimpleNamespace(id=chat_id, type="supergroup")
                    ),
                    edited_message=None,
                    channel_post=None,
                    edited_channel_post=None,
                    my_chat_member=None,
                    callback_query=None,
                )
                with patch.object(
                    group_access, "ALLOWED_GROUP_IDS",
                    frozenset({-1001234567890, -1009876543210})
                ):
                    asyncio.run(middleware.on_pre_process_update(update, {}))

    def test_unlisted_group_is_rejected_with_multi_group_allowlist(self):
        with patch.object(
            group_access, "ALLOWED_GROUP_ID", None
        ), patch.object(
            group_access, "ALLOWED_GROUP_IDS",
            frozenset({-1001234567890, -1009876543210})
        ):
            self.assertFalse(group_access.is_allowed_group(-1005555555555))
            self.assertTrue(group_access.is_allowed_group(-1009876543210))

    def test_pre_dispatch_rejects_channel_even_if_id_matches(self):
        middleware = group_access.AllowedGroupMiddleware()
        update = SimpleNamespace(
            message=SimpleNamespace(
                chat=SimpleNamespace(id=-1001234567890, type="channel")
            ),
            edited_message=None,
            channel_post=None,
            edited_channel_post=None,
            my_chat_member=None,
            callback_query=None,
        )
        with patch.object(group_access, "ALLOWED_GROUP_ID", -1001234567890), patch.object(
            group_access, "ALLOWED_GROUP_IDS", frozenset()
        ):
            with self.assertRaises(CancelHandler):
                asyncio.run(middleware.on_pre_process_update(update, {}))

    def test_message_middleware_rejects_private_chat_even_if_id_matches(self):
        middleware = group_access.AllowedGroupMiddleware()
        message = SimpleNamespace(
            chat=SimpleNamespace(id=-1001234567890, type="private")
        )
        with patch.object(group_access, "ALLOWED_GROUP_ID", -1001234567890), patch.object(
            group_access, "ALLOWED_GROUP_IDS", frozenset()
        ):
            with self.assertRaises(CancelHandler):
                asyncio.run(middleware.on_process_message(message, {}))

    def test_pre_dispatch_rejects_updates_without_group_context(self):
        middleware = group_access.AllowedGroupMiddleware()
        update = SimpleNamespace(
            message=None,
            edited_message=None,
            channel_post=None,
            edited_channel_post=None,
            my_chat_member=None,
            callback_query=None,
            inline_query=SimpleNamespace(query="hello"),
        )
        with patch.object(group_access, "ALLOWED_GROUP_ID", -1001234567890), patch.object(
            group_access, "ALLOWED_GROUP_IDS", frozenset()
        ):
            with self.assertRaises(CancelHandler):
                asyncio.run(middleware.on_pre_process_update(update, {}))

    def test_pre_dispatch_rejects_inline_callback_without_chat_message(self):
        middleware = group_access.AllowedGroupMiddleware()
        update = SimpleNamespace(
            message=None,
            edited_message=None,
            channel_post=None,
            edited_channel_post=None,
            my_chat_member=None,
            callback_query=SimpleNamespace(
                message=None, inline_message_id="inline-message-id"
            ),
        )
        with patch.object(group_access, "ALLOWED_GROUP_ID", -1001234567890), patch.object(
            group_access, "ALLOWED_GROUP_IDS", frozenset()
        ):
            with self.assertRaises(CancelHandler):
                asyncio.run(middleware.on_pre_process_update(update, {}))

    def test_membership_hook_rejects_non_group_chat(self):
        middleware = group_access.AllowedGroupMiddleware()
        update = SimpleNamespace(
            chat=SimpleNamespace(id=-1001234567890, type="channel")
        )
        with patch.object(group_access, "ALLOWED_GROUP_ID", -1001234567890), patch.object(
            group_access, "ALLOWED_GROUP_IDS", frozenset()
        ):
            with self.assertRaises(CancelHandler):
                asyncio.run(middleware.on_process_my_chat_member(update, {}))

    def test_membership_hook_rejects_another_group(self):
        middleware = group_access.AllowedGroupMiddleware()
        update = SimpleNamespace(
            chat=SimpleNamespace(id=-1009876543210, type="supergroup")
        )
        with patch.object(group_access, "ALLOWED_GROUP_ID", -1001234567890), patch.object(
            group_access, "ALLOWED_GROUP_IDS", frozenset()
        ):
            with self.assertRaises(CancelHandler):
                asyncio.run(middleware.on_process_my_chat_member(update, {}))

    def test_authorized_membership_update_passes(self):
        middleware = group_access.AllowedGroupMiddleware()
        chat = SimpleNamespace(id=-1001234567890, type="supergroup")
        update = SimpleNamespace(
            message=None,
            edited_message=None,
            my_chat_member=SimpleNamespace(chat=chat),
            callback_query=None,
        )
        with patch.object(group_access, "ALLOWED_GROUP_ID", -1001234567890), patch.object(
            group_access, "ALLOWED_GROUP_IDS", frozenset()
        ):
            asyncio.run(middleware.on_pre_process_update(update, {}))


    def test_pre_dispatch_rejects_private_message_even_if_group_id_is_configured(self):
        middleware = group_access.AllowedGroupMiddleware()
        update = SimpleNamespace(
            message=SimpleNamespace(
                chat=SimpleNamespace(id=1234567890, type="private")
            ),
            edited_message=None,
            channel_post=None,
            edited_channel_post=None,
            my_chat_member=None,
            callback_query=None,
        )
        with patch.object(group_access, "ALLOWED_GROUP_ID", -1001234567890), patch.object(
            group_access, "ALLOWED_GROUP_IDS", frozenset()
        ):
            with self.assertRaises(CancelHandler):
                asyncio.run(middleware.on_pre_process_update(update, {}))

if __name__ == "__main__":
    unittest.main()
