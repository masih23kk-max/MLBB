"""Tests for MLBB GUARD moderation helpers."""
import unittest

from app.moderation import parse_duration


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
                  "1h-2m", "31d", "1d1m", "  ")
        for value in values:
            with self.subTest(value=value):
                self.assertIsNone(parse_duration(value))

    def test_accepts_whitespace_and_uppercase(self):
        self.assertEqual(parse_duration(" 2H "), 7200)


if __name__ == "__main__":
    unittest.main()
