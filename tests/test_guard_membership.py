"""Tests for active-member checks used by warning and mute commands."""
import unittest
from types import SimpleNamespace

from app.guard_bot import is_active_group_member


class ActiveGroupMemberTests(unittest.TestCase):
    def test_regular_member_is_active(self):
        self.assertTrue(is_active_group_member(SimpleNamespace(status="member")))

    def test_restricted_member_is_active_only_when_still_in_group(self):
        self.assertTrue(is_active_group_member(
            SimpleNamespace(status="restricted", is_member=True)
        ))
        self.assertFalse(is_active_group_member(
            SimpleNamespace(status="restricted", is_member=False)
        ))

    def test_left_and_kicked_users_are_not_active(self):
        for status in ("left", "kicked", "administrator", "creator"):
            with self.subTest(status=status):
                self.assertFalse(is_active_group_member(
                    SimpleNamespace(status=status, is_member=True)
                ))


if __name__ == "__main__":
    unittest.main()
