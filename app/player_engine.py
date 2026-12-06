"""Optional PyTgCalls adapter for real Telegram group-call streaming.

The caller must supply an already-authenticated Telethon client. Credentials
and session strings must remain local and must never be committed.
"""
import logging


logger = logging.getLogger(__name__)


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


def start_engine(engine):
    """Start the underlying group-call engine."""
    if engine is None:
        raise ValueError("engine is required")
    return engine.start()


def play_source(engine, chat_id, source):
    """Start a source in a group call through PyTgCalls.

    The Telegram group call must already exist and the MTProto account must
    have permission to join it. The source must be readable by the engine.
    """
    if engine is None:
        raise ValueError("engine is required")
    if isinstance(chat_id, bool) or not isinstance(chat_id, int):
        raise ValueError("chat_id must be an integer")
    if not isinstance(source, str) or not source.strip() or len(source) > 2048:
        raise ValueError("source must contain 1 to 2048 characters")
    return engine.play(chat_id, source.strip())
