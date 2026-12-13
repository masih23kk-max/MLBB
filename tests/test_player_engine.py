"""Tests for the optional PLAYER streaming adapter."""
import unittest
from unittest.mock import AsyncMock, Mock, patch

from app import config, group_access_common
from app.player_engine import (
    PlayerEngineUnavailable,
    create_engine,
    play_source,
    start_engine,
)


class PlayerEngineTests(unittest.IsolatedAsyncioTestCase):
    def test_create_engine_reports_missing_optional_dependency(self):
        with patch.dict("sys.modules", {"pytgcalls": None}):
            with self.assertRaises(PlayerEngineUnavailable):
                create_engine(object())

    def test_create_engine_wraps_authenticated_client(self):
        client = object()
        fake_module = Mock()
        fake_module.PyTgCalls.return_value = "engine"
        with patch.dict("sys.modules", {"pytgcalls": fake_module}):
            self.assertEqual(create_engine(client), "engine")
        fake_module.PyTgCalls.assert_called_once_with(client)

    async def test_start_engine_awaits_library(self):
        engine = Mock()
        engine.start = AsyncMock(return_value=True)
        self.assertTrue(await start_engine(engine))
        engine.start.assert_awaited_once_with()

    async def test_play_source_awaits_library_after_validation(self):
        engine = Mock()
        engine.play = AsyncMock(return_value="playing")
        with patch.object(group_access_common, "ALLOWED_GROUP_ID", -100123), patch.object(
            group_access_common, "ALLOWED_GROUP_IDS", frozenset()
        ):
            result = await play_source(
                engine, -100123, "  https://example.test/audio.mp3  "
            )
        self.assertEqual(result, "playing")
        engine.play.assert_awaited_once_with(
            -100123, "https://example.test/audio.mp3"
        )

    async def test_play_source_accepts_every_allowlisted_group(self):
        engine = Mock()
        engine.play = AsyncMock(return_value="playing")
        with patch.object(
            group_access_common, "ALLOWED_GROUP_IDS",
            frozenset({-100123, -100456})
        ):
            first = await play_source(
                engine, -100123, "https://example.test/a.mp3"
            )
            second = await play_source(
                engine, -100456, "https://example.test/b.mp3"
            )
        self.assertEqual((first, second), ("playing", "playing"))
        self.assertEqual(engine.play.await_count, 2)
        engine.play.assert_any_await(-100123, "https://example.test/a.mp3")
        engine.play.assert_any_await(-100456, "https://example.test/b.mp3")

    async def test_play_source_rejects_another_group_before_engine_call(self):
        engine = Mock()
        engine.play = AsyncMock()
        with patch.object(group_access_common, "ALLOWED_GROUP_ID", -100123), patch.object(
            group_access_common, "ALLOWED_GROUP_IDS", frozenset()
        ):
            with self.assertRaisesRegex(ValueError, "configured MLBB group"):
                await play_source(
                    engine, -100999, "https://example.test/audio.mp3"
                )
        engine.play.assert_not_awaited()

    async def test_play_source_rejects_local_network_urls(self):
        with patch.object(group_access_common, "ALLOWED_GROUP_ID", -1001), patch.object(
            group_access_common, "ALLOWED_GROUP_IDS", frozenset()
        ):
            with self.assertRaisesRegex(ValueError, "private or reserved"):
                await play_source(Mock(), -1001, "http://127.0.0.1/private")

    async def test_play_source_rejects_invalid_chat_id(self):
        with patch.object(group_access_common, "ALLOWED_GROUP_ID", -1001), patch.object(
            group_access_common, "ALLOWED_GROUP_IDS", frozenset()
        ):
            with self.assertRaisesRegex(ValueError, "chat_id must be an integer"):
                await play_source(Mock(), "not-an-id", "https://example.test/audio.mp3")


    async def test_proxy_mode_clears_no_proxy_environment_bypass(self):
        import os

        engine = Mock()
        engine.play = AsyncMock(return_value="playing")
        fake_types = Mock()
        fake_types.AudioQuality.HIGH = "audio-high"
        fake_types.MediaStream.return_value = "media-stream"
        with patch.dict(os.environ, {"no_proxy": "example.test", "NO_PROXY": "example.test"}), \
             patch.object(config, "PLAYER_MEDIA_HTTP_PROXY", "http://127.0.0.1:3128"), \
             patch.dict("sys.modules", {"pytgcalls": Mock(), "pytgcalls.types": fake_types}), \
             patch.object(group_access_common, "ALLOWED_GROUP_ID", -100123), \
             patch.object(group_access_common, "ALLOWED_GROUP_IDS", frozenset()):
            await play_source(
                engine, -100123, "https://example.test/audio.mp3", "audio"
            )
            self.assertEqual(os.environ.get("no_proxy"), "")
            self.assertEqual(os.environ.get("NO_PROXY"), "")

    async def test_proxy_mode_builds_audio_media_stream_with_ffmpeg_proxy(self):
        engine = Mock()
        engine.play = AsyncMock(return_value="playing")
        fake_types = Mock()
        fake_types.AudioQuality.HIGH = "audio-high"
        fake_types.MediaStream.return_value = "media-stream"
        with patch.object(config, "PLAYER_MEDIA_HTTP_PROXY", "http://127.0.0.1:3128"), patch.dict(
            "sys.modules", {"pytgcalls": Mock(), "pytgcalls.types": fake_types}
        ), patch.object(group_access_common, "ALLOWED_GROUP_ID", -100123), patch.object(
            group_access_common, "ALLOWED_GROUP_IDS", frozenset()
        ):
            result = await play_source(
                engine, -100123, "https://example.test/audio.mp3", "audio"
            )
        self.assertEqual(result, "playing")
        fake_types.MediaStream.assert_called_once_with(
            "https://example.test/audio.mp3",
            "audio-high",
            ffmpeg_parameters="-http_proxy http://127.0.0.1:3128",
        )
        engine.play.assert_awaited_once_with(-100123, "media-stream")

    async def test_proxy_mode_builds_video_media_stream_with_video_quality(self):
        engine = Mock()
        engine.play = AsyncMock(return_value="playing")
        fake_types = Mock()
        fake_types.AudioQuality.HIGH = "audio-high"
        fake_types.VideoQuality.HD_720p = "video-720p"
        fake_types.MediaStream.return_value = "video-stream"
        with patch.object(config, "PLAYER_MEDIA_HTTP_PROXY", "http://127.0.0.1:3128"), patch.dict(
            "sys.modules", {"pytgcalls": Mock(), "pytgcalls.types": fake_types}
        ), patch.object(group_access_common, "ALLOWED_GROUP_ID", -100123), patch.object(
            group_access_common, "ALLOWED_GROUP_IDS", frozenset()
        ):
            result = await play_source(
                engine, -100123, "https://example.test/video.mp4", "video"
            )
        self.assertEqual(result, "playing")
        fake_types.MediaStream.assert_called_once_with(
            "https://example.test/video.mp4",
            "audio-high",
            "video-720p",
            ffmpeg_parameters="-http_proxy http://127.0.0.1:3128",
        )
        engine.play.assert_awaited_once_with(-100123, "video-stream")

    async def test_proxy_mode_requires_media_type(self):
        engine = Mock()
        engine.play = AsyncMock()
        with patch.object(config, "PLAYER_MEDIA_HTTP_PROXY", "http://127.0.0.1:3128"), patch.object(
            group_access_common, "ALLOWED_GROUP_ID", -100123
        ), patch.object(group_access_common, "ALLOWED_GROUP_IDS", frozenset()):
            with self.assertRaisesRegex(ValueError, "media_type must be audio or video"):
                await play_source(engine, -100123, "https://example.test/audio.mp3")
        engine.play.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
