"""Tests for MLBB GUARD text filters."""
import unittest

from app.guard_filters import contains_blocked_word, is_advertisement, normalize_text


class GuardFilterTests(unittest.TestCase):
    def test_persian_arabic_variants_and_zero_width_are_normalized(self):
        self.assertEqual(normalize_text("كلمه\u200cي"), "کلمه ی")

    def test_blocked_word_matches_whole_word_or_phrase(self):
        self.assertEqual(contains_blocked_word("این کلمه ممنوع است", ["کلمه ممنوع"]), "کلمه ممنوع")
        self.assertIsNone(contains_blocked_word("کلمات ممنوعه", ["کلمه"]))

    def test_ad_filter_requires_link_and_promotion_term(self):
        self.assertTrue(is_advertisement("فروش ویژه https://example.com"))
        self.assertTrue(is_advertisement("discount www.example.com"))
        self.assertFalse(is_advertisement("https://example.com"))
        self.assertFalse(is_advertisement("فروش ویژه بدون لینک"))


if __name__ == "__main__":
    unittest.main()
