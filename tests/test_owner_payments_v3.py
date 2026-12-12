"""Tests for the private owner payment inbox."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import aiogram


@unittest.skipUnless(
    aiogram.__version__.split(".", 1)[0] == "3",
    "Owner payment router is tested in the isolated aiogram 3 job",
)


class OwnerPaymentsRouterTests(unittest.TestCase):
    def setUp(self):
        from app import owner_payments_v3
        self.module = owner_payments_v3

    def make_message(self, chat_type="private", user_id=12345):
        return SimpleNamespace(
            chat=SimpleNamespace(type=chat_type),
            from_user=SimpleNamespace(id=user_id) if user_id is not None else None,
        )

    def test_only_configured_owner_in_private_chat_is_authorized(self):
        with patch.object(self.module, "OWNER_TELEGRAM_ID", 12345):
            self.assertTrue(self.module._is_owner_private(self.make_message()))
            self.assertFalse(
                self.module._is_owner_private(
                    self.make_message(user_id=12346)
                )
            )
            self.assertFalse(
                self.module._is_owner_private(
                    self.make_message(chat_type="supergroup")
                )
            )
            self.assertFalse(
                self.module._is_owner_private(
                    self.make_message(user_id=None)
                )
            )

    def test_missing_owner_configuration_denies_all_commands(self):
        with patch.object(self.module, "OWNER_TELEGRAM_ID", None):
            self.assertFalse(
                self.module._is_owner_private(self.make_message())
            )


    def test_catalog_output_uses_real_line_breaks(self):
        import asyncio
        from unittest.mock import AsyncMock

        router = self.module.create_owner_payments_router()
        handler = next(
            item.callback for item in router.message.handlers
            if item.callback.__name__ == "show_catalog"
        )
        message = self.make_message(user_id=12345)
        message.answer = AsyncMock()
        with patch.object(self.module, "OWNER_TELEGRAM_ID", 12345), patch.object(
            self.module, "list_active_plans", return_value=[
                {
                    "plan_code": "guard30", "title": "پلن گارد",
                    "duration_days": 30, "amount_minor": 500000,
                    "currency": "IRT", "services": ["guard"],
                }
            ],
        ):
            asyncio.run(handler(message))
        rendered = message.answer.await_args.args[0]
        self.assertIn("\\n", rendered)
        self.assertNotIn("\\\\n", rendered)

    def test_catalog_add_usage_uses_real_line_break(self):
        import asyncio
        from unittest.mock import AsyncMock

        router = self.module.create_owner_payments_router()
        handler = next(
            item.callback for item in router.message.handlers
            if item.callback.__name__ == "add_catalog_plan"
        )
        message = self.make_message(user_id=12345)
        message.text = "/catalog_add"
        message.answer = AsyncMock()
        with patch.object(self.module, "OWNER_TELEGRAM_ID", 12345):
            asyncio.run(handler(message))
        rendered = message.answer.await_args.args[0]
        self.assertIn("\\n", rendered)
        self.assertNotIn("\\\\n", rendered)

    def test_router_registers_only_three_owner_commands(self):
        router = self.module.create_owner_payments_router()
        commands = []
        for handler in router.message.handlers:
            commands.append(handler.callback.__name__)
        self.assertEqual(
            commands,
            ["show_pending_payments", "show_catalog", "add_catalog_plan", "enable_catalog_plan", "disable_catalog_plan", "approve_payment", "reject_payment"],
        )


if __name__ == "__main__":
    unittest.main()
