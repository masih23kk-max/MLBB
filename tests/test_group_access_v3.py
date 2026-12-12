"""Contract tests for the isolated aiogram 3 group-access adapter."""
import asyncio
import unittest
import aiogram
from types import SimpleNamespace
from unittest.mock import patch

from app import group_access_v3


class AllowedGroupMiddlewareV3Tests(unittest.TestCase):
    def setUp(self):
        self.middleware = group_access_v3.AllowedGroupMiddleware()
        self.allowed = SimpleNamespace(id=-1001234567890, type="supergroup")
        self.denied = SimpleNamespace(id=-1009876543210, type="supergroup")

    def make_update(self, **values):
        defaults = {
            "message": None,
            "edited_message": None,
            "channel_post": None,
            "edited_channel_post": None,
            "my_chat_member": None,
            "chat_member": None,
            "callback_query": None,
        }
        defaults.update(values)
        return SimpleNamespace(**defaults)

    def invoke(self, event):
        called = []

        async def handler(received_event, data):
            called.append((received_event, data))
            return "handled"

        data = {"bot": object()}
        with patch.object(
            group_access_v3, "ALLOWED_GROUP_ID", self.allowed.id
        ), patch.object(group_access_v3, "ALLOWED_GROUP_IDS", frozenset()):
            result = asyncio.run(self.middleware(handler, event, data))
        return result, called

    @unittest.skipUnless(
        aiogram.__version__.split(".", 1)[0] == "3",
        "Dispatcher registration is exercised in the isolated aiogram 3 CI job",
    )
    def test_middleware_registers_on_real_aiogram3_dispatcher(self):
        from aiogram import Dispatcher

        dispatcher = Dispatcher()
        dispatcher.update.outer_middleware(self.middleware)
        self.assertIsNotNone(dispatcher)

    def test_edited_message_from_allowed_group_reaches_handler(self):
        update = self.make_update(
            edited_message=SimpleNamespace(chat=self.allowed)
        )
        result, called = self.invoke(update)
        self.assertEqual(result, "handled")
        self.assertEqual(len(called), 1)

    def test_edited_channel_post_is_dropped(self):
        channel = SimpleNamespace(id=self.allowed.id, type="channel")
        update = self.make_update(
            edited_channel_post=SimpleNamespace(chat=channel)
        )
        result, called = self.invoke(update)
        self.assertIsNone(result)
        self.assertEqual(called, [])

    def test_chat_member_update_from_allowed_group_reaches_handler(self):
        update = self.make_update(
            chat_member=SimpleNamespace(chat=self.allowed)
        )
        result, called = self.invoke(update)
        self.assertEqual(result, "handled")
        self.assertEqual(len(called), 1)

    def test_allowed_group_message_reaches_handler(self):
        update = self.make_update(
            message=SimpleNamespace(chat=self.allowed)
        )
        result, called = self.invoke(update)
        self.assertEqual(result, "handled")
        self.assertEqual(len(called), 1)
        self.assertIs(called[0][0], update)

    def test_unlisted_group_is_dropped_before_handler(self):
        update = self.make_update(
            message=SimpleNamespace(chat=self.denied)
        )
        result, called = self.invoke(update)
        self.assertIsNone(result)
        self.assertEqual(called, [])

    def test_private_chat_is_dropped_even_if_chat_id_is_allowlisted(self):
        private = SimpleNamespace(id=self.allowed.id, type="private")
        update = self.make_update(message=SimpleNamespace(chat=private))
        result, called = self.invoke(update)
        self.assertIsNone(result)
        self.assertEqual(called, [])

    def test_channel_update_is_dropped_even_if_id_matches(self):
        channel = SimpleNamespace(id=self.allowed.id, type="channel")
        update = self.make_update(channel_post=SimpleNamespace(chat=channel))
        result, called = self.invoke(update)
        self.assertIsNone(result)
        self.assertEqual(called, [])

    def test_callback_query_from_allowed_group_reaches_handler(self):
        update = self.make_update(
            callback_query=SimpleNamespace(
                message=SimpleNamespace(chat=self.allowed)
            )
        )
        result, called = self.invoke(update)
        self.assertEqual(result, "handled")
        self.assertEqual(len(called), 1)

    def test_inline_callback_without_chat_context_is_dropped(self):
        update = self.make_update(
            callback_query=SimpleNamespace(
                message=None, inline_message_id="inline-id"
            )
        )
        result, called = self.invoke(update)
        self.assertIsNone(result)
        self.assertEqual(called, [])

    def test_bot_membership_update_is_scoped_to_allowlisted_group(self):
        update = self.make_update(
            my_chat_member=SimpleNamespace(chat=self.allowed)
        )
        result, called = self.invoke(update)
        self.assertEqual(result, "handled")
        self.assertEqual(len(called), 1)

    def test_member_update_from_another_group_is_dropped(self):
        update = self.make_update(
            chat_member=SimpleNamespace(chat=self.denied)
        )
        result, called = self.invoke(update)
        self.assertIsNone(result)
        self.assertEqual(called, [])

    def test_updates_without_group_context_are_dropped(self):
        update = self.make_update(
            inline_query=SimpleNamespace(query="not a group update")
        )
        result, called = self.invoke(update)
        self.assertIsNone(result)
        self.assertEqual(called, [])

    def test_owner_activation_message_can_reach_router_before_entitlement(self):
        owner = SimpleNamespace(id=987654321)
        message = SimpleNamespace(chat=self.denied, from_user=owner, sender_chat=None, text='گارد فعال')
        update = self.make_update(message=message)
        with patch.object(group_access_v3, 'OWNER_TELEGRAM_ID', 987654321), patch.object(group_access_v3, 'is_owner', return_value=True), patch.object(group_access_v3, 'parse_owner_activation_command', return_value=('activate', 'guard', 'active')):
            result, called = self.invoke(update)
        self.assertEqual(result, 'handled')
        self.assertEqual(len(called), 1)

    def test_owner_payment_command_is_allowed_only_in_private_chat(self):
        owner = SimpleNamespace(id=987654321)
        private = SimpleNamespace(id=987654321, type="private")
        message = SimpleNamespace(
            chat=private, from_user=owner, sender_chat=None, text="/payments"
        )
        update = self.make_update(message=message)
        with patch.object(group_access_v3, "OWNER_TELEGRAM_ID", 987654321), patch.object(
            group_access_v3, "is_owner", return_value=True
        ):
            result, called = self.invoke(update)
        self.assertEqual(result, "handled")
        self.assertEqual(len(called), 1)

    def test_non_owner_private_payment_command_is_dropped(self):
        message = SimpleNamespace(
            chat=SimpleNamespace(id=12345, type="private"),
            from_user=SimpleNamespace(id=987654322),
            sender_chat=None, text="/payments",
        )
        update = self.make_update(message=message)
        with patch.object(group_access_v3, "OWNER_TELEGRAM_ID", 987654321), patch.object(
            group_access_v3, "is_owner", return_value=False
        ):
            result, called = self.invoke(update)
        self.assertIsNone(result)
        self.assertEqual(called, [])

    def test_customer_private_store_commands_are_allowed(self):
        customer = SimpleNamespace(id=123456789, is_bot=False)
        private = SimpleNamespace(id=123456789, type="private")
        message = SimpleNamespace(
            chat=private, from_user=customer, sender_chat=None, text="/plans"
        )
        update = self.make_update(message=message)
        with patch.object(group_access_v3, "OWNER_TELEGRAM_ID", 987654321):
            result, called = self.invoke(update)
        self.assertEqual(result, "handled")
        self.assertEqual(len(called), 1)

    def test_customer_store_commands_are_not_allowed_in_groups(self):
        customer = SimpleNamespace(id=123456789, is_bot=False)
        message = SimpleNamespace(
            chat=self.denied, from_user=customer, sender_chat=None, text="/plans"
        )
        update = self.make_update(message=message)
        with patch.object(group_access_v3, "OWNER_TELEGRAM_ID", 987654321):
            result, called = self.invoke(update)
        self.assertIsNone(result)
        self.assertEqual(called, [])

    def test_allowlist_rejects_bool_and_non_integer_chat_ids(self):
        self.assertFalse(group_access_v3.is_allowed_group(True))
        self.assertFalse(group_access_v3.is_allowed_group("-1001234567890"))


if __name__ == "__main__":
    unittest.main()
