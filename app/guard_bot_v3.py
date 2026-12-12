"""Isolated aiogram 3 GUARD polling launcher.

This is the entry point referenced by the prepared systemd template. It is
not approved for live production use until migration parity and VPS acceptance
have both passed; the legacy aiogram 2 launcher remains for regression and
rollback reference during that gate.
"""
import asyncio
import logging

from app.config import ALLOWED_GROUP_IDS, OWNER_TELEGRAM_ID, GUARD_BOT_TOKEN
from app.database import initialize_database
from app.group_access_v3 import AllowedGroupMiddleware
from app.guard_router_v3 import create_guard_router

logger = logging.getLogger(__name__)

GUARD_ALLOWED_UPDATES = ["message", "my_chat_member"]


def build_guard_v3_dispatcher():
    """Build a fresh aiogram 3 Dispatcher with allowlist middleware and GUARD."""
    from aiogram import Dispatcher

    dispatcher = Dispatcher()
    dispatcher.update.outer_middleware(AllowedGroupMiddleware("guard"))
    dispatcher.include_router(create_guard_router())
    return dispatcher


async def run_guard_v3(bot=None, dispatcher=None, bot_token=None):
    """Run GUARD with explicit webhook cleanup, polling, and session shutdown.

    Optional bot/dispatcher injection exists for deterministic lifecycle tests;
    production callers should invoke this with no arguments.
    """
    token = (bot_token or GUARD_BOT_TOKEN or "").strip()
    if bot is None and not token:
        raise RuntimeError("GUARD_BOT_TOKEN is missing.")
    if OWNER_TELEGRAM_ID is None and not ALLOWED_GROUP_IDS:
        raise RuntimeError("Set OWNER_TELEGRAM_ID or configure ALLOWED_GROUP_IDS.")

    initialize_database()

    if bot is None:
        from aiogram import Bot
        bot = Bot(token=token)

    try:
        polling_dispatcher = dispatcher or build_guard_v3_dispatcher()
        # Preserve the old skip_updates=True behavior from aiogram 2.
        await bot.delete_webhook(drop_pending_updates=True)
        await polling_dispatcher.start_polling(
            bot,
            allowed_updates=GUARD_ALLOWED_UPDATES,
            close_bot_session=False,
        )
    finally:
        try:
            await bot.session.close()
        except Exception:
            logger.exception("Could not close GUARD aiogram 3 bot session")


def main():
    asyncio.run(run_guard_v3())


if __name__ == "__main__":
    main()
