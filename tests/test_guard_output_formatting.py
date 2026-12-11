"""Tests for bounded GUARD moderation output."""
import unittest

from app.guard_bot import format_moderation_log


class GuardOutputFormattingTests(unittest.TestCase):
    def test_moderation_log_stays_below_telegram_message_limit(self):
        entries = [
            {
                "action": "warn",
                "created_at": "2026-12-11 16:30:00",
                "details": ("🎵" * 300) + "\nforged extra line",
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


    def test_blocked_word_list_is_bounded_and_normalized(self):
        from app.guard_bot import format_blocked_words

        words = [("🎵" * 30) + "\nforged line" for _ in range(200)]
        result = format_blocked_words(words)

        self.assertLessEqual(len(result.encode("utf-16-le")) // 2, 3500)
        self.assertIn("… ادامه فهرست", result)
        self.assertNotIn("forged line", result)

    def test_warning_history_is_bounded_and_normalized(self):
        from app.guard_bot import format_warning_history

        history = [
            {"reason": ("🎵" * 300) + "\\nforged line", "created_at": "2026-12-11"}
            for _ in range(5)
        ]
        result = format_warning_history(999, history)

        self.assertLessEqual(len(result.encode("utf-16-le")) // 2, 3500)
        self.assertNotIn("forged line", result)
        self.assertIn("تعداد کل اخطارها: 999", result)

    def test_utf16_truncation_preserves_exact_boundary_without_ellipsis(self):
        from app.guard_bot import _truncate_utf16_text

        exact = _truncate_utf16_text("🎵" * 4, 8)
        shortened = _truncate_utf16_text("🎵" * 5, 8)

        self.assertEqual(exact, "🎵" * 4)
        self.assertEqual(shortened, ("🎵" * 3) + "…")
        self.assertLessEqual(len(shortened.encode("utf-16-le")) // 2, 8)


if __name__ == "__main__":
    unittest.main()
