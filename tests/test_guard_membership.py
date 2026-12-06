"""Tests for active-member checks used by warning and mute commands."""
import unittest
from types import SimpleNamespace

from app.guard_bot import get_moderation_actor_id, is_active_group_member, is_banned_group_member


class ModerationActorIdTests(unittest.TestCase):
    def test_prefers_real_user_id(self):
        message = SimpleNamespace(
            from_user=SimpleNamespace(id=123),
            sender_chat=SimpleNamespace(id=-1001),
        )
        self.assertEqual(get_moderation_actor_id(message), 123)

    def test_uses_sender_chat_id_for_channel_posts(self):
        message = SimpleNamespace(
            from_user=None,
            sender_chat=SimpleNamespace(id=-1001),
        )
        self.assertEqual(get_moderation_actor_id(message), -1001)

    def test_returns_none_without_an_actor(self):
        message = SimpleNamespace(from_user=None, sender_chat=None)
        self.assertIsNone(get_moderation_actor_id(message))


class BannedGroupMemberTests(unittest.TestCase):
    def test_only_kicked_status_is_banned(self):
        self.assertTrue(is_banned_group_member(SimpleNamespace(status="kicked")))
        for status in ("member", "restricted", "left", "administrator", "creator"):
            with self.subTest(status=status):
                self.assertFalse(is_banned_group_member(
                    SimpleNamespace(status=status)
                ))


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
