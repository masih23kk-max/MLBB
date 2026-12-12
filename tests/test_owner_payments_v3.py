"""Tests for the private owner payment inbox."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app import owner_payments_v3


class OwnerPaymentsRouterTests(unittest.TestCase):
    def make_message(self, chat_type="private", user_id=12345):
        return SimpleNamespace(
            chat=SimpleNamespace(type=chat_type),
            from_user=SimpleNamespace(id=user_id) if user_id is not None else None,
        )

    def test_only_configured_owner_in_private_chat_is_authorized(self):
        with patch.object(owner_payments_v3, "OWNER_TELEGRAM_ID", 12345):
            self.assertTrue(owner_payments_v3._is_owner_private(self.make_message()))
            self.assertFalse(
                owner_payments_v3._is_owner_private(
                    self.make_message(user_id=12346)
                )
            )
            self.assertFalse(
                owner_payments_v3._is_owner_private(
                    self.make_message(chat_type="supergroup")
                )
            )
            self.assertFalse(
                owner_payments_v3._is_owner_private(
                    self.make_message(user_id=None)
                )
            )

    def test_missing_owner_configuration_denies_all_commands(self):
        with patch.object(owner_payments_v3, "OWNER_TELEGRAM_ID", None):
            self.assertFalse(
                owner_payments_v3._is_owner_private(self.make_message())
            )

    def test_router_registers_only_three_owner_commands(self):
        router = owner_payments_v3.create_owner_payments_router()
        commands = []
        for handler in router.message.handlers:
            commands.append(handler.callback.__name__)
        self.assertEqual(
            commands,
            ["show_pending_payments", "approve_payment", "reject_payment"],
        )


if __name__ == "__main__":
    unittest.main()
