"""Tests for the private customer store router."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import aiogram


@unittest.skipUnless(
    aiogram.__version__.split(".", 1)[0] == "3",
    "Customer store router is tested in the isolated aiogram 3 job",
)
class CustomerStoreRouterTests(unittest.TestCase):
    def setUp(self):
        from app import customer_store_v3
        self.module = customer_store_v3

    def make_message(self, chat_type="private", user_id=12345):
        return SimpleNamespace(
            chat=SimpleNamespace(type=chat_type),
            from_user=SimpleNamespace(id=user_id, is_bot=False) if user_id is not None else None,
        )

    def test_private_customer_identity_is_required(self):
        self.assertTrue(self.module._is_private_customer(self.make_message()))
        self.assertFalse(
            self.module._is_private_customer(self.make_message(chat_type="group"))
        )
        self.assertFalse(
            self.module._is_private_customer(self.make_message(user_id=None))
        )

    def test_group_status_values_support_aiogram_enums_and_strings(self):
        self.assertEqual(
            self.module._status_value(SimpleNamespace(status="administrator")),
            "administrator",
        )
        self.assertEqual(
            self.module._status_value(
                SimpleNamespace(status=SimpleNamespace(value="creator"))
            ),
            "creator",
        )

    def test_buyer_must_be_group_admin_and_guard_must_be_present(self):
        message = SimpleNamespace(
            from_user=SimpleNamespace(id=12345),
            bot=SimpleNamespace(
                get_chat_member=AsyncMock(side_effect=[
                    SimpleNamespace(status="administrator"),
                    SimpleNamespace(
                        status="administrator",
                        can_delete_messages=True,
                        can_restrict_members=True,
                    ),
                ]),
                get_me=AsyncMock(return_value=SimpleNamespace(id=999)),
            ),
        )
        allowed, reason = asyncio.run(
            self.module._verify_group_purchase_access(message, -100123, ("guard",))
        )
        self.assertTrue(allowed)
        self.assertEqual(reason, "")

    def test_guard_without_moderation_permissions_cannot_be_purchased(self):
        message = SimpleNamespace(
            from_user=SimpleNamespace(id=12345),
            bot=SimpleNamespace(
                get_chat_member=AsyncMock(side_effect=[
                    SimpleNamespace(status="administrator"),
                    SimpleNamespace(
                        status="administrator",
                        can_delete_messages=False,
                        can_restrict_members=True,
                    ),
                ]),
                get_me=AsyncMock(return_value=SimpleNamespace(id=999)),
            ),
        )
        allowed, reason = asyncio.run(
            self.module._verify_group_purchase_access(message, -100123, ("guard",))
        )
        self.assertFalse(allowed)
        self.assertIn("حذف پیام", reason)

    def test_non_admin_cannot_create_group_order(self):
        message = SimpleNamespace(
            from_user=SimpleNamespace(id=12345),
            bot=SimpleNamespace(
                get_chat_member=AsyncMock(return_value=SimpleNamespace(status="member")),
                get_me=AsyncMock(return_value=SimpleNamespace(id=999)),
            ),
        )
        allowed, reason = asyncio.run(
            self.module._verify_group_purchase_access(message, -100123, ("guard",))
        )
        self.assertFalse(allowed)
        self.assertIn("مدیر گروه", reason)

    def test_receipt_submission_notifies_configured_owner(self):
        router = self.module.create_customer_store_router()
        handler = next(
            item.callback for item in router.message.handlers
            if item.callback.__name__ == "receive_receipt"
        )
        message = SimpleNamespace(
            chat=SimpleNamespace(type="private", id=12345),
            from_user=SimpleNamespace(id=12345, is_bot=False),
            caption="/receipt 17 paid",
            document=SimpleNamespace(file_id="receipt-document-id"),
            photo=[],
            bot=SimpleNamespace(send_message=AsyncMock()),
            answer=AsyncMock(),
        )
        with patch.object(self.module, "OWNER_TELEGRAM_ID", 987654321), patch.object(
            self.module, "submit_payment"
        ) as submit:
            asyncio.run(handler(message))
        submit.assert_called_once_with(17, 12345, "receipt-document-id", "paid")
        message.bot.send_message.assert_awaited_once()
        self.assertEqual(
            message.bot.send_message.await_args.args[0], 987654321
        )

    def test_buy_rejects_malformed_negative_group_id(self):
        router = self.module.create_customer_store_router()
        handler = next(
            item.callback for item in router.message.handlers
            if item.callback.__name__ == "buy_plan"
        )
        message = SimpleNamespace(
            chat=SimpleNamespace(type="private"),
            from_user=SimpleNamespace(id=12345, is_bot=False),
            text="/buy guard-month --100",
            answer=AsyncMock(),
        )
        asyncio.run(handler(message))
        message.answer.assert_awaited_once_with(
            "شناسه گروه باید عددی و منفی باشد."
        )

    def test_router_registers_private_customer_workflows(self):
        router = self.module.create_customer_store_router()
        callbacks = [handler.callback.__name__ for handler in router.message.handlers]
        self.assertEqual(
            callbacks,
            ["show_plans", "buy_plan", "show_customer_orders", "cancel_customer_order", "receive_receipt"],
        )


if __name__ == "__main__":
    unittest.main()
