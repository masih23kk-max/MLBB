"""Unit tests for the non-destructive Telegram VPS permission preflight."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from scripts import telegram_preflight


class TelegramPreflightTests(unittest.TestCase):
    def setUp(self):
        self.guard_token = "guard-secret-token"
        self.player_token = "player-secret-token"
        self.config = (
            patch.object(telegram_preflight, "GUARD_BOT_TOKEN", self.guard_token),
            patch.object(telegram_preflight, "PLAYER_BOT_TOKEN", self.player_token),
            patch.object(
                telegram_preflight, "ALLOWED_GROUP_IDS",
                frozenset({-100123, -100456}),
            ),
        )
        for item in self.config:
            item.start()
            self.addCleanup(item.stop)

    def make_bot(self, bot_id, status="member", permissions=None, chat_type="supergroup"):
        if permissions is None:
            permissions = {
                "can_delete_messages": True,
                "can_restrict_members": True,
            }
        member = SimpleNamespace(status=status, **permissions)
        bot = SimpleNamespace(
            get_me=AsyncMock(return_value=SimpleNamespace(id=bot_id)),
            get_chat=AsyncMock(return_value=SimpleNamespace(type=chat_type)),
            get_chat_member=AsyncMock(return_value=member),
            session=SimpleNamespace(close=AsyncMock()),
        )
        return bot

    def test_successful_preflight_checks_both_bots_and_closes_sessions(self):
        guard = self.make_bot(1001, status="administrator")
        player = self.make_bot(1002, status="member")
        bots = {self.guard_token: guard, self.player_token: player}
        factory = Mock(side_effect=lambda token: bots[token])
        output = []

        result = asyncio.run(
            telegram_preflight.run_preflight(bot_factory=factory, emit=output.append)
        )

        self.assertTrue(result)
        self.assertEqual(factory.call_count, 2)
        self.assertEqual(guard.get_chat.call_count, 2)
        self.assertEqual(player.get_chat.call_count, 2)
        self.assertEqual(guard.get_chat_member.call_count, 2)
        self.assertEqual(player.get_chat_member.call_count, 2)
        guard.session.close.assert_awaited_once_with()
        player.session.close.assert_awaited_once_with()
        self.assertIn("no messages or group settings were changed", output[-1])

    def test_group_creator_is_accepted_without_explicit_permission_fields(self):
        guard = self.make_bot(1001, status="creator", permissions={})
        player = self.make_bot(1002, status="member")
        bots = {self.guard_token: guard, self.player_token: player}
        output = []
        result = asyncio.run(
            telegram_preflight.run_preflight(
                bot_factory=lambda token: bots[token], emit=output.append
            )
        )
        self.assertTrue(result)
        self.assertTrue(any("GUARD membership/permissions verified" in line for line in output))

    def test_guard_missing_restrict_permission_fails_preflight(self):
        guard = self.make_bot(
            1001,
            status="administrator",
            permissions={
                "can_delete_messages": True,
                "can_restrict_members": False,
            },
        )
        player = self.make_bot(1002)
        bots = {self.guard_token: guard, self.player_token: player}
        output = []
        result = asyncio.run(
            telegram_preflight.run_preflight(
                bot_factory=lambda token: bots[token], emit=output.append
            )
        )
        self.assertFalse(result)
        self.assertTrue(any("can_restrict_members" in line for line in output))

    def test_guard_must_be_admin(self):
        guard = self.make_bot(1001, status="member")
        player = self.make_bot(1002)
        bots = {self.guard_token: guard, self.player_token: player}
        output = []
        result = asyncio.run(
            telegram_preflight.run_preflight(
                bot_factory=lambda token: bots[token], emit=output.append
            )
        )
        self.assertFalse(result)
        self.assertTrue(any("GUARD bot must be a group administrator" in line for line in output))

    def test_player_must_be_active_member(self):
        guard = self.make_bot(1001, status="administrator")
        player = self.make_bot(1002, status="kicked")
        bots = {self.guard_token: guard, self.player_token: player}
        output = []
        result = asyncio.run(
            telegram_preflight.run_preflight(
                bot_factory=lambda token: bots[token], emit=output.append
            )
        )
        self.assertFalse(result)
        self.assertTrue(any("PLAYER bot must be an active group member" in line for line in output))

    def test_non_group_chat_fails_without_membership_lookup(self):
        guard = self.make_bot(1001, status="administrator", chat_type="private")
        player = self.make_bot(1002)
        bots = {self.guard_token: guard, self.player_token: player}
        output = []
        result = asyncio.run(
            telegram_preflight.run_preflight(
                bot_factory=lambda token: bots[token], emit=output.append
            )
        )
        self.assertFalse(result)
        guard.get_chat_member.assert_not_awaited()
        self.assertTrue(any("it is not a group" in line for line in output))

    def test_missing_credentials_fails_before_creating_bots(self):
        factory = Mock()
        output = []
        with patch.object(telegram_preflight, "PLAYER_BOT_TOKEN", ""):
            result = asyncio.run(
                telegram_preflight.run_preflight(
                    bot_factory=factory, emit=output.append
                )
            )
        self.assertFalse(result)
        factory.assert_not_called()
        self.assertIn("GUARD_BOT_TOKEN and PLAYER_BOT_TOKEN", output[0])

    def test_same_token_or_same_bot_identity_is_rejected(self):
        output = []
        with patch.object(
            telegram_preflight, "PLAYER_BOT_TOKEN", self.guard_token
        ):
            result = asyncio.run(
                telegram_preflight.run_preflight(
                    bot_factory=Mock(), emit=output.append
                )
            )
        self.assertFalse(result)
        self.assertIn("separate bot tokens", output[0])

        same_bot = self.make_bot(1001, status="administrator")
        bots = {self.guard_token: same_bot, self.player_token: same_bot}
        output = []
        result = asyncio.run(
            telegram_preflight.run_preflight(
                bot_factory=lambda token: bots[token], emit=output.append
            )
        )
        self.assertFalse(result)
        self.assertTrue(any("same Telegram bot identity" in line for line in output))

    def test_authentication_failure_never_echoes_token(self):
        good = self.make_bot(1001, status="administrator")
        bad = self.make_bot(1002)
        bad.get_me.side_effect = RuntimeError("invalid token")
        bots = {self.guard_token: good, self.player_token: bad}
        output = []
        result = asyncio.run(
            telegram_preflight.run_preflight(
                bot_factory=lambda token: bots[token], emit=output.append
            )
        )
        self.assertFalse(result)
        joined = "\n".join(output)
        self.assertNotIn(self.guard_token, joined)
        self.assertNotIn(self.player_token, joined)
        good.session.close.assert_awaited_once_with()
        bad.session.close.assert_awaited_once_with()

    def test_owner_mode_allows_identity_preflight_before_any_group_is_onboarded(self):
        guard = self.make_bot(1001, status="administrator")
        player = self.make_bot(1002, status="member")
        bots = {self.guard_token: guard, self.player_token: player}
        output = []
        with patch.object(telegram_preflight, "ALLOWED_GROUP_IDS", frozenset()), patch.object(
            telegram_preflight, "OWNER_TELEGRAM_ID", 123456
        ):
            result = asyncio.run(
                telegram_preflight.run_preflight(
                    bot_factory=lambda token: bots[token], emit=output.append
                )
            )
        self.assertTrue(result)
        self.assertTrue(any("owner-controlled mode" in line for line in output))
        guard.get_chat.assert_not_awaited()
        player.get_chat.assert_not_awaited()
        guard.session.close.assert_awaited_once_with()
        player.session.close.assert_awaited_once_with()

    def test_empty_allowlist_fails_before_creating_bots(self):
        factory = Mock()
        output = []
        with patch.object(telegram_preflight, "ALLOWED_GROUP_IDS", frozenset()):
            result = asyncio.run(
                telegram_preflight.run_preflight(
                    bot_factory=factory, emit=output.append
                )
            )
        self.assertFalse(result)
        factory.assert_not_called()
        self.assertIn("OWNER_TELEGRAM_ID or ALLOWED_GROUP_IDS", output[0])

    def test_session_close_failure_marks_preflight_failed(self):
        guard = self.make_bot(1001, status="administrator")
        player = self.make_bot(1002)
        player.session.close.side_effect = RuntimeError("close failed")
        bots = {self.guard_token: guard, self.player_token: player}
        output = []
        result = asyncio.run(
            telegram_preflight.run_preflight(
                bot_factory=lambda token: bots[token], emit=output.append
            )
        )
        self.assertFalse(result)
        self.assertTrue(any("session did not close cleanly" in line for line in output))


if __name__ == "__main__":
    unittest.main()
