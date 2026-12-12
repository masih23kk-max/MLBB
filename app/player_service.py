"""Standalone asynchronous MTProto/WebRTC service for MLBB PLAYER.

Run on Python 3.10+ on a supported host. The Telethon SQLite session grants
account access and must remain private and excluded from version control.
"""
import asyncio
import logging
import os
import inspect
from pathlib import Path

from app.config import (
    ALLOWED_GROUP_IDS,
    OWNER_TELEGRAM_ID,
    PLAYER_API_HASH,
    PLAYER_API_ID,
    PLAYER_SESSION_PATH,
)
from app.player_engine import PlayerEngineUnavailable
from app.database import initialize_database
from app.player_controller import PlayerController, register_stream_end_handler


logger = logging.getLogger(__name__)


def _restrict_session_file_permissions(client):
    """Restrict a file-backed Telethon authorization session on POSIX hosts."""
    if os.name != "posix":
        return
    session = getattr(client, "session", None)
    filename = getattr(session, "filename", None)
    if not isinstance(filename, (str, bytes, os.PathLike)) or not filename:
        return
    session_file = Path(filename)
    if session_file.is_symlink():
        raise RuntimeError("Refusing to change permissions on a symlinked Telegram session")
    if session_file.is_file():
        # The Telethon session contains the authorization key for the account.
        os.chmod(session_file, 0o600)


async def _start_telegram_client_securely(client):
    """Start Telethon with a restrictive POSIX umask for its session database."""
    # Protect an existing session before Telethon opens it, then ensure any new
    # SQLite/session sidecar files are private from their moment of creation.
    _restrict_session_file_permissions(client)
    previous_umask = os.umask(0o077) if os.name == "posix" else None
    try:
        await client.start()
    finally:
        if previous_umask is not None:
            os.umask(previous_umask)
        _restrict_session_file_permissions(client)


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
    client = telegram_client_cls(
        str(session), api_id, api_hash,
        auto_reconnect=True, connection_retries=5, retry_delay=2,
    )
    calls = calls_cls(client)
    return client, calls


async def _watch_telethon_connection(client, controller, interval=0.5):
    """Observe transient Telethon reconnects without treating them as shutdowns.

    Telethon's disconnected future signals terminal disconnection; this poll
    complements it by noticing a connected -> disconnected -> connected cycle
    while auto_reconnect is still running.
    """
    is_connected = getattr(client, "is_connected", None)
    if not callable(is_connected):
        return

    was_connected = bool(is_connected())
    while True:
        await asyncio.sleep(interval)
        connected = bool(is_connected())
        if was_connected and not connected:
            logger.warning("Telegram transport connection lost; waiting for auto-reconnect")
        elif not was_connected and connected:
            logger.info("Telegram transport reconnected; reconciling PLAYER desired state")
            if controller is not None:
                try:
                    await controller.reconcile_once()
                except Exception:
                    # A transient reconciliation error must not disable the
                    # connection monitor; the regular controller loop retries.
                    logger.exception("PLAYER reconciliation after reconnect failed")
        was_connected = connected


async def run_service(client, calls, wait_fn=None, controller=None):
    """Start clients and the queue controller, then cleanly shut them down."""
    client_start_attempted = False
    controller_task = None
    wait_task = None
    disconnect_task = None
    connection_task = None
    try:
        client_start_attempted = True
        await _start_telegram_client_securely(client)
        disconnected = getattr(client, "disconnected", None)
        if inspect.isawaitable(disconnected):
            async def watch_disconnect():
                try:
                    await disconnected
                except Exception as exc:
                    raise RuntimeError(
                        "Telegram client disconnected after reconnect attempts"
                    ) from exc
                raise RuntimeError("Telegram client disconnected unexpectedly")
            disconnect_task = asyncio.create_task(watch_disconnect())
        await calls.start()
        logger.info("MLBB PLAYER live-call service started")
        connection_task = asyncio.create_task(
            _watch_telethon_connection(client, controller)
        )
        if controller is not None:
            controller_task = asyncio.create_task(controller.run())
        wait_operation = wait_fn() if wait_fn is not None else asyncio.Event().wait()
        wait_task = asyncio.create_task(wait_operation)
        watched_tasks = [wait_task]
        if controller_task is not None:
            watched_tasks.append(controller_task)
        if disconnect_task is not None:
            watched_tasks.append(disconnect_task)
        if connection_task is not None:
            watched_tasks.append(connection_task)
        done, _ = await asyncio.wait(
            watched_tasks, return_when=asyncio.FIRST_COMPLETED
        )
        if disconnect_task is not None and disconnect_task in done:
            await disconnect_task
        if controller_task is not None and controller_task in done:
            error = controller_task.exception()
            if error is not None:
                raise error
            raise RuntimeError("PLAYER controller stopped unexpectedly")
        if (connection_task is not None and connection_task in done
                and not wait_task.done()):
            # Do not silently continue after losing the only reconnect monitor.
            # The process supervisor can then restart the complete runtime.
            await connection_task
            raise RuntimeError("PLAYER Telethon connection monitor stopped unexpectedly")
        await wait_task
    finally:
        for task in (controller_task, wait_task, disconnect_task, connection_task):
            if task is not None and not task.done():
                task.cancel()
        for task in (controller_task, wait_task, disconnect_task, connection_task):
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
    if OWNER_TELEGRAM_ID is None and not ALLOWED_GROUP_IDS:
        raise RuntimeError(
            "Set OWNER_TELEGRAM_ID or configure ALLOWED_GROUP_IDS before starting PLAYER"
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
