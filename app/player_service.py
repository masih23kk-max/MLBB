"""Standalone MTProto/WebRTC service for MLBB PLAYER.

Run this on Python 3.10+ on a supported host. It uses a local Telethon
SQLite session file; that file grants account access and must stay private.
"""
import logging
from pathlib import Path

from app.config import (
    PLAYER_API_HASH,
    PLAYER_API_ID,
    PLAYER_SESSION_PATH,
)
from app.player_engine import PlayerEngineUnavailable


logger = logging.getLogger(__name__)


def build_runtime(api_id, api_hash, session_path, telegram_client_cls=None,
                  calls_cls=None, idle_fn=None):
    """Build the Telethon client and PyTgCalls engine without starting them."""
    if not api_id or not api_hash:
        raise ValueError(
            "PLAYER_API_ID and PLAYER_API_HASH must be configured in local .env"
        )
    try:
        api_id = int(api_id)
    except (TypeError, ValueError):
        raise ValueError("PLAYER_API_ID must be a positive integer")
    if api_id <= 0:
        raise ValueError("PLAYER_API_ID must be a positive integer")
    if (not isinstance(api_hash, str) or len(api_hash) != 32
            or any(char not in "0123456789abcdefABCDEF" for char in api_hash)):
        raise ValueError("PLAYER_API_HASH must be a 32-character hexadecimal value")

    if telegram_client_cls is None or calls_cls is None or idle_fn is None:
        try:
            from telethon.sync import TelegramClient
            from pytgcalls import PyTgCalls, idle
        except ImportError as exc:
            raise PlayerEngineUnavailable(
                "Install the optional runtime with "
                "pip install -r requirements-player.txt on Python 3.10+."
            ) from exc
        telegram_client_cls = telegram_client_cls or TelegramClient
        calls_cls = calls_cls or PyTgCalls
        idle_fn = idle_fn or idle

    session = Path(session_path)
    session.parent.mkdir(parents=True, exist_ok=True)
    client = telegram_client_cls(str(session), api_id, api_hash)
    calls = calls_cls(client)
    return client, calls, idle_fn


def run_service(client, calls, idle_fn):
    """Start the MTProto client and call engine, then cleanly disconnect."""
    client_started = False
    calls_started = False
    try:
        client.start()
        client_started = True
        calls.start()
        calls_started = True
        logger.info("MLBB PLAYER live-call service started")
        idle_fn()
    finally:
        if calls_started:
            try:
                calls.stop()
            except Exception:
                logger.exception("Could not stop PyTgCalls cleanly")
        if client_started:
            try:
                client.disconnect()
            except Exception:
                logger.exception("Could not disconnect Telethon cleanly")
        logger.info("MLBB PLAYER live-call service stopped")


def main():
    client, calls, idle_fn = build_runtime(
        PLAYER_API_ID, PLAYER_API_HASH, PLAYER_SESSION_PATH
    )
    run_service(client, calls, idle_fn)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
