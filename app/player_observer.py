"""Opt-in end-to-end observer primitives for PLAYER media acceptance tests.

Run this from a separate, authorized Telegram account in a dedicated test group.
The monitor stores only frame counters/timestamps/SSRC identifiers; it never
persists or logs audio payload bytes.
"""
import time


class ObserverFrameMonitor:
    """Count incoming audio frames received by an independent group-call client."""

    def __init__(self, chat_id, clock=None):
        if isinstance(chat_id, bool) or not isinstance(chat_id, int):
            raise ValueError("chat_id must be an integer")
        self.chat_id = chat_id
        self._clock = clock or time.monotonic
        self.frame_count = 0
        self.last_frame_at = None
        self.ssrcs = set()

    def handle_update(self, _engine, update):
        """Consume an incoming audio update without retaining its payload."""
        if getattr(update, "chat_id", None) != self.chat_id:
            return False
        frames = getattr(update, "frames", None)
        if not frames:
            return False
        now = self._clock()
        for frame in frames:
            ssrc = getattr(frame, "ssrc", None)
            if ssrc is not None:
                self.ssrcs.add(ssrc)
        self.frame_count += len(frames)
        self.last_frame_at = now
        return True

    def snapshot(self, now=None):
        """Return metadata-only receive health; no frames is never called healthy."""
        now = self._clock() if now is None else now
        age = None if self.last_frame_at is None else max(
            0.0, now - self.last_frame_at
        )
        return {
            "chat_id": self.chat_id,
            "frame_count": self.frame_count,
            "last_frame_age_seconds": age,
            "ssrcs": sorted(self.ssrcs),
            "receiving": self.frame_count > 0 and age is not None,
        }


def register_observer_frame_handler(calls, monitor):
    """Register an incoming microphone-frame callback on an observer client."""
    try:
        from pytgcalls import filters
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

    return on_incoming_audio


async def start_audio_observation(calls, chat_id):
    """Join/record the test call and return a monitor for incoming audio frames.

    Use a dedicated test group and a separate authorized Telegram account.
    This does not identify the sender by itself: correlate SSRCs against a
    controlled one-participant test call before using the result as acceptance.
    """
    if isinstance(chat_id, bool) or not isinstance(chat_id, int):
        raise ValueError("chat_id must be an integer")
    try:
        from pytgcalls.types import RecordStream
    except ImportError as exc:
        raise RuntimeError(
            "Observer mode requires the optional PyTgCalls runtime"
        ) from exc
    monitor = ObserverFrameMonitor(chat_id)
    register_observer_frame_handler(calls, monitor)
    await calls.record(chat_id, RecordStream(audio=True))
    return monitor
