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
        with patch.object(group_activation, "is_owner", return_value=True), patch.object(group_activation, "_verify_service_bot_access", new=AsyncMock()), patch.object(group_activation, "activate_group_services") as activate:
            asyncio.run(group_activation.handle_owner_activation_message(message))
        activate.assert_called_once_with(-100123, ("guard", "player"), 123456, mode="active", test_duration_seconds=None)
        self.assertIn("گارد و پلیر", message.answer.await_args.args[0])


    def test_both_services_deactivation_uses_atomic_operation(self):
        message = self.make_message("جفت خاموش")
        with patch.object(group_activation, "is_owner", return_value=True), patch.object(
            group_activation, "deactivate_group_services"
        ) as deactivate, patch.object(
            group_activation, "deactivate_group_service"
        ) as deactivate_single:
            asyncio.run(group_activation.handle_owner_activation_message(message))
        deactivate.assert_called_once_with(
            -100123, ("guard", "player"), 123456
        )
        deactivate_single.assert_not_called()
        self.assertIn("گارد و پلیر", message.answer.await_args.args[0])

    def test_test_activation_uses_saved_group_duration(self):
        message = self.make_message("تست گارد فعال")
        with patch.object(group_activation, "is_owner", return_value=True), patch.object(group_activation, "get_test_duration", return_value=259200), patch.object(group_activation, "_verify_service_bot_access", new=AsyncMock()), patch.object(group_activation, "activate_group_service") as activate:
            asyncio.run(group_activation.handle_owner_activation_message(message))
        activate.assert_called_once_with(-100123, "guard", 123456, mode="test", test_duration_seconds=259200)
        self.assertIn("3 روز", message.answer.await_args.args[0])

    def test_shared_owner_message_is_executed_only_by_first_bot(self):
        message = self.make_message("جفت فعال")
        message.message_id = 77
        with patch.object(group_activation, "is_owner", return_value=True), patch.object(
            group_activation, "claim_owner_command", side_effect=[True, False]
        ), patch.object(group_activation, "_verify_service_bot_access", new=AsyncMock()), patch.object(
            group_activation, "activate_group_services"
        ) as activate:
            asyncio.run(group_activation.handle_owner_activation_message(message))
            asyncio.run(group_activation.handle_owner_activation_message(message))
        activate.assert_called_once()
        message.answer.assert_awaited_once()

    def test_guard_bot_requires_delete_and_restrict_permissions(self):
        message = self.make_message("گارد فعال")
        message.bot = SimpleNamespace(
            token="guard-token",
            get_me=AsyncMock(return_value=SimpleNamespace(id=1001)),
            get_chat_member=AsyncMock(return_value=SimpleNamespace(
                status="administrator", can_delete_messages=True,
                can_restrict_members=False,
            )),
        )
        with patch.object(group_activation, "GUARD_BOT_TOKEN", "guard-token"):
            with self.assertRaises(group_activation.EntitlementError):
                asyncio.run(group_activation._verify_service_bot_access(message, ("guard",)))

    def test_player_bot_must_be_active_group_member(self):
        message = self.make_message("پلیر فعال")
        message.bot = SimpleNamespace(
            token="player-token",
            get_me=AsyncMock(return_value=SimpleNamespace(id=1002)),
            get_chat_member=AsyncMock(return_value=SimpleNamespace(status="kicked")),
        )
        with patch.object(group_activation, "PLAYER_BOT_TOKEN", "player-token"):
            with self.assertRaises(group_activation.EntitlementError):
                asyncio.run(group_activation._verify_service_bot_access(message, ("player",)))

    def test_failed_service_access_prevents_any_activation(self):
        message = self.make_message("جفت فعال")
        with patch.object(group_activation, "is_owner", return_value=True), patch.object(
            group_activation, "_verify_service_bot_access",
            new=AsyncMock(side_effect=group_activation.EntitlementError("پلیر عضو گروه نیست")),
        ) as verify, patch.object(
            group_activation, "activate_group_services"
        ) as activate_both, patch.object(
            group_activation, "activate_group_service"
        ) as activate_one:
            asyncio.run(group_activation.handle_owner_activation_message(message))
        verify.assert_awaited_once_with(message, ("guard", "player"))
        activate_both.assert_not_called()
        activate_one.assert_not_called()
        self.assertIn("عملیات انجام نشد", message.answer.await_args.args[0])

    def test_non_owner_handler_cannot_change_activation(self):
        message = self.make_message("گارد فعال", user_id=987)
        with patch.object(group_activation, "is_owner", return_value=False), patch.object(
            group_activation, "activate_group_service"
        ) as activate, patch.object(
            group_activation, "_verify_service_bot_access", new=AsyncMock()
        ) as verify:
            asyncio.run(group_activation.handle_owner_activation_message(message))
        verify.assert_not_awaited()
        activate.assert_not_called()
        message.answer.assert_not_awaited()

    def test_invalid_test_duration_is_reported_without_crashing(self):
        message = self.make_message("مدت تست 0 روز")
        with patch.object(group_activation, "OWNER_TELEGRAM_ID", 123456), patch.object(group_activation, "is_owner", return_value=True):
            self.assertTrue(asyncio.run(group_activation.OwnerActivationFilter()(message)))
            asyncio.run(group_activation.handle_owner_activation_message(message))
        self.assertIn("مدت تست معتبر نیست", message.answer.await_args.args[0])

if __name__ == "__main__":
    unittest.main()
