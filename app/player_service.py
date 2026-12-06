"""Standalone asynchronous MTProto/WebRTC service for MLBB PLAYER.

Run on Python 3.10+ on a supported host. The Telethon SQLite session grants
account access and must remain private and excluded from version control.
"""
import asyncio
import logging
from pathlib import Path

from app.config import (
    ALLOWED_GROUP_ID,
    PLAYER_API_HASH,
    PLAYER_API_ID,
    PLAYER_SESSION_PATH,
)
from app.player_engine import PlayerEngineUnavailable
from app.database import initialize_database
from app.player_controller import PlayerController, register_stream_end_handler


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


async def run_service(client, calls, wait_fn=None, controller=None):
    """Start clients and the queue controller, then cleanly shut them down."""
    client_start_attempted = False
    controller_task = None
    wait_task = None
    try:
        client_start_attempted = True
        await client.start()
        await calls.start()
        logger.info("MLBB PLAYER live-call service started")
        if controller is not None:
            controller_task = asyncio.create_task(controller.run())
        wait_operation = wait_fn() if wait_fn is not None else asyncio.Event().wait()
        wait_task = asyncio.create_task(wait_operation)
        if controller_task is not None:
            done, _ = await asyncio.wait(
                (wait_task, controller_task),
                return_when=asyncio.FIRST_COMPLETED,
            )
            if controller_task in done:
                error = controller_task.exception()
                if error is not None:
                    raise error
                raise RuntimeError("PLAYER controller stopped unexpectedly")
        await wait_task
    finally:
        for task in (controller_task, wait_task):
            if task is not None and not task.done():
                task.cancel()
        for task in (controller_task, wait_task):
            if task is not None:
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                except Exception:
                    # Preserve the primary startup/runtime error while cleaning up.
                    logger.exception("PLAYER background task exited unexpectedly")
        try:
            if controller is not None:
                await controller.shutdown()
        except Exception:
            logger.exception("Could not leave active group calls cleanly")
        finally:
            if client_start_attempted:
                try:
                    await client.disconnect()
                except Exception:
                    logger.exception("Could not disconnect Telethon cleanly")
            logger.info("MLBB PLAYER live-call service stopped")


async def async_main():
    if ALLOWED_GROUP_ID is None:
        raise RuntimeError(
            "ALLOWED_GROUP_ID must be configured before starting MLBB PLAYER service"
        )
    initialize_database()
    client, calls = build_runtime(
        PLAYER_API_ID, PLAYER_API_HASH, PLAYER_SESSION_PATH
    )
    controller = PlayerController(calls)
    register_stream_end_handler(calls, controller)
    await run_service(client, calls, controller=controller)


def main():
    logging.basicConfig(level=logging.INFO)
    asyncio.run(async_main())


if __name__ == "__main__":
    main()
