"""Import smoke tests for the aiogram GUARD entry point."""
import unittest

from app.guard_bot import MEDIA_CONTENT_TYPES, LINK_RE


class GuardBotImportTests(unittest.TestCase):
    def test_media_content_types_are_configured(self):
        self.assertTrue(MEDIA_CONTENT_TYPES)
        self.assertIn("photo", MEDIA_CONTENT_TYPES)

    def test_link_pattern_matches_common_telegram_links(self):
        self.assertIsNotNone(LINK_RE.search("https://example.com"))
        self.assertIsNotNone(LINK_RE.search("t.me/example"))
        self.assertIsNotNone(LINK_RE.search("example.com"))
        self.assertIsNone(LINK_RE.search("ordinary conversation"))


if __name__ == "__main__":
    unittest.main()
