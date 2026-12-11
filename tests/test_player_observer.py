import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from app.player_observer import ObserverFrameMonitor, start_audio_observation


class ObserverFrameMonitorTests(unittest.TestCase):
    def test_counts_incoming_frames_without_retaining_payloads(self):
        clock = Mock(side_effect=[10.0, 14.0])
        monitor = ObserverFrameMonitor(-1001, clock=clock)
        payload = b"private audio bytes"
        update = SimpleNamespace(
            chat_id=-1001,
            frames=[
                SimpleNamespace(ssrc=101, frame=payload),
                SimpleNamespace(ssrc=102, frame=payload),
            ],
        )

        self.assertTrue(monitor.handle_update(None, update))
        snapshot = monitor.snapshot()

        self.assertEqual(snapshot["frame_count"], 2)
        self.assertEqual(snapshot["ssrcs"], [101, 102])
        self.assertEqual(snapshot["last_frame_age_seconds"], 4.0)
        self.assertTrue(snapshot["receiving"])
        self.assertFalse(hasattr(monitor, "frames"))
        self.assertFalse(hasattr(monitor, "audio_data"))

    def test_ignores_other_chats_and_empty_frame_updates(self):
        monitor = ObserverFrameMonitor(-1001, clock=lambda: 1.0)
        self.assertFalse(monitor.handle_update(
            None, SimpleNamespace(chat_id=-2002, frames=[object()])
        ))
        self.assertFalse(monitor.handle_update(
            None, SimpleNamespace(chat_id=-1001, frames=[])
        ))
        snapshot = monitor.snapshot(now=2.0)
        self.assertEqual(snapshot["frame_count"], 0)
        self.assertIsNone(snapshot["last_frame_age_seconds"])
        self.assertFalse(snapshot["receiving"])

    def test_rejects_invalid_chat_id(self):
        for chat_id in (True, " -1001", None):
            with self.subTest(chat_id=chat_id):
                with self.assertRaises(ValueError):
                    ObserverFrameMonitor(chat_id)


class StartAudioObservationTests(unittest.IsolatedAsyncioTestCase):
    async def test_registers_handler_before_starting_recording(self):
        calls = Mock()
        calls.record = AsyncMock()
        registered = {}

        def on_update(filter_value):
            def decorator(callback):
                registered["filter"] = filter_value
                registered["callback"] = callback
                return callback
            return decorator

        calls.on_update = on_update
        fake_filters = SimpleNamespace(
            stream_frame=Mock(return_value="incoming-audio-filter")
        )
        fake_types = SimpleNamespace(
            Device=SimpleNamespace(MICROPHONE="microphone"),
            Direction=SimpleNamespace(INCOMING="incoming"),
            RecordStream=Mock(return_value="audio-record-stream"),
        )
        with patch.dict("sys.modules", {
            "pytgcalls": SimpleNamespace(filters=fake_filters),
            "pytgcalls.filters": fake_filters,
            "pytgcalls.types": fake_types,
        }):
            monitor = await start_audio_observation(calls, -1001)

        self.assertEqual(registered["filter"], "incoming-audio-filter")
        calls.record.assert_awaited_once_with(
            -1001, "audio-record-stream"
        )
        self.assertEqual(monitor.chat_id, -1001)

    async def test_rejects_invalid_chat_id_before_recording(self):
        calls = Mock()
        calls.record = AsyncMock()
        with self.assertRaises(ValueError):
            await start_audio_observation(calls, "not-an-id")
        calls.record.assert_not_awaited()
