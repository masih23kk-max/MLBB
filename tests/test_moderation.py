"""Tests for MLBB GUARD moderation helpers."""
import unittest

from app.moderation import build_unmute_permissions, parse_duration


class ParseDurationTests(unittest.TestCase):
    def test_accepts_supported_durations(self):
        self.assertEqual(parse_duration("1m"), 60)
        self.assertEqual(parse_duration("10m"), 600)
        self.assertEqual(parse_duration("2h"), 7200)
        self.assertEqual(parse_duration("1d"), 86400)
        self.assertEqual(parse_duration("1h30m"), 5400)
        self.assertEqual(parse_duration("30d"), 30 * 86400)

    def test_rejects_invalid_or_out_of_range_durations(self):
        values = ("", "0m", "30s", "59s", "1", "abc", "1x", "1mxyz",
                  "1h-2m", "31d", "  ")
        for value in values:
            with self.subTest(value=value):
                self.assertIsNone(parse_duration(value))

    def test_accepts_whitespace_and_uppercase(self):
        self.assertEqual(parse_duration(" 2H "), 7200)


class BuildUnmutePermissionsTests(unittest.TestCase):
    class Defaults:
        can_send_messages = True
        can_send_media_messages = False
        can_send_polls = True
        can_send_other_messages = False
        can_add_web_page_previews = True
        can_change_info = True
        can_invite_users = True
        can_pin_messages = True

    def test_copies_only_member_send_permissions(self):
        permissions = build_unmute_permissions(self.Defaults())
        self.assertEqual(permissions, {
            "can_send_messages": True,
            "can_send_media_messages": False,
            "can_send_polls": True,
            "can_send_other_messages": False,
            "can_add_web_page_previews": True,
        })
        self.assertNotIn("can_change_info", permissions)
        self.assertNotIn("can_invite_users", permissions)
        self.assertNotIn("can_pin_messages", permissions)

    def test_missing_group_defaults_fail_closed(self):
        self.assertIsNone(build_unmute_permissions(None))

    def test_missing_permission_fields_default_to_false(self):
        class PartialDefaults:
            can_send_messages = True

        self.assertEqual(build_unmute_permissions(PartialDefaults()), {
            "can_send_messages": True,
            "can_send_media_messages": False,
            "can_send_polls": False,
            "can_send_other_messages": False,
            "can_add_web_page_previews": False,
        })


if __name__ == "__main__":
    unittest.main()
