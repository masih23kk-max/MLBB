"""Tests for bot permission diagnostics."""
import unittest
from types import SimpleNamespace

from app.guard_bot import get_bot_permission_status


class BotPermissionStatusTests(unittest.TestCase):
    def test_reports_admin_and_moderation_permissions(self):
        member = SimpleNamespace(
            status="administrator",
            can_delete_messages=True,
            can_restrict_members=False,
        )
        self.assertEqual(
            get_bot_permission_status(member),
            {
                "is_admin": True,
                "can_delete_messages": True,
                "can_restrict_members": False,
            },
        )

    def test_non_admin_has_no_moderation_permissions(self):
        member = SimpleNamespace(status="member")
        self.assertEqual(
            get_bot_permission_status(member),
            {
                "is_admin": False,
                "can_delete_messages": False,
                "can_restrict_members": False,
            },
        )


if __name__ == "__main__":
    unittest.main()
