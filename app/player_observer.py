"""Opt-in end-to-end observer primitives for PLAYER media acceptance tests.

Run this from a separate, authorized Telegram account in a dedicated test group.
The monitor stores only frame counters/timestamps/SSRC identifiers; it never
persists or logs audio payload bytes.
"""
import math
import time
from collections import OrderedDict


class ObserverFrameMonitor:
    """Count incoming audio frames and optionally correlate them to one user."""

    def __init__(
        self, chat_id, player_user_id=None, clock=None,
        stale_after_seconds=5.0,
    ):
        if (
            isinstance(chat_id, bool)
            or not isinstance(chat_id, int)
            or chat_id >= 0
        ):
            raise ValueError("chat_id must be a negative Telegram group ID")
        if player_user_id is not None and (
            isinstance(player_user_id, bool)
            or not isinstance(player_user_id, int)
            or player_user_id <= 0
        ):
            raise ValueError("player_user_id must be a positive Telegram user ID")
        if (
            isinstance(stale_after_seconds, bool)
            or not isinstance(stale_after_seconds, (int, float))
            or not math.isfinite(stale_after_seconds)
            or stale_after_seconds <= 0
        ):
            raise ValueError("stale_after_seconds must be positive")
        self.chat_id = chat_id
        self.player_user_id = player_user_id
        self.stale_after_seconds = float(stale_after_seconds)
        self._clock = clock or time.monotonic
        self.frame_count = 0
        self.player_frame_count = 0
        self.unmatched_frame_count = 0
        self.last_frame_at = None
        self.last_player_frame_at = None
        # Keep only a bounded diagnostic window; never grow with call duration.
        self.ssrcs = OrderedDict()
        self.max_tracked_ssrcs = 64
        self._ssrc_to_user = {}
        self._user_to_ssrc = {}
        self._participant_snapshot_loaded = False
        self._participant_events = []
        self.max_buffered_participant_events = 256
        self._participant_events_overflowed = False
        self._participant_mapping_valid = False
        # Connection health is independent from frame freshness. A reconnect
        # requires a new participant snapshot and newly received frames.
        self.connected = True
        self.connection_generation = 0

    def mark_disconnected(self):
        """Invalidate receive health and SSRC ownership after transport loss."""
        if not self.connected:
            return False
        self.connected = False
        self.connection_generation += 1
        self.last_frame_at = None
        self.last_player_frame_at = None
        self.begin_participant_snapshot()
        return True

    def mark_connected(self):
        """Mark transport restored without trusting pre-disconnect media state."""
        if self.connected:
            return False
        self.connected = True
        self.connection_generation += 1
        self.last_frame_at = None
        self.last_player_frame_at = None
        self.begin_participant_snapshot()
        return True

    @property
    def participant_mapping_valid(self):
        """Whether participant-to-SSRC ownership is safe to use."""
        return self._participant_mapping_valid

    def begin_participant_snapshot(self):
        """Start a fresh authoritative snapshot and buffer concurrent events."""
        self._participant_snapshot_loaded = False
        self._participant_events = []
        self._participant_events_overflowed = False
        self._participant_mapping_valid = False
        self._ssrc_to_user.clear()
        self._user_to_ssrc.clear()

    def set_participants(self, participants):
        """Replace the SSRC ownership map from a fresh participant snapshot.

        This is deliberately a replacement, not a merge: participants absent
        from the authoritative snapshot must not retain stale SSRC ownership.
        The method contains no await, so event-loop callbacks cannot interleave
        with the clear-and-rebuild operation.
        """
        self._ssrc_to_user.clear()
        self._user_to_ssrc.clear()
        if not self.connected:
            self._participant_events.clear()
            self._participant_snapshot_loaded = False
            self._participant_mapping_valid = False
            return
        if self._participant_events_overflowed:
            # We lost event ordering information. An old snapshot plus a
            # truncated event buffer cannot establish authoritative ownership.
            self._participant_events.clear()
            self._participant_snapshot_loaded = True
            self._participant_mapping_valid = False
            return
        for participant in participants or []:
            self.update_participant(participant, joined=True)
        # Participant callbacks may arrive while get_participants() is
        # awaiting its network response. Replay those newer events after the
        # snapshot so the response cannot overwrite a join/leave/source change.
        for user_id, source, joined in self._participant_events:
            self._apply_participant_update(user_id, source, joined)
        self._participant_events.clear()
        self._participant_snapshot_loaded = True
        self._participant_mapping_valid = True

    def update_participant(self, participant, joined=True):
        """Update the public participant.source (audio SSRC) ownership map."""
        user_id = getattr(participant, "user_id", None)
        source = getattr(participant, "source", None)
        if (
            not isinstance(user_id, int)
            or isinstance(user_id, bool)
            or user_id <= 0
        ):
            return False

        self._apply_participant_update(user_id, source, joined)
        return True

    def _apply_participant_update(self, user_id, source, joined):
        old_source = self._user_to_ssrc.pop(user_id, None)
        if old_source is not None:
            self._ssrc_to_user.pop(old_source, None)

        if not joined or not isinstance(source, int) or isinstance(source, bool) or source <= 0:
            return

        previous_user = self._ssrc_to_user.get(source)
        if previous_user is not None:
            self._user_to_ssrc.pop(previous_user, None)
        self._ssrc_to_user[source] = user_id
        self._user_to_ssrc[user_id] = source

    def handle_participant_update(self, _engine, update):
        """Consume JOINED/UPDATED/LEFT/KICKED participant notifications."""
        if not self.connected or getattr(update, "chat_id", None) != self.chat_id:
            return False
        participant = getattr(update, "participant", None)
        action = getattr(update, "action", None)
        if participant is None or action is None:
            return False
        try:
            from pytgcalls.types import GroupCallParticipant
            removed = bool(
                action & (
                    GroupCallParticipant.Action.LEFT
                    | GroupCallParticipant.Action.KICKED
                )
            )
        except (ImportError, AttributeError, TypeError):
            removed = False
        user_id = getattr(participant, "user_id", None)
        source = getattr(participant, "source", None)
        if not self._participant_snapshot_loaded:
            if (
                isinstance(user_id, int)
                and not isinstance(user_id, bool)
                and user_id > 0
            ):
                if not self._participant_events_overflowed:
                    if len(self._participant_events) >= self.max_buffered_participant_events:
                        self._participant_events.clear()
                        self._participant_events_overflowed = True
                    else:
                        self._participant_events.append(
                            (user_id, source, not removed)
                        )
            return True
        return self.update_participant(participant, joined=not removed)

    def handle_update(self, _engine, update):
        """Consume an incoming audio update without retaining its payload."""
        if not self.connected or getattr(update, "chat_id", None) != self.chat_id:
            return False
        frames = getattr(update, "frames", None)
        if not frames:
            return False
        now = self._clock()
        accepted = 0
        if self.player_user_id is not None and not self._participant_mapping_valid:
            self.unmatched_frame_count += len(frames)
            return False
        for frame in frames:
            ssrc = getattr(frame, "ssrc", None)
            if ssrc is None:
                self.unmatched_frame_count += 1
                continue
            if (
                isinstance(ssrc, bool)
                or not isinstance(ssrc, int)
                or ssrc <= 0
            ):
                self.unmatched_frame_count += 1
                continue
            self.ssrcs[ssrc] = None
            self.ssrcs.move_to_end(ssrc)
            if len(self.ssrcs) > self.max_tracked_ssrcs:
                self.ssrcs.popitem(last=False)
            user_id = self._ssrc_to_user.get(ssrc)
            if self.player_user_id is None:
                accepted += 1
            elif user_id == self.player_user_id:
                accepted += 1
                self.player_frame_count += 1
                self.last_player_frame_at = now
            elif user_id is None:
                self.unmatched_frame_count += 1
        self.frame_count += accepted
        if accepted:
            self.last_frame_at = now
        return accepted > 0

    def snapshot(self, now=None):
        """Return metadata-only receive health, including sender correlation."""
        now = self._clock() if now is None else now
        age = None if self.last_frame_at is None else max(
            0.0, now - self.last_frame_at
        )
        player_age = (
            None
            if self.last_player_frame_at is None
            else max(0.0, now - self.last_player_frame_at)
        )
        return {
            "chat_id": self.chat_id,
            "player_user_id": self.player_user_id,
            "participant_mapping_valid": self._participant_mapping_valid,
            "connected": self.connected,
            "connection_generation": self.connection_generation,
            "frame_count": self.frame_count,
            "player_frame_count": self.player_frame_count,
            "unmatched_frame_count": self.unmatched_frame_count,
            "last_frame_age_seconds": age,
            "last_player_frame_age_seconds": player_age,
            "stale_after_seconds": self.stale_after_seconds,
            "ssrcs": sorted(self.ssrcs.keys()),
            "player_ssrc": self._user_to_ssrc.get(self.player_user_id),
            "receiving": (
                self.connected
                and self.frame_count > 0
                and age is not None
                and age <= self.stale_after_seconds
            ),
            "player_receiving": (
                self.connected
                and self.player_user_id is not None
                and self._participant_mapping_valid
                and self.player_frame_count > 0
                and player_age is not None
                and player_age <= self.stale_after_seconds
            ),
        }


def register_observer_frame_handler(calls, monitor):
    """Register incoming audio and participant-source callbacks."""
    try:
        from pytgcalls import filters
    except ImportError as exc:
        raise RuntimeError(
            "Observer mode requires the optional PyTgCalls runtime"
        ) from exc

    @calls.on_update(filters.call_participant())
    async def on_participant_update(_engine, update):
        monitor.handle_participant_update(_engine, update)

    try:
        from pytgcalls.types import Device, Direction
    except ImportError as exc:
        raise RuntimeError(
            "Observer mode requires the optional PyTgCalls runtime"
        ) from exc

    @calls.on_update(
        filters.stream_frame(Direction.INCOMING, Device.MICROPHONE)
    )
    async def on_incoming_audio(_engine, update):
        monitor.handle_update(_engine, update)

    return on_incoming_audio, on_participant_update


async def start_audio_observation(
    calls, chat_id, player_user_id=None, stale_after_seconds=5.0
):
    """Join/record a test call and correlate incoming audio to PLAYER's user ID.

    Use a dedicated test group and a separate authorized Telegram account.
    The public GroupCallParticipant.source field is the participant's audio
    SSRC; incoming Frame.ssrc values are correlated against it. Participant
    events keep this map current after joins, source changes, and departures.
    """
    monitor = ObserverFrameMonitor(
        chat_id,
        player_user_id=player_user_id,
        stale_after_seconds=stale_after_seconds,
    )
    try:
        from pytgcalls.types import RecordStream
    except ImportError as exc:
        raise RuntimeError(
            "Observer mode requires the optional PyTgCalls runtime"
        ) from exc
    register_observer_frame_handler(calls, monitor)
    monitor.begin_participant_snapshot()
    await calls.record(chat_id, RecordStream(audio=True))
    participants = await calls.get_participants(chat_id)
    monitor.set_participants(participants)
    return monitor
