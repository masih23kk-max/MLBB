"""Tests for the owner-only Telegram group activation filter and handler."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from app import group_activation

class OwnerActivationFilterTests(unittest.TestCase):
    def make_message(self, text, user_id=123456, sender_chat=None):
        return SimpleNamespace(chat=SimpleNamespace(id=-100123, type="supergroup"),
            from_user=SimpleNamespace(id=user_id) if user_id is not None else None,
            sender_chat=sender_chat, text=text, answer=AsyncMock())

    def test_only_configured_owner_matches_activation_phrase(self):
        message = self.make_message("گارد فعال")
        with patch.object(group_activation, "OWNER_TELEGRAM_ID", 123456), patch.object(group_activation, "is_owner", return_value=True):
            self.assertTrue(asyncio.run(group_activation.OwnerActivationFilter()(message)))

    def test_non_owner_and_add_command_do_not_match(self):
        matcher = group_activation.OwnerActivationFilter()
        message = self.make_message("گارد فعال", user_id=987)
        with patch.object(group_activation, "OWNER_TELEGRAM_ID", 123456), patch.object(group_activation, "is_owner", return_value=False):
            self.assertFalse(asyncio.run(matcher(message)))
        message = self.make_message("/add audio https://example.com/a.mp3 title")
        with patch.object(group_activation, "OWNER_TELEGRAM_ID", 123456), patch.object(group_activation, "is_owner", return_value=True):
            self.assertFalse(asyncio.run(matcher(message)))

    def test_anonymous_sender_cannot_match_owner_filter(self):
        message = self.make_message("گارد فعال", sender_chat=SimpleNamespace(id=-100123))
        with patch.object(group_activation, "OWNER_TELEGRAM_ID", 123456), patch.object(group_activation, "is_owner", return_value=True):
            self.assertFalse(asyncio.run(group_activation.OwnerActivationFilter()(message)))

    def test_both_activation_uses_atomic_entitlement_operation(self):
        message = self.make_message("جفت فعال")
        with patch.object(group_activation, "is_owner", return_value=True), patch.object(group_activation, "activate_group_services") as activate:
            asyncio.run(group_activation.handle_owner_activation_message(message))
        activate.assert_called_once_with(-100123, ("guard", "player"), 123456, mode="active", test_duration_seconds=None)
        self.assertIn("گارد و پلیر", message.answer.await_args.args[0])

    def test_test_activation_uses_saved_group_duration(self):
        message = self.make_message("تست گارد فعال")
        with patch.object(group_activation, "is_owner", return_value=True), patch.object(group_activation, "get_test_duration", return_value=259200), patch.object(group_activation, "activate_group_service") as activate:
            asyncio.run(group_activation.handle_owner_activation_message(message))
        activate.assert_called_once_with(-100123, "guard", 123456, mode="test", test_duration_seconds=259200)
        self.assertIn("3 روز", message.answer.await_args.args[0])

    def test_invalid_test_duration_is_reported_without_crashing(self):
        message = self.make_message("مدت تست 0 روز")
        with patch.object(group_activation, "OWNER_TELEGRAM_ID", 123456), patch.object(group_activation, "is_owner", return_value=True):
            self.assertTrue(asyncio.run(group_activation.OwnerActivationFilter()(message)))
            asyncio.run(group_activation.handle_owner_activation_message(message))
        self.assertIn("مدت تست معتبر نیست", message.answer.await_args.args[0])

if __name__ == "__main__":
    unittest.main()
