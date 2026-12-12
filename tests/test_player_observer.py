import unittest
from enum import IntFlag
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from app.player_observer import ObserverFrameMonitor, start_audio_observation


class FakeParticipantAction(IntFlag):
    JOINED = 1
    LEFT = 2
    KICKED = 4
    UPDATED = 8


class FakeGroupCallParticipant:
    Action = FakeParticipantAction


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

    def test_correlates_frames_to_player_audio_ssrc(self):
        monitor = ObserverFrameMonitor(
            -1001, player_user_id=9001, clock=lambda: 20.0
        )
        monitor.set_participants([
            SimpleNamespace(user_id=9001, source=101),
            SimpleNamespace(user_id=9002, source=202),
        ])

        self.assertTrue(monitor.handle_update(None, SimpleNamespace(
            chat_id=-1001,
            frames=[
                SimpleNamespace(ssrc=101, frame=b"player"),
                SimpleNamespace(ssrc=202, frame=b"other"),
                SimpleNamespace(ssrc=303, frame=b"unknown"),
            ],
        )))
        snapshot = monitor.snapshot(now=22.0)

        self.assertEqual(snapshot["frame_count"], 1)
        self.assertEqual(snapshot["player_frame_count"], 1)
        self.assertEqual(snapshot["unmatched_frame_count"], 1)
        self.assertEqual(snapshot["player_ssrc"], 101)
        self.assertEqual(snapshot["last_player_frame_age_seconds"], 2.0)
        self.assertTrue(snapshot["player_receiving"])

    def test_fresh_participant_snapshot_replaces_stale_ssrc_ownership(self):
        monitor = ObserverFrameMonitor(-1001, player_user_id=9001)
        monitor.set_participants([
            SimpleNamespace(user_id=9001, source=101),
            SimpleNamespace(user_id=9002, source=202),
        ])

        monitor.set_participants([
            SimpleNamespace(user_id=9001, source=303),
        ])

        self.assertEqual(monitor.snapshot()["player_ssrc"], 303)
        self.assertFalse(monitor.handle_update(None, SimpleNamespace(
            chat_id=-1001,
            frames=[SimpleNamespace(ssrc=101, frame=b"stale-player")],
        )))
        self.assertFalse(monitor.handle_update(None, SimpleNamespace(
            chat_id=-1001,
            frames=[SimpleNamespace(ssrc=202, frame=b"departed-user")],
        )))
        self.assertTrue(monitor.handle_update(None, SimpleNamespace(
            chat_id=-1001,
            frames=[SimpleNamespace(ssrc=303, frame=b"current-player")],
        )))
        self.assertEqual(monitor.snapshot()["player_frame_count"], 1)

    def test_participant_events_during_initial_snapshot_are_replayed(self):
        monitor = ObserverFrameMonitor(-1001, player_user_id=9001)
        types = SimpleNamespace(GroupCallParticipant=FakeGroupCallParticipant)
        with patch.dict("sys.modules", {"pytgcalls.types": types}):
            monitor.handle_participant_update(None, SimpleNamespace(
                chat_id=-1001,
                action=FakeParticipantAction.JOINED,
                participant=SimpleNamespace(user_id=9001, source=303),
            ))
            monitor.handle_participant_update(None, SimpleNamespace(
                chat_id=-1001,
                action=FakeParticipantAction.LEFT,
                participant=SimpleNamespace(user_id=9002, source=202),
            ))

        # This response was requested before the events above, so it is stale.
        monitor.set_participants([
            SimpleNamespace(user_id=9001, source=101),
            SimpleNamespace(user_id=9002, source=202),
        ])

        self.assertEqual(monitor.snapshot()["player_ssrc"], 303)
        self.assertFalse(monitor.handle_update(None, SimpleNamespace(
            chat_id=-1001, frames=[SimpleNamespace(ssrc=101, frame=b"old")]
        )))
        self.assertTrue(monitor.handle_update(None, SimpleNamespace(
            chat_id=-1001, frames=[SimpleNamespace(ssrc=303, frame=b"new")]
        )))

    def test_rejects_invalid_participant_user_ids(self):
        monitor = ObserverFrameMonitor(-1001, player_user_id=9001)
        for user_id in (0, -1, True, "9001", None):
            self.assertFalse(monitor.update_participant(
                SimpleNamespace(user_id=user_id, source=101)
            ))
        self.assertIsNone(monitor.snapshot()["player_ssrc"])

    def test_duplicate_ssrc_is_owned_only_by_latest_participant(self):
        monitor = ObserverFrameMonitor(-1001, player_user_id=9001)
        monitor.set_participants([
            SimpleNamespace(user_id=9001, source=101),
            SimpleNamespace(user_id=9002, source=101),
        ])

        self.assertIsNone(monitor.snapshot()["player_ssrc"])
        self.assertFalse(monitor.handle_update(None, SimpleNamespace(
            chat_id=-1001,
            frames=[SimpleNamespace(ssrc=101, frame=b"ambiguous")],
        )))
        self.assertEqual(monitor.snapshot()["player_frame_count"], 0)

    def test_participant_source_change_and_departure_update_mapping(self):
        monitor = ObserverFrameMonitor(-1001, player_user_id=9001)
        monitor.set_participants([
            SimpleNamespace(user_id=9001, source=101)
        ])
        monitor.update_participant(
            SimpleNamespace(user_id=9001, source=102), joined=True
        )
        self.assertFalse(monitor.handle_update(None, SimpleNamespace(
            chat_id=-1001, frames=[SimpleNamespace(ssrc=101, frame=b"old")]
        )))
        self.assertTrue(monitor.handle_update(None, SimpleNamespace(
            chat_id=-1001, frames=[SimpleNamespace(ssrc=102, frame=b"new")]
        )))
        monitor.update_participant(
            SimpleNamespace(user_id=9001, source=102), joined=False
        )
        self.assertFalse(monitor.handle_update(None, SimpleNamespace(
            chat_id=-1001, frames=[SimpleNamespace(ssrc=102, frame=b"left")]
        )))
        self.assertIsNone(monitor.snapshot()["player_ssrc"])

    def test_receive_health_expires_after_stale_timeout(self):
        monitor = ObserverFrameMonitor(
            -1001, player_user_id=9001, clock=lambda: 10.0,
            stale_after_seconds=3.0,
        )
        monitor.set_participants([
            SimpleNamespace(user_id=9001, source=101)
        ])
        monitor.handle_update(None, SimpleNamespace(
            chat_id=-1001, frames=[SimpleNamespace(ssrc=101, frame=b"x")]
        ))
        fresh = monitor.snapshot(now=12.0)
        stale = monitor.snapshot(now=14.0)
        self.assertTrue(fresh["player_receiving"])
        self.assertFalse(stale["player_receiving"])
        self.assertFalse(stale["receiving"])

    def test_rejects_non_positive_stale_timeout(self):
        for timeout in (0, -1, True, "5", float("nan"), float("inf")):
            with self.subTest(timeout=timeout):
                with self.assertRaises(ValueError):
                    ObserverFrameMonitor(-1001, stale_after_seconds=timeout)

    def test_ssrc_diagnostics_are_bounded_and_reject_invalid_values(self):
        monitor = ObserverFrameMonitor(-1001)
        frames = [
            SimpleNamespace(ssrc=index, frame=b"metadata-only")
            for index in range(1, 80)
        ]
        frames.extend([
            SimpleNamespace(ssrc=0, frame=b"invalid"),
            SimpleNamespace(ssrc=-1, frame=b"invalid"),
            SimpleNamespace(ssrc=True, frame=b"invalid"),
            SimpleNamespace(ssrc="88", frame=b"invalid"),
        ])
        monitor.handle_update(None, SimpleNamespace(
            chat_id=-1001, frames=frames
        ))
        snapshot = monitor.snapshot()
        self.assertEqual(len(snapshot["ssrcs"]), 64)
        self.assertEqual(snapshot["ssrcs"], list(range(16, 80)))
        self.assertEqual(snapshot["unmatched_frame_count"], 4)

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

    def test_participant_update_handler_tracks_join_and_leave(self):
        monitor = ObserverFrameMonitor(-1001, player_user_id=9001)
        types = SimpleNamespace(GroupCallParticipant=FakeGroupCallParticipant)
        with patch.dict("sys.modules", {"pytgcalls.types": types}):
            joined = monitor.handle_participant_update(None, SimpleNamespace(
                chat_id=-1001,
                action=FakeParticipantAction.JOINED,
                participant=SimpleNamespace(user_id=9001, source=101),
            ))
            left = monitor.handle_participant_update(None, SimpleNamespace(
                chat_id=-1001,
                action=FakeParticipantAction.LEFT,
                participant=SimpleNamespace(user_id=9001, source=101),
            ))
        self.assertTrue(joined)
        self.assertTrue(left)
        self.assertIsNone(monitor.snapshot()["player_ssrc"])

    def test_rejects_invalid_chat_id_and_player_id(self):
        for chat_id in (True, " -1001", None, 1001, 0):
            with self.subTest(chat_id=chat_id):
                with self.assertRaises(ValueError):
                    ObserverFrameMonitor(chat_id)
        for user_id in (True, "9001", None, 0, -1):
            with self.subTest(user_id=user_id):
                if user_id is None:
                    continue
                with self.assertRaises(ValueError):
                    ObserverFrameMonitor(-1001, player_user_id=user_id)

    def test_participant_event_buffer_overflow_invalidates_ssrc_mapping(self):
        monitor = ObserverFrameMonitor(-1001, player_user_id=9001)
        types = SimpleNamespace(GroupCallParticipant=FakeGroupCallParticipant)
        with patch.dict("sys.modules", {"pytgcalls.types": types}):
            for index in range(monitor.max_buffered_participant_events + 1):
                monitor.handle_participant_update(None, SimpleNamespace(
                    chat_id=-1001,
                    action=FakeParticipantAction.JOINED,
                    participant=SimpleNamespace(
                        user_id=9001, source=1000 + index
                    ),
                ))

        # Even a plausible but stale snapshot must not restore trust.
        monitor.set_participants([
            SimpleNamespace(user_id=9001, source=101)
        ])
        snapshot = monitor.snapshot()
        self.assertFalse(snapshot["participant_mapping_valid"])
        self.assertIsNone(snapshot["player_ssrc"])
        self.assertFalse(monitor.handle_update(None, SimpleNamespace(
            chat_id=-1001,
            frames=[SimpleNamespace(ssrc=101, frame=b"untrusted")],
        )))
        self.assertFalse(monitor.snapshot()["player_receiving"])
        self.assertEqual(snapshot["unmatched_frame_count"], 0)
        self.assertEqual(monitor.snapshot()["unmatched_frame_count"], 1)

    def test_fresh_snapshot_can_recover_invalidated_participant_mapping(self):
        monitor = ObserverFrameMonitor(-1001, player_user_id=9001)
        monitor._participant_events_overflowed = True
        monitor.set_participants([
            SimpleNamespace(user_id=9001, source=101)
        ])
        self.assertFalse(monitor.participant_mapping_valid)

        monitor.begin_participant_snapshot()
        monitor.set_participants([
            SimpleNamespace(user_id=9001, source=202)
        ])

        self.assertTrue(monitor.participant_mapping_valid)
        self.assertEqual(monitor.snapshot()["player_ssrc"], 202)
        self.assertTrue(monitor.handle_update(None, SimpleNamespace(
            chat_id=-1001,
            frames=[SimpleNamespace(ssrc=202, frame=b"fresh")],
        )))


    def test_disconnect_invalidates_receive_health_and_participant_mapping(self):
        monitor = ObserverFrameMonitor(-1001, player_user_id=9001, clock=lambda: 10.0)
        monitor.set_participants([SimpleNamespace(user_id=9001, source=101)])
        monitor.handle_update(None, SimpleNamespace(
            chat_id=-1001, frames=[SimpleNamespace(ssrc=101, frame=b"before")]
        ))
        self.assertTrue(monitor.snapshot()["player_receiving"])

        self.assertTrue(monitor.mark_disconnected())
        state = monitor.snapshot(now=10.0)
        self.assertFalse(state["connected"])
        self.assertFalse(state["receiving"])
        self.assertFalse(state["player_receiving"])
        self.assertFalse(state["participant_mapping_valid"])
        self.assertIsNone(state["player_ssrc"])
        self.assertIsNone(state["last_frame_age_seconds"])
        self.assertIsNone(state["last_player_frame_age_seconds"])
        self.assertFalse(monitor.handle_update(None, SimpleNamespace(
            chat_id=-1001, frames=[SimpleNamespace(ssrc=101, frame=b"offline")]
        )))
        self.assertFalse(monitor.mark_disconnected())

    def test_reconnect_requires_fresh_snapshot_and_new_frames(self):
        monitor = ObserverFrameMonitor(-1001, player_user_id=9001, clock=lambda: 20.0)
        monitor.set_participants([SimpleNamespace(user_id=9001, source=101)])
        monitor.handle_update(None, SimpleNamespace(
            chat_id=-1001, frames=[SimpleNamespace(ssrc=101, frame=b"before")]
        ))
        monitor.mark_disconnected()
        self.assertTrue(monitor.mark_connected())
        state = monitor.snapshot(now=20.0)
        self.assertTrue(state["connected"])
        self.assertFalse(state["participant_mapping_valid"])
        self.assertFalse(state["receiving"])
        self.assertFalse(state["player_receiving"])
        self.assertIsNone(state["last_frame_age_seconds"])
        self.assertFalse(monitor.handle_update(None, SimpleNamespace(
            chat_id=-1001, frames=[SimpleNamespace(ssrc=101, frame=b"stale-map")]
        )))

        monitor.begin_participant_snapshot()
        monitor.set_participants([SimpleNamespace(user_id=9001, source=202)])
        self.assertFalse(monitor.snapshot()["player_receiving"])
        self.assertTrue(monitor.handle_update(None, SimpleNamespace(
            chat_id=-1001, frames=[SimpleNamespace(ssrc=202, frame=b"after")]
        )))
        state = monitor.snapshot(now=20.0)
        self.assertTrue(state["player_receiving"])
        self.assertEqual(state["player_ssrc"], 202)
        self.assertEqual(state["connection_generation"], 2)

    def test_connection_generation_changes_only_on_state_transitions(self):
        monitor = ObserverFrameMonitor(-1001)
        self.assertEqual(monitor.snapshot()["connection_generation"], 0)
        self.assertFalse(monitor.mark_connected())
        self.assertTrue(monitor.mark_disconnected())
        self.assertEqual(monitor.snapshot()["connection_generation"], 1)
        self.assertFalse(monitor.mark_disconnected())
        self.assertTrue(monitor.mark_connected())
        self.assertEqual(monitor.snapshot()["connection_generation"], 2)

    def test_snapshot_cannot_restore_mapping_while_disconnected(self):
        monitor = ObserverFrameMonitor(-1001, player_user_id=9001)
        monitor.mark_disconnected()
        monitor.set_participants([SimpleNamespace(user_id=9001, source=101)])
        self.assertFalse(monitor.participant_mapping_valid)
        self.assertIsNone(monitor.snapshot()["player_ssrc"])


class StartAudioObservationTests(unittest.IsolatedAsyncioTestCase):
    async def test_registers_handlers_and_seeds_participant_ssrcs(self):
        calls = Mock()
        calls.record = AsyncMock()
        calls.get_participants = AsyncMock(return_value=[
            SimpleNamespace(user_id=9001, source=101)
        ])
        registered = []

        def on_update(filter_value):
            def decorator(callback):
                registered.append((filter_value, callback))
                return callback
            return decorator

        calls.on_update = on_update
        fake_filters = SimpleNamespace(
            stream_frame=Mock(return_value="incoming-audio-filter"),
            call_participant=Mock(return_value="participant-filter"),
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
            monitor = await start_audio_observation(
                calls, -1001, player_user_id=9001
            )

        self.assertEqual(
            [item[0] for item in registered],
            ["participant-filter", "incoming-audio-filter"],
        )
        calls.record.assert_awaited_once_with(
            -1001, "audio-record-stream"
        )
        calls.get_participants.assert_awaited_once_with(-1001)
        self.assertEqual(monitor.snapshot()["player_ssrc"], 101)

    async def test_events_during_record_setup_override_stale_snapshot(self):
        calls = Mock()
        registered = []

        async def record(chat_id, stream):
            await registered[0](None, SimpleNamespace(
                chat_id=chat_id,
                action=FakeParticipantAction.UPDATED,
                participant=SimpleNamespace(user_id=9001, source=303),
            ))

        calls.record = AsyncMock(side_effect=record)
        calls.get_participants = AsyncMock(return_value=[
            SimpleNamespace(user_id=9001, source=101)
        ])

        def on_update(_filter):
            def decorator(callback):
                registered.append(callback)
                return callback
            return decorator

        calls.on_update = on_update
        fake_filters = SimpleNamespace(
            stream_frame=Mock(return_value="incoming-audio-filter"),
            call_participant=Mock(return_value="participant-filter"),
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
            monitor = await start_audio_observation(
                calls, -1001, player_user_id=9001
            )

        self.assertEqual(monitor.snapshot()["player_ssrc"], 303)

    async def test_rejects_invalid_chat_id_before_optional_import(self):
        calls = Mock()
        calls.record = AsyncMock()
        with self.assertRaises(ValueError):
            await start_audio_observation(calls, "not-an-id")
        calls.record.assert_not_awaited()
