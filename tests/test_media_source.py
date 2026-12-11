"""Tests for safe validation of media URLs."""
import unittest

from app.media_source import validate_media_source


class MediaSourceTests(unittest.TestCase):
    def test_accepts_public_http_and_https_urls(self):
        self.assertEqual(
            validate_media_source(" https://cdn.example.test/song.mp3 "),
            "https://cdn.example.test/song.mp3",
        )
        self.assertEqual(
            validate_media_source("http://media.example.test/video.mp4"),
            "http://media.example.test/video.mp4",
        )

    def test_rejects_local_paths_and_unsupported_schemes(self):
        for source in ("file:///etc/passwd", "/tmp/audio.mp3", "ftp://example.test/a"):
            with self.subTest(source=source):
                with self.assertRaises(ValueError):
                    validate_media_source(source)

    def test_rejects_local_or_private_hosts(self):
        for source in (
            "http://localhost/audio",
            "http://service.local/audio",
            "http://127.0.0.1/audio",
            "http://192.168.1.10/audio",
            "http://[::1]/audio",
            # Legacy IPv4 spellings can resolve to loopback/private addresses.
            "http://2130706433/audio",
            "http://0x7f000001/audio",
            "http://0177.0.0.1/audio",
            "http://127.1/audio",
            "http://3232235777/audio",
            # Unicode full-stop variants normalize to ASCII dots under IDNA.
            "http://localhost\u3002/audio",
            "http://localhost\uff0e/audio",
            "http://127.0.0.1\u3002/audio",
            "http://service.localhost\u3002/audio",
        ):
            with self.subTest(source=source):
                with self.assertRaises(ValueError):
                    validate_media_source(source)

    def test_rejects_embedded_credentials_and_malformed_urls(self):
        for source in (
            "https://user:pass@example.test/audio",
            "https://example.test:bad/audio",
            "https:///missing-host",
            "",
        ):
            with self.subTest(source=source):
                with self.assertRaises(ValueError):
                    validate_media_source(source)


if __name__ == "__main__":
    unittest.main()
