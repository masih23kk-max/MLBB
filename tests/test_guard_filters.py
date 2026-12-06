"""Tests for MLBB GUARD text filters."""
import unittest

from types import SimpleNamespace

from app.guard_filters import (
    contains_blocked_word, is_advertisement, is_forwarded_message, normalize_text, LINK_RE, contains_link,
)


class GuardFilterTests(unittest.TestCase):
    def test_persian_arabic_variants_and_zero_width_are_normalized(self):
        self.assertEqual(normalize_text("كلمه\u200cي"), "کلمه ی")

    def test_normalization_handles_arabic_diacritics_tatweel_and_letter_variants(self):
        self.assertEqual(normalize_text("أَحْمَد كــتاب ة ۀ ئ"), "احمد کتاب ه ه ی")

    def test_normalization_keeps_words_separated_by_directional_controls(self):
        self.assertEqual(normalize_text("کلمه\u200fممنوع"), "کلمه ممنوع")

    def test_blocked_word_matches_whole_word_or_phrase(self):
        self.assertEqual(contains_blocked_word("این کلمه ممنوع است", ["کلمه ممنوع"]), "کلمه ممنوع")
        self.assertIsNone(contains_blocked_word("کلمات ممنوعه", ["کلمه"]))

    def test_link_detection_catches_bare_domains_without_matching_email_domains(self):
        self.assertIsNotNone(LINK_RE.search("example.com"))
        self.assertIsNotNone(LINK_RE.search("sub.example.ir/path"))
        self.assertIsNone(LINK_RE.search("user@example.com"))
        self.assertIsNone(LINK_RE.search("ordinary conversation"))

    def test_hidden_text_link_is_detected_from_telegram_entity(self):
        hidden = SimpleNamespace(type="text_link", url="https://malicious.example")
        self.assertTrue(contains_link("برای اطلاعات بیشتر اینجا کلیک کن", [hidden]))
        self.assertTrue(is_advertisement(
            "خرید از اینجا", [hidden]
        ))
        self.assertFalse(contains_link(
            "متن عادی", [SimpleNamespace(type="bold", url=None)]
        ))

    def test_forward_detection_handles_forwarded_and_regular_messages(self):
        self.assertTrue(is_forwarded_message(SimpleNamespace(forward_date=123)))
        self.assertTrue(is_forwarded_message(SimpleNamespace(forward_sender_name="Hidden")))
        self.assertFalse(is_forwarded_message(SimpleNamespace(forward_date=None)))

    def test_ad_filter_requires_link_and_promotion_term(self):
        self.assertTrue(is_advertisement("فروش ویژه https://example.com"))
        self.assertTrue(is_advertisement("discount www.example.com"))
        self.assertFalse(is_advertisement("https://example.com"))
        self.assertFalse(is_advertisement("فروش ویژه بدون لینک"))

    def test_ad_filter_requires_a_complete_promotion_phrase(self):
        self.assertFalse(is_advertisement("فروشنده معتبر https://example.com"))
        self.assertFalse(is_advertisement("buy nowhere https://example.com"))
        self.assertTrue(is_advertisement("خرید https://example.com"))


if __name__ == "__main__":
    unittest.main()
