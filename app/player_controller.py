"""Bridge saved PLAYER commands to the live PyTgCalls engine."""
import asyncio
import logging
import time

from app import player_storage
from app.group_access import is_allowed_group
from app.player_engine import play_source


logger = logging.getLogger(__name__)


class PlayerController:
    """Poll per-group state and apply changes to real group-call streams."""

    def __init__(self, calls, state_loader=None, advance_func=None, interval=0.75):
        if calls is None:
            raise ValueError("calls engine is required")
        self.calls = calls
        self.state_loader = state_loader or player_storage.get_all_playback_states
        self.advance_func = advance_func or player_storage.advance_after_end
        self.interval = max(0.25, float(interval))
        self._observed = {}
        self._started_at = {}
        self._observed_volume = {}
        self.stream_transition_guard = 1.5

    async def reconcile_once(self):
        """Apply the latest saved state for every group to the call engine."""
        states = self.state_loader()
        current_chat_ids = set()
        for state in states:
            chat_id = state["chat_id"]
            if not is_allowed_group(chat_id):
                logger.error("Ignoring playback state for non-authorized chat %s", chat_id)
                previous = self._observed.get(chat_id)
                if previous and previous[0] in ("playing", "paused"):
                    try:
                        await self.calls.leave_call(chat_id)
                    except Exception:
                        logger.exception(
                            "Could not leave newly unauthorized group call %s; will retry",
                            chat_id,
                        )
                        current_chat_ids.add(chat_id)
                        continue
                self._observed.pop(chat_id, None)
                self._started_at.pop(chat_id, None)
                self._observed_volume.pop(chat_id, None)
                continue
            current_chat_ids.add(chat_id)
            status = state["status"]
            item_id = state["item_id"]
            previous = self._observed.get(chat_id)
            previous_status = previous[0] if previous else None
            previous_item_id = previous[1] if previous else None

            try:
                if status == "playing":
                    if item_id is None or not state["source"]:
                        logger.error("Group %s has incomplete current-item metadata", chat_id)
                        continue
                    if previous is None or previous_status == "idle" or previous_item_id != item_id:
                        # PyTgCalls stream-end updates contain the chat ID, not
                        # the ended item ID. Briefly suppress transition events
                        # so an old stream cannot skip the newly-started item.
                        self._started_at[chat_id] = time.monotonic()
                        await play_source(self.calls, chat_id, state["source"])
                        self._observed_volume.pop(chat_id, None)
                    elif previous_status == "paused":
                        await self.calls.resume(chat_id)
                elif status == "paused":
                    if item_id is None or not state["source"]:
                        logger.error("Group %s has incomplete paused-item metadata", chat_id)
                        continue
                    if previous is None:
                        await play_source(self.calls, chat_id, state["source"])
                        self._observed_volume.pop(chat_id, None)
                        await self.calls.pause(chat_id)
                    elif previous_status == "playing":
                        await self.calls.pause(chat_id)
                elif status == "idle" and previous_status in ("playing", "paused"):
                    try:
                        await self.calls.leave_call(chat_id)
                        self._observed_volume.pop(chat_id, None)
                    except Exception:
                        # Keep the previous active state so the next poll retries.
                        logger.exception("Could not leave group call %s; will retry", chat_id)
                        continue
                if status in ("playing", "paused"):
                    volume = state.get("volume", 100)
                    if self._observed_volume.get(chat_id) != volume:
                        try:
                            await self.calls.change_volume_call(chat_id, volume)
                            self._observed_volume[chat_id] = volume
                        except Exception:
                            logger.exception("Could not apply PLAYER volume for chat %s", chat_id)
                self._observed[chat_id] = (status, item_id)
            except Exception:
                logger.exception("Could not apply PLAYER state for chat %s", chat_id)

        # If a group row disappeared, release any call still tracked in memory.
        for chat_id, previous in list(self._observed.items()):
            if chat_id not in current_chat_ids:
                if not is_allowed_group(chat_id):
                    self._observed.pop(chat_id, None)
                    self._started_at.pop(chat_id, None)
                    self._observed_volume.pop(chat_id, None)
                    continue
                if previous[0] in ("playing", "paused"):
                    try:
                        await self.calls.leave_call(chat_id)
                    except Exception:
                        logger.exception("Could not leave removed group call %s; will retry", chat_id)
                        continue
                self._observed.pop(chat_id, None)
                self._started_at.pop(chat_id, None)
                self._observed_volume.pop(chat_id, None)

    async def handle_stream_end(self, chat_id):
        """Advance the queue only if this event belongs to the current item."""
        if not is_allowed_group(chat_id):
            logger.warning("Ignoring stream-end event for non-authorized chat %s", chat_id)
            return False
        previous = self._observed.get(chat_id)
        started_at = self._started_at.get(chat_id)
        if (started_at is not None
                and time.monotonic() - started_at < self.stream_transition_guard):
            logger.info("Ignoring possible stale stream-end event for chat %s", chat_id)
            return False
        if previous is None or previous[0] != "playing" or previous[1] is None:
            await self.reconcile_once()
            return False
        try:
            result = self.advance_func(chat_id, previous[1])
        except Exception:
            logger.exception("Could not advance ended stream for chat %s", chat_id)
            return False
        await self.reconcile_once()
        return result

    async def shutdown(self):
        """Leave every group call owned by this controller before disconnect."""
        for chat_id, previous in list(self._observed.items()):
            if previous[0] in ("playing", "paused"):
                try:
                    await self.calls.leave_call(chat_id)
                except Exception:
                    logger.exception("Could not leave group call %s on shutdown", chat_id)
        self._observed.clear()
        self._started_at.clear()
        self._observed_volume.clear()

    async def run(self):
        """Continuously synchronize the database state with Telegram calls."""
        while True:
            try:
                await self.reconcile_once()
            except Exception:
                logger.exception("PLAYER controller reconciliation failed")
            await asyncio.sleep(self.interval)


def register_stream_end_handler(calls, controller):
    """Register PyTgCalls' stream-ended event to advance that group's queue."""
    try:
        from pytgcalls import filters as call_filters
    except ImportError as exc:
        raise RuntimeError("PyTgCalls event filters are unavailable") from exc

    @calls.on_update(call_filters.stream_end())
    async def on_stream_end(_engine, update):
        await controller.handle_stream_end(update.chat_id)

    return on_stream_end
