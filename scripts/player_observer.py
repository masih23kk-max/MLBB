"""Run a separate Telegram account as a PLAYER audio acceptance observer.

Credentials are read only from OBSERVER_API_ID / OBSERVER_API_HASH environment
variables (or the local .env file). This process never writes received audio.
"""
import argparse
import asyncio
import json
import logging
import math
import os
from pathlib import Path

from app.player_observer import start_audio_observation


logger = logging.getLogger("mlbb.player_observer")
PROJECT_ROOT = Path(__file__).resolve().parents[1]


def ensure_observer_connected(client, monitor=None):
    """Fail closed and invalidate monitor state after transport loss."""
    if not client.is_connected():
        if monitor is not None:
            monitor.mark_disconnected()
        raise RuntimeError(
            "Observer Telegram connection was lost; receive health is unknown"
        )


async def cleanup_observer(calls, client, chat_id, call_may_be_active):
    """Attempt call cleanup but always disconnect the observer MTProto client."""
    if call_may_be_active:
        try:
            await calls.leave_call(chat_id)
        except Exception:
            logger.exception("Observer could not leave the test voice chat")
    await client.disconnect()


def positive_int(value):
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError("must be an integer")
    if parsed <= 0:
        raise argparse.ArgumentTypeError("must be greater than zero")
    return parsed


def positive_float(value):
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError("must be a number")
    if not math.isfinite(parsed) or parsed <= 0:
        raise argparse.ArgumentTypeError("must be a finite number greater than zero")
    return parsed


def negative_int(value):
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError("must be an integer")
    if parsed >= 0:
        raise argparse.ArgumentTypeError("must be a negative Telegram group ID")
    return parsed


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Observe PLAYER audio frames from a separate Telegram account."
    )
    parser.add_argument("--chat-id", required=True, type=negative_int)
    parser.add_argument("--player-user-id", required=True, type=positive_int)
    parser.add_argument("--interval", type=positive_float, default=2.0)
    parser.add_argument("--stale-after", type=positive_float, default=5.0)
    return parser.parse_args(argv)


async def run_observer(args):
    try:
        from telethon import TelegramClient
        from pytgcalls import PyTgCalls
        from app.player_service import _restrict_session_file_permissions
    except ImportError as exc:
        raise RuntimeError(
            "Install the optional runtime with pip install -r requirements-player.txt"
        ) from exc

    api_id = os.getenv("OBSERVER_API_ID", "").strip()
    api_hash = os.getenv("OBSERVER_API_HASH", "").strip()
    session_path = os.getenv(
        "OBSERVER_SESSION_PATH", "data/mlbb_observer"
    ).strip()
    if not api_id.isdigit() or int(api_id) <= 0:
        raise RuntimeError("OBSERVER_API_ID must be a positive integer")
    if (
        len(api_hash) != 32
        or any(char not in "0123456789abcdefABCDEF" for char in api_hash)
    ):
        raise RuntimeError(
            "OBSERVER_API_HASH must be a 32-character hexadecimal value"
        )
    if args.chat_id >= 0:
        raise RuntimeError("--chat-id must be a negative Telegram group ID")

    session = Path(session_path)
    if not session.is_absolute():
        session = PROJECT_ROOT / session
    session.parent.mkdir(parents=True, exist_ok=True)

    client = TelegramClient(
        str(session), int(api_id), api_hash,
        auto_reconnect=True, connection_retries=5, retry_delay=2,
    )
    calls = PyTgCalls(client)
    observer_call_may_be_active = False
    try:
        await client.start()
        _restrict_session_file_permissions(client)
        await calls.start()
        # record() may join the call before a later setup step raises.
        observer_call_may_be_active = True
        monitor = await start_audio_observation(
            calls,
            args.chat_id,
            player_user_id=args.player_user_id,
            stale_after_seconds=args.stale_after,
        )
        logger.info(
            "Observer joined chat_id=%s for PLAYER user_id=%s",
            args.chat_id, args.player_user_id,
        )
        while True:
            ensure_observer_connected(client, monitor)
            print(
                json.dumps(
                    monitor.snapshot(),
                    sort_keys=True,
                    separators=(",", ":"),
                ),
                flush=True,
            )
            await asyncio.sleep(args.interval)
    finally:
        await cleanup_observer(
            calls, client, args.chat_id, observer_call_may_be_active
        )


def main(argv=None):
    from dotenv import load_dotenv

    logging.basicConfig(level=logging.INFO)
    load_dotenv(PROJECT_ROOT / ".env")
    args = parse_args(argv)
    try:
        asyncio.run(run_observer(args))
    except KeyboardInterrupt:
        logger.info("Observer stopped by user")


if __name__ == "__main__":
    main()
