"""Bridge saved PLAYER commands to the live PyTgCalls engine."""
import asyncio
import logging
import time

from app import player_storage
from app.group_access_common import is_configured_group as _is_configured_group
from app.player_engine import (
    PlayerEngineHealthError,
    get_engine_capture_statuses,
    play_source,
)


logger = logging.getLogger(__name__)


def is_allowed_group(chat_id):
    return _is_configured_group(chat_id, 'player')


class PlayerController:
    """Poll per-group state and apply changes to the call engine."""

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
        self._retry_attempts = {}
        self._retry_after = {}
        self._volume_retry_attempts = {}
        self._volume_retry_after = {}
        self._advance_retry_attempts = {}
        self._advance_retry_after = {}
        self._pending_advances = {}
        self._engine_probe_failures = 0
        self._engine_probe_max_failures = 3
        self._engine_probe_timeout = 2.0
        self._engine_probe_grace_until = {}
        self.retry_base_delay = 1.0
        self.retry_max_delay = 30.0
        self._reconcile_failure_attempts = 0
        self.stream_transition_guard = 1.5
        # Serialize DB transitions and engine commands per controller instance.
        # This prevents concurrent poll/event handlers from applying stale state.
        self._operation_lock = asyncio.Lock()

    def _schedule_retry(self, chat_id):
        attempts = self._retry_attempts.get(chat_id, 0) + 1
        self._retry_attempts[chat_id] = attempts
        delay = min(self.retry_base_delay * (2 ** (attempts - 1)), self.retry_max_delay)
        self._retry_after[chat_id] = time.monotonic() + delay
        logger.warning(
            "PLAYER will retry chat %s in %.1f seconds (attempt %s)",
            chat_id, delay, attempts,
        )

    def _clear_retry(self, chat_id):
        self._retry_attempts.pop(chat_id, None)
        self._retry_after.pop(chat_id, None)

    def _schedule_volume_retry(self, chat_id):
        attempts = self._volume_retry_attempts.get(chat_id, 0) + 1
        self._volume_retry_attempts[chat_id] = attempts
        delay = min(self.retry_base_delay * (2 ** (attempts - 1)), self.retry_max_delay)
        self._volume_retry_after[chat_id] = time.monotonic() + delay
        logger.warning(
            "PLAYER will retry volume for chat %s in %.1f seconds (attempt %s)",
            chat_id, delay, attempts,
        )

    def _clear_volume_retry(self, chat_id):
        self._volume_retry_attempts.pop(chat_id, None)
        self._volume_retry_after.pop(chat_id, None)

    async def handle_chat_update(self, chat_id):
        """Invalidate local call state after being kicked or leaving a call."""
        async with self._operation_lock:
            if not is_allowed_group(chat_id):
                logger.warning("Ignoring call-state update for unauthorized chat %s", chat_id)
                return False
            self._observed.pop(chat_id, None)
            self._started_at.pop(chat_id, None)
            self._observed_volume.pop(chat_id, None)
            self._clear_volume_retry(chat_id)
            self._engine_probe_grace_until.pop(chat_id, None)
            self._schedule_retry(chat_id)
            logger.warning(
                "PLAYER call ended or was removed for chat %s; playback will be reconciled",
                chat_id,
            )
            return True

    def _schedule_advance_retry(self, chat_id, item_id):
        attempts = self._advance_retry_attempts.get(chat_id, 0) + 1
        self._advance_retry_attempts[chat_id] = attempts
        delay = min(self.retry_base_delay * (2 ** (attempts - 1)), self.retry_max_delay)
        self._advance_retry_after[chat_id] = time.monotonic() + delay
        self._pending_advances[chat_id] = item_id
        logger.warning(
            "PLAYER will retry queue advancement for chat %s in %.1f seconds "
            "(attempt %s, item %s)",
            chat_id, delay, attempts, item_id,
        )

    def _clear_advance_retry(self, chat_id):
        self._advance_retry_attempts.pop(chat_id, None)
        self._advance_retry_after.pop(chat_id, None)
        self._pending_advances.pop(chat_id, None)

    async def reconcile_once(self):
        """Apply the latest saved state for every group to the call engine."""
        async with self._operation_lock:
            await self._reconcile_once()

    async def _reconcile_once(self):
        """Run reconciliation while the operation lock is already held."""
        # A stream-end callback may have reached us while SQLite was
        # temporarily unavailable. Retry the compare-and-advance operation
        # independently of engine playback retries.
        for chat_id, item_id in list(self._pending_advances.items()):
            if not is_allowed_group(chat_id):
                self._clear_advance_retry(chat_id)
                continue
            retry_after = self._advance_retry_after.get(chat_id)
            if retry_after is not None and time.monotonic() < retry_after:
                continue
            try:
                capture_statuses = await asyncio.wait_for(
                    get_engine_capture_statuses(self.calls),
                    timeout=self._engine_probe_timeout,
                )
            except Exception:
                logger.exception(
                    "Could not verify outgoing capture before retrying stream-end "
                    "for chat %s",
                    chat_id,
                )
                self._schedule_advance_retry(chat_id, item_id)
                continue
            if (capture_statuses is not None
                    and capture_statuses.get(chat_id) in ("ACTIVE", "PAUSED")):
                logger.info(
                    "Discarding pending stale stream-end for chat %s; "
                    "outgoing capture is %s",
                    chat_id, capture_statuses[chat_id],
                )
                self._clear_advance_retry(chat_id)
                continue
            try:
                result = self.advance_func(chat_id, item_id)
            except Exception:
                logger.exception(
                    "Could not retry ended-item queue advancement for chat %s",
                    chat_id,
                )
                self._schedule_advance_retry(chat_id, item_id)
                continue
            self._clear_advance_retry(chat_id)
            if result is False:
                logger.info(
                    "Discarded stale pending queue advancement for chat %s",
                    chat_id,
                )
        states = self.state_loader()
        engine_capture_statuses = None
        has_active_playback = any(
            is_allowed_group(state["chat_id"])
            and state["status"] in ("playing", "paused")
            for state in states
        )
        if has_active_playback:
            try:
                engine_capture_statuses = await asyncio.wait_for(
                    get_engine_capture_statuses(self.calls),
                    timeout=self._engine_probe_timeout,
                )
                self._engine_probe_failures = 0
            except Exception as exc:
                self._engine_probe_failures += 1
                logger.exception(
                    "PLAYER public engine-status probe failed (%s/%s)",
                    self._engine_probe_failures,
                    self._engine_probe_max_failures,
                )
                if self._engine_probe_failures >= self._engine_probe_max_failures:
                    raise PlayerEngineHealthError(
                        "PLAYER engine status probe repeatedly failed"
                    ) from exc
        else:
            self._engine_probe_failures = 0
        current_chat_ids = set()
        for state in states:
            chat_id = state["chat_id"]
            if not is_allowed_group(chat_id):
                logger.error("Ignoring playback state for non-authorized chat %s", chat_id)
                previous = self._observed.get(chat_id)
                if previous and previous[0] in ("playing", "paused"):
                    retry_after = self._retry_after.get(chat_id)
                    if retry_after is not None and time.monotonic() < retry_after:
                        current_chat_ids.add(chat_id)
                        continue
                    try:
                        await self.calls.leave_call(chat_id)
                    except Exception:
                        logger.exception(
                            "Could not leave newly unauthorized group call %s; will retry",
                            chat_id,
                        )
                        self._schedule_retry(chat_id)
                        current_chat_ids.add(chat_id)
                        continue
                    self._clear_retry(chat_id)
                self._observed.pop(chat_id, None)
                self._started_at.pop(chat_id, None)
                self._observed_volume.pop(chat_id, None)
                self._clear_retry(chat_id)
                self._clear_volume_retry(chat_id)
                self._engine_probe_grace_until.pop(chat_id, None)
                continue
            current_chat_ids.add(chat_id)
            status = state["status"]
            item_id = state["item_id"]
            retry_after = self._retry_after.get(chat_id)
            if retry_after is not None and time.monotonic() < retry_after:
                current_chat_ids.add(chat_id)
                continue
            previous = self._observed.get(chat_id)
            previous_status = previous[0] if previous else None
            previous_item_id = previous[1] if previous else None
            capture_status = (
                engine_capture_statuses.get(chat_id)
                if engine_capture_statuses is not None else None
            )
            if engine_capture_statuses is not None and status in ("playing", "paused"):
                grace_until = self._engine_probe_grace_until.get(chat_id, 0)
                if capture_status not in ("ACTIVE", "PAUSED"):
                    if time.monotonic() >= grace_until:
                        previous = None
                        previous_status = None
                        previous_item_id = None
                elif previous is not None and previous_item_id == item_id:
                    if status == "playing":
                        previous_status = (
                            "paused" if capture_status == "PAUSED" else "playing"
                        )
                    else:
                        previous_status = (
                            "paused" if capture_status == "PAUSED" else "playing"
                        )

            try:
                if status == "playing":
                    if item_id is None or not state["source"]:
                        logger.error("Group %s has incomplete current-item metadata", chat_id)
                        continue
                    if previous is None or previous_status == "idle" or previous_item_id != item_id:
                        # Stream-end events identify the chat, not the queue item.
                        # Suppress an event briefly while a replacement stream starts.
                        self._started_at[chat_id] = time.monotonic()
                        await play_source(self.calls, chat_id, state["source"], state.get("media_type"))
                        self._engine_probe_grace_until[chat_id] = (
                            time.monotonic() + 3.0
                        )
                        self._observed_volume.pop(chat_id, None)
                        self._clear_volume_retry(chat_id)
                    elif previous_status == "paused":
                        await self.calls.resume(chat_id)
                elif status == "paused":
                    if item_id is None or not state["source"]:
                        logger.error("Group %s has incomplete paused-item metadata", chat_id)
                        continue
                    if previous is None or previous_item_id != item_id:
                        await play_source(self.calls, chat_id, state["source"])
                        self._engine_probe_grace_until[chat_id] = (
                            time.monotonic() + 3.0
                        )
                        self._observed_volume.pop(chat_id, None)
                        # Record the successfully started stream before pausing.
                        # If pause fails, the next poll retries pause instead of
                        # issuing play again and restarting the same media.
                        self._observed[chat_id] = ("playing", item_id)
                        self._started_at[chat_id] = time.monotonic()
                        await self.calls.pause(chat_id)
                    elif previous_status == "playing":
                        await self.calls.pause(chat_id)
                elif status == "idle" and (
                    previous_status in ("playing", "paused")
                    or capture_status in ("ACTIVE", "PAUSED")
                ):
                    try:
                        await self.calls.leave_call(chat_id)
                        self._observed_volume.pop(chat_id, None)
                        self._clear_volume_retry(chat_id)
                        self._engine_probe_grace_until.pop(chat_id, None)
                    except Exception:
                        logger.exception("Could not leave group call %s; will retry", chat_id)
                        self._schedule_retry(chat_id)
                        continue
                if status in ("playing", "paused"):
                    volume = state.get("volume", 100)
                    volume_retry_after = self._volume_retry_after.get(chat_id)
                    if (self._observed_volume.get(chat_id) != volume
                            and (volume_retry_after is None
                                 or time.monotonic() >= volume_retry_after)):
                        try:
                            await self.calls.change_volume_call(chat_id, volume)
                            self._observed_volume[chat_id] = volume
                            self._clear_volume_retry(chat_id)
                        except Exception:
                            logger.exception("Could not apply PLAYER volume for chat %s", chat_id)
                            self._schedule_volume_retry(chat_id)
                self._observed[chat_id] = (status, item_id)
                self._clear_retry(chat_id)
            except Exception:
                logger.exception("Could not apply PLAYER state for chat %s", chat_id)
                self._schedule_retry(chat_id)

        for chat_id, previous in list(self._observed.items()):
            if chat_id not in current_chat_ids:
                if previous[0] in ("playing", "paused"):
                    retry_after = self._retry_after.get(chat_id)
                    if retry_after is not None and time.monotonic() < retry_after:
                        continue
                    try:
                        await self.calls.leave_call(chat_id)
                    except Exception:
                        logger.exception("Could not leave removed group call %s; will retry", chat_id)
                        self._schedule_retry(chat_id)
                        continue
                self._observed.pop(chat_id, None)
                self._started_at.pop(chat_id, None)
                self._observed_volume.pop(chat_id, None)
                self._clear_retry(chat_id)
                self._clear_volume_retry(chat_id)
                self._engine_probe_grace_until.pop(chat_id, None)

    async def handle_stream_end(self, chat_id):
        """Advance the queue only if this event belongs to the current item."""
        async with self._operation_lock:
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
                await self._reconcile_once()
                return False

            # PyTgCalls stream-end updates contain only chat_id, not item_id.
            # Before advancing, inspect the public outgoing capture state. If
            # a replacement source is already ACTIVE/PAUSED, this callback is
            # stale and must not consume the new queue item.
            try:
                capture_statuses = await asyncio.wait_for(
                    get_engine_capture_statuses(self.calls),
                    timeout=self._engine_probe_timeout,
                )
            except Exception:
                logger.exception(
                    "Could not verify outgoing capture before stream-end for chat %s; "
                    "deferring the decision to reconciliation",
                    chat_id,
                )
                self._schedule_advance_retry(chat_id, previous[1])
                return False
            if (capture_statuses is not None
                    and capture_statuses.get(chat_id) in ("ACTIVE", "PAUSED")):
                logger.info(
                    "Ignoring stale stream-end event for chat %s; outgoing capture is %s",
                    chat_id, capture_statuses[chat_id],
                )
                return False
            try:
                result = self.advance_func(chat_id, previous[1])
            except Exception:
                logger.exception("Could not advance ended stream for chat %s", chat_id)
                self._schedule_advance_retry(chat_id, previous[1])
                return False
            self._clear_advance_retry(chat_id)
            await self._reconcile_once()
            return result

    async def shutdown(self):
        """Leave every group call owned by this controller before disconnect."""
        async with self._operation_lock:
            for chat_id, previous in list(self._observed.items()):
                if previous[0] in ("playing", "paused"):
                    for attempt in range(3):
                        try:
                            await self.calls.leave_call(chat_id)
                            if attempt:
                                logger.info(
                                    "PLAYER left group call %s after %s shutdown retries",
                                    chat_id, attempt,
                                )
                            break
                        except Exception:
                            if attempt == 2:
                                logger.exception(
                                    "Could not leave group call %s after shutdown retries",
                                    chat_id,
                                )
                            else:
                                delay = 0.25 * (2 ** attempt)
                                logger.warning(
                                    "Shutdown leave failed for chat %s; retrying in %.2fs",
                                    chat_id, delay, exc_info=True,
                                )
                                await asyncio.sleep(delay)
            self._observed.clear()
            self._started_at.clear()
            self._observed_volume.clear()
            self._retry_attempts.clear()
            self._retry_after.clear()
            self._volume_retry_attempts.clear()
            self._volume_retry_after.clear()
            self._advance_retry_attempts.clear()
            self._advance_retry_after.clear()
            self._pending_advances.clear()
            self._engine_probe_grace_until.clear()
            self._engine_probe_failures = 0

    async def run(self):
        """Continuously synchronize saved state, backing off on global failures."""
        while True:
            delay = self.interval
            try:
                await self.reconcile_once()
                self._reconcile_failure_attempts = 0
            except PlayerEngineHealthError:
                logger.exception("PLAYER engine health probe is unavailable; stopping service")
                raise
            except Exception:
                self._reconcile_failure_attempts += 1
                delay = min(
                    self.retry_base_delay
                    * (2 ** (self._reconcile_failure_attempts - 1)),
                    self.retry_max_delay,
                )
                logger.exception(
                    "PLAYER controller reconciliation failed; retrying in %.1f seconds",
                    delay,
                )
            await asyncio.sleep(delay)


def register_stream_end_handler(calls, controller):
    """Register PyTgCalls' stream-ended event to advance that group's queue."""
    try:
        from pytgcalls import filters as call_filters
    except ImportError as exc:
        raise RuntimeError("PyTgCalls event filters are unavailable") from exc

    @calls.on_update(call_filters.stream_end())
    async def on_stream_end(_engine, update):
        await controller.handle_stream_end(update.chat_id)

    try:
        from pytgcalls.types import ChatUpdate, GroupCallParticipant
    except ImportError as exc:
        raise RuntimeError("PyTgCalls chat update types are unavailable") from exc

    @calls.on_update(
        call_filters.chat_update(
            ChatUpdate.Status.KICKED
            | ChatUpdate.Status.LEFT_GROUP
            | ChatUpdate.Status.CLOSED_VOICE_CHAT
        )
    )
    async def on_chat_update(_engine, update):
        await controller.handle_chat_update(update.chat_id)

    # A participant update is scoped to the group call. Only a LEFT/KICKED
    # event for this MTProto account should invalidate our local playback state.
    self_user_id = None

    @calls.on_update(
        call_filters.call_participant(
            GroupCallParticipant.Action.LEFT | GroupCallParticipant.Action.KICKED
        )
    )
    async def on_self_participant_update(_engine, update):
        nonlocal self_user_id
        try:
            if self_user_id is None:
                me = await calls.mtproto_client.get_me()
                self_user_id = getattr(me, "id", None)
            if (self_user_id is not None
                    and update.participant.user_id == self_user_id):
                await controller.handle_chat_update(update.chat_id)
        except Exception:
            logger.exception(
                "Could not identify PLAYER account after participant update"
            )

    return on_stream_end
