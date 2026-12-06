"""Standalone asynchronous MTProto/WebRTC service for MLBB PLAYER.

Run on Python 3.10+ on a supported host. The Telethon SQLite session grants
account access and must remain private and excluded from version control.
"""
import asyncio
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
                  calls_cls=None):
    """Build async Telethon and PyTgCalls clients without starting them."""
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

    if telegram_client_cls is None or calls_cls is None:
        try:
            from telethon import TelegramClient
            from pytgcalls import PyTgCalls
        except ImportError as exc:
            raise PlayerEngineUnavailable(
                "Install the optional runtime with "
                "pip install -r requirements-player.txt on Python 3.10+."
            ) from exc
        telegram_client_cls = telegram_client_cls or TelegramClient
        calls_cls = calls_cls or PyTgCalls

    session = Path(session_path)
    session.parent.mkdir(parents=True, exist_ok=True)
    client = telegram_client_cls(str(session), api_id, api_hash)
    calls = calls_cls(client)
    return client, calls


async def run_service(client, calls, wait_fn=None):
    """Start clients asynchronously and cleanly disconnect on shutdown."""
    client_started = False
    calls_started = False
    try:
        await client.start()
        client_started = True
        await calls.start()
        calls_started = True
        logger.info("MLBB PLAYER live-call service started")
        if wait_fn is None:
            await asyncio.Event().wait()
        else:
            await wait_fn()
    finally:
        try:
            if calls_started:
                await calls.stop()
        except Exception:
            logger.exception("Could not stop PyTgCalls cleanly")
        finally:
            if client_started:
                try:
                    await client.disconnect()
                except Exception:
                    logger.exception("Could not disconnect Telethon cleanly")
            logger.info("MLBB PLAYER live-call service stopped")


async def async_main():
    client, calls = build_runtime(
        PLAYER_API_ID, PLAYER_API_HASH, PLAYER_SESSION_PATH
    )
    await run_service(client, calls)


def main():
    logging.basicConfig(level=logging.INFO)
    asyncio.run(async_main())


if __name__ == "__main__":
    main()
