"""Optional PyTgCalls adapter for real Telegram group-call streaming.

The caller must supply an already-authenticated Telethon client. Credentials
and session strings must remain local and must never be committed.
"""

import inspect
import os

from app import config
from app.media_source import validate_media_source
from app.group_access_common import is_configured_group as is_allowed_group


class PlayerEngineUnavailable(RuntimeError):
    """Raised when the optional streaming runtime is not installed."""


class PlayerEngineHealthError(RuntimeError):
    """Raised when the public engine status probe repeatedly fails."""


async def get_engine_capture_statuses(engine):
    """Return public per-chat outgoing capture states when supported.

    PyTgCalls 3.x exposes an async `calls` property. Its capture status
    describes the local outgoing source state, not proof that remote listeners
    receive audible media. Engines without this public property return None.
    """
    if inspect.getattr_static(type(engine), "calls", None) is None:
        return None
    active_calls = engine.calls
    if inspect.isawaitable(active_calls):
        active_calls = await active_calls
    return {
        chat_id: getattr(getattr(call, "capture", None), "name", None)
        for chat_id, call in active_calls.items()
    }


def create_engine(telethon_client):
    """Create a PyTgCalls engine around an authenticated MTProto client.

    Requires Python 3.10+ and the optional requirements-player.txt package.
    This function does not authenticate a Telegram account or start streaming.
    """
    try:
        from pytgcalls import PyTgCalls
    except ImportError as exc:
        raise PlayerEngineUnavailable(
            "Live streaming needs Python 3.10+ and "
            "pip install -r requirements-player.txt."
        ) from exc
    if telethon_client is None:
        raise ValueError("an authenticated Telethon client is required")
    return PyTgCalls(telethon_client)


async def start_engine(engine):
    """Asynchronously start the underlying group-call engine."""
    if engine is None:
        raise ValueError("engine is required")
    return await engine.start()


async def play_source(engine, chat_id, source, media_type=None):
    """Asynchronously start a source in an existing or auto-started group call.

    The MTProto account must be allowed to join the group call and the source
    must be readable by the media engine.
    """
    if engine is None:
        raise ValueError("engine is required")
    if isinstance(chat_id, bool) or not isinstance(chat_id, int):
        raise ValueError("chat_id must be an integer")
    if not is_allowed_group(chat_id):
        raise ValueError("chat_id is not the configured MLBB group")
    source = validate_media_source(source)
    media_proxy = config.PLAYER_MEDIA_HTTP_PROXY
    if media_proxy:
        # FFmpeg honors the lowercase no_proxy environment variable even when
        # -http_proxy is supplied. Clear both spellings so media requests cannot
        # silently bypass the configured policy proxy for matching hostnames.
        os.environ["no_proxy"] = ""
        os.environ["NO_PROXY"] = ""
        if media_type not in ("audio", "video"):
            raise ValueError("media_type must be audio or video when a media proxy is configured")
        try:
            from pytgcalls.types import AudioQuality, MediaStream, VideoQuality
        except ImportError as exc:
            raise PlayerEngineUnavailable(
                "The configured media proxy requires the PyTgCalls MediaStream runtime."
            ) from exc
        ffmpeg_parameters = "-http_proxy {}".format(media_proxy)
        if media_type == "video":
            media_input = MediaStream(
                source,
                AudioQuality.HIGH,
                VideoQuality.HD_720p,
                ffmpeg_parameters=ffmpeg_parameters,
            )
        else:
            media_input = MediaStream(
                source,
                AudioQuality.HIGH,
                ffmpeg_parameters=ffmpeg_parameters,
            )
    else:
        media_input = source
    return await engine.play(chat_id, media_input)
