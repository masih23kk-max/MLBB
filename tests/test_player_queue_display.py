"""Tests for privacy-safe public PLAYER queue formatting."""
import unittest

from app.player_bot import format_queue_item


class PlayerQueueDisplayTests(unittest.TestCase):
    def test_queue_line_does_not_expose_requester_id_or_source(self):
        item = {
            "id": 41,
            "media_type": "audio",
            "title": "A song",
            "requested_by": 123456789,
            "source": "https://media.example.test/private-track.mp3",
        }

        line = format_queue_item(1, item)

        self.assertEqual(line, "1. #41 [صوت] A song")
        self.assertNotIn("123456789", line)
        self.assertNotIn("media.example.test", line)

    def test_video_queue_item_is_labeled(self):
        item = {
            "id": 42,
            "media_type": "video",
            "title": "A video",
            "requested_by": 123456789,
            "source": "https://media.example.test/private-video.mp4",
        }

        self.assertEqual(format_queue_item(2, item), "2. #42 [ویدئو] A video")

    def test_long_title_is_truncated_by_utf16_units(self):
        item = {
            "id": 44,
            "media_type": "audio",
            "title": "🎵" * 200,
            "requested_by": 123456789,
            "source": "https://media.example.test/private-track.mp3",
        }

        line = format_queue_item(20, item)
        title = line.split("] ", 1)[1]

        self.assertTrue(title.endswith("…"))
        self.assertLessEqual(
            len(title.encode("utf-16-le")) // 2,
            120,
        )

    def test_twenty_max_length_queue_lines_fit_one_telegram_message(self):
        item = {
            "id": 9223372036854775807,
            "media_type": "video",
            "title": "🎬" * 256,
            "requested_by": 123456789,
            "source": "https://media.example.test/private-video.mp4",
        }
        lines = [format_queue_item(index, item) for index in range(1, 21)]
        message = "صف پخش این گروه:\\n" + "\\n".join(lines)

        self.assertLessEqual(
            len(message.encode("utf-16-le")) // 2,
            4096,
        )

    def test_title_formatter_normalizes_newlines_and_bounds_user_supplied_titles(self):
        from app.player_bot import _truncate_telegram_title

        self.assertEqual(
            _truncate_telegram_title("  Safe title\\nFake command  "),
            "Safe title Fake command",
        )
        long_title = _truncate_telegram_title("🎵" * 3000)
        self.assertTrue(long_title.endswith("…"))
        self.assertLessEqual(
            len(long_title.encode("utf-16-le")) // 2,
            120,
        )

    def test_multiline_title_is_normalized_to_one_queue_line(self):
        item = {
            "id": 43,
            "media_type": "audio",
            "title": "A song\nFake second line",
            "requested_by": 123456789,
            "source": "https://media.example.test/private-track.mp3",
        }

        self.assertEqual(
            format_queue_item(3, item),
            "3. #43 [صوت] A song Fake second line",
        )


if __name__ == "__main__":
    unittest.main()
