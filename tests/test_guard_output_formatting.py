"""Tests for bounded GUARD moderation output."""
import unittest

from app.guard_bot import format_moderation_log


class GuardOutputFormattingTests(unittest.TestCase):
    def test_moderation_log_stays_below_telegram_message_limit(self):
        entries = [
            {
                "action": "warn",
                "created_at": "2026-12-11 16:30:00",
                "details": ("🎵" * 300) + "\\nforged extra line",
            }
            for _ in range(20)
        ]

        result = format_moderation_log(entries)

        self.assertLessEqual(len(result.encode("utf-16-le")) // 2, 3500)
        self.assertIn("…", result)
        self.assertNotIn("forged extra line", result)

    def test_moderation_log_keeps_short_entries_intact(self):
        entries = [
            {
                "action": "mute",
                "created_at": "2026-12-11 16:30:00",
                "details": "duration_seconds=600",
            }
        ]

        result = format_moderation_log(entries)

        self.assertIn("1. mute | 2026-12-11 16:30:00 | duration_seconds=600", result)
        self.assertNotIn("ادامه گزارش", result)


if __name__ == "__main__":
    unittest.main()
