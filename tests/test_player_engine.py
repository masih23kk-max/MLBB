"""Tests for the optional PLAYER streaming adapter."""
import unittest
from unittest.mock import Mock, patch

from app.player_engine import (
    PlayerEngineUnavailable,
    create_engine,
    play_source,
    start_engine,
)


class PlayerEngineTests(unittest.TestCase):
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

    def test_start_engine_delegates_to_library(self):
        engine = Mock()
        start_engine(engine)
        engine.start.assert_called_once_with()

    def test_play_source_delegates_after_validation(self):
        engine = Mock()
        play_source(engine, -100123, "  https://example.test/audio.mp3  ")
        engine.play.assert_called_once_with(-100123, "https://example.test/audio.mp3")

    def test_play_source_rejects_invalid_input(self):
        with self.assertRaises(ValueError):
            play_source(Mock(), "not-an-id", "source")


if __name__ == "__main__":
    unittest.main()
