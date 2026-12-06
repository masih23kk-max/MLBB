"""Optional PyTgCalls adapter for real Telegram group-call streaming.

The caller must supply an already-authenticated Telethon client. Credentials
and session strings must remain local and must never be committed.
"""

from app.media_source import validate_media_source
from app.group_access import is_allowed_group


class PlayerEngineUnavailable(RuntimeError):
    """Raised when the optional streaming runtime is not installed."""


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


async def play_source(engine, chat_id, source):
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
    return await engine.play(chat_id, source)
