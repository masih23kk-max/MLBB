"""Tests for media identity used by GUARD anti-spam."""
import unittest
from types import SimpleNamespace

from app.guard_bot import get_media_fingerprint


class MediaFingerprintTests(unittest.TestCase):
    def test_photo_uses_largest_photo_unique_id(self):
        message = SimpleNamespace(
            photo=[
                SimpleNamespace(file_unique_id="small"),
                SimpleNamespace(file_unique_id="large"),
            ],
            content_type="photo",
        )
        self.assertEqual(get_media_fingerprint(message), "[media:large]")

    def test_distinct_media_have_distinct_fingerprints(self):
        first = SimpleNamespace(
            video=SimpleNamespace(file_unique_id="video-a"),
            content_type="video",
        )
        second = SimpleNamespace(
            video=SimpleNamespace(file_unique_id="video-b"),
            content_type="video",
        )
        self.assertNotEqual(
            get_media_fingerprint(first),
            get_media_fingerprint(second),
        )

    def test_falls_back_to_media_type_when_unique_id_is_missing(self):
        message = SimpleNamespace(
            document=SimpleNamespace(file_unique_id=None),
            content_type="document",
        )
        self.assertEqual(get_media_fingerprint(message), "[media:document]")

    def test_falls_back_safely_for_non_media_message(self):
        message = SimpleNamespace(content_type="unknown")
        self.assertEqual(get_media_fingerprint(message), "[media:unknown]")


if __name__ == "__main__":
    unittest.main()
