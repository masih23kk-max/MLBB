"""Tests for environment-backed multi-group configuration."""
import os
import unittest
from unittest.mock import patch

from app.config import (
    _read_allowed_group_id,
    _read_allowed_group_ids,
    _read_player_media_http_proxy,
)


class AllowedGroupConfigTests(unittest.TestCase):
    def test_missing_or_blank_group_id_disables_group_access(self):
        for value in (None, "", "   "):
            with self.subTest(value=value):
                environment = {} if value is None else {"ALLOWED_GROUP_ID": value}
                with patch.dict(os.environ, environment, clear=True):
                    self.assertIsNone(_read_allowed_group_id())

    def test_negative_numeric_group_id_is_accepted(self):
        with patch.dict(
            os.environ, {"ALLOWED_GROUP_ID": " -1001234567890 "}, clear=True
        ):
            self.assertEqual(_read_allowed_group_id(), -1001234567890)

    def test_non_numeric_group_id_is_rejected(self):
        with patch.dict(
            os.environ, {"ALLOWED_GROUP_ID": "not-a-group"}, clear=True
        ):
            with self.assertRaisesRegex(RuntimeError, "numeric Telegram group ID"):
                _read_allowed_group_id()

    def test_non_negative_group_id_is_rejected(self):
        for value in ("0", "123456789"):
            with self.subTest(value=value):
                with patch.dict(
                    os.environ, {"ALLOWED_GROUP_ID": value}, clear=True
                ):
                    with self.assertRaisesRegex(RuntimeError, "negative Telegram group ID"):
                        _read_allowed_group_id()

    def test_legacy_single_group_setting_is_supported_by_plural_reader(self):
        with patch.dict(
            os.environ, {"ALLOWED_GROUP_ID": "-1001234567890"}, clear=True
        ):
            self.assertEqual(
                _read_allowed_group_ids(), frozenset({-1001234567890})
            )

    def test_multiple_negative_group_ids_are_accepted(self):
        with patch.dict(
            os.environ,
            {"ALLOWED_GROUP_IDS": " -1001234567890, -1009876543210 "},
            clear=True,
        ):
            self.assertEqual(
                _read_allowed_group_ids(),
                frozenset({-1001234567890, -1009876543210}),
            )

    def test_plural_allowlist_takes_precedence_over_legacy_setting(self):
        with patch.dict(
            os.environ,
            {
                "ALLOWED_GROUP_IDS": "-1001234567890,-1009876543210",
                "ALLOWED_GROUP_ID": "-1005555555555",
            },
            clear=True,
        ):
            self.assertEqual(
                _read_allowed_group_ids(),
                frozenset({-1001234567890, -1009876543210}),
            )

    def test_invalid_multi_group_allowlist_is_rejected(self):
        for value in ("-100123,abc", "-100123,", "123,-100456"):
            with self.subTest(value=value):
                with patch.dict(
                    os.environ, {"ALLOWED_GROUP_IDS": value}, clear=True
                ):
                    with self.assertRaises(RuntimeError):
                        _read_allowed_group_ids()


    def test_media_proxy_accepts_ipv4_and_ipv6_loopback(self):
        for value, expected in (
            ("http://127.0.0.1:3128", "http://127.0.0.1:3128"),
            ("http://[::1]:8080", "http://[::1]:8080"),
        ):
            with self.subTest(value=value), patch.dict(
                os.environ, {"PLAYER_MEDIA_HTTP_PROXY": value}, clear=True
            ):
                self.assertEqual(_read_player_media_http_proxy(), expected)

    def test_media_proxy_is_optional(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(_read_player_media_http_proxy())

    def test_media_proxy_rejects_non_loopback_and_unsafe_urls(self):
        for value in (
            "https://127.0.0.1:3128",
            "http://proxy.example.test:3128",
            "http://192.168.1.10:3128",
            "http://user:pass@127.0.0.1:3128",
            "http://127.0.0.1",
            "http://127.0.0.1:3128/path",
            "http://127.0.0.1:3128?bypass=1",
        ):
            with self.subTest(value=value), patch.dict(
                os.environ, {"PLAYER_MEDIA_HTTP_PROXY": value}, clear=True
            ):
                with self.assertRaises(RuntimeError):
                    _read_player_media_http_proxy()


if __name__ == "__main__":
    unittest.main()
