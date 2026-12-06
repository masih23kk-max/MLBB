"""Safety checks for Telegram moderation targets and membership states."""
import unittest
from types import SimpleNamespace

from app.guard_bot import (
    is_active_group_member,
    is_banned_group_member,
    get_bot_permission_status,
    is_protected_moderation_target,
)


class ProtectedModerationTargetTests(unittest.TestCase):
    def test_rejects_missing_target(self):
        self.assertTrue(is_protected_moderation_target(None, actor_id=10))

    def test_rejects_bot_target(self):
        target = SimpleNamespace(id=20, is_bot=True)
        self.assertTrue(is_protected_moderation_target(target, actor_id=10))

    def test_rejects_acting_moderator(self):
        target = SimpleNamespace(id=10, is_bot=False)
        self.assertTrue(is_protected_moderation_target(target, actor_id=10))

    def test_rejects_group_owner_and_administrator(self):
        target = SimpleNamespace(id=20, is_bot=False)
        for status in ("creator", "administrator"):
            with self.subTest(status=status):
                member = SimpleNamespace(status=status)
                self.assertTrue(
                    is_protected_moderation_target(target, actor_id=10, member=member)
                )

    def test_allows_regular_member(self):
        target = SimpleNamespace(id=20, is_bot=False)
        member = SimpleNamespace(status="member")
        self.assertFalse(
            is_protected_moderation_target(target, actor_id=10, member=member)
        )


class BotPermissionStatusTests(unittest.TestCase):
    def test_reports_required_moderation_permissions(self):
        member = SimpleNamespace(
            status="administrator",
            can_delete_messages=True,
            can_restrict_members=False,
        )
        self.assertEqual(get_bot_permission_status(member), {
            "is_admin": True,
            "can_delete_messages": True,
            "can_restrict_members": False,
        })

    def test_missing_permissions_are_treated_as_not_granted(self):
        member = SimpleNamespace(status="member")
        self.assertEqual(get_bot_permission_status(member), {
            "is_admin": False,
            "can_delete_messages": False,
            "can_restrict_members": False,
        })


class TelegramMembershipStateTests(unittest.TestCase):
    def test_active_member_states(self):
        self.assertTrue(is_active_group_member(SimpleNamespace(status="member")))
        self.assertTrue(is_active_group_member(
            SimpleNamespace(status="restricted", is_member=True)
        ))

    def test_inactive_member_states(self):
        for status in ("left", "kicked", "administrator", "creator"):
            with self.subTest(status=status):
                self.assertFalse(is_active_group_member(
                    SimpleNamespace(status=status, is_member=False)
                ))
        self.assertFalse(is_active_group_member(
            SimpleNamespace(status="restricted", is_member=False)
        ))

    def test_banned_state_is_exactly_kicked(self):
        self.assertTrue(is_banned_group_member(SimpleNamespace(status="kicked")))
        self.assertFalse(is_banned_group_member(SimpleNamespace(status="left")))
        self.assertFalse(is_banned_group_member(SimpleNamespace(status="member")))


if __name__ == "__main__":
    unittest.main()
