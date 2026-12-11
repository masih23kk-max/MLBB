"""Isolated aiogram 3 GUARD runtime.

The legacy production entry point remains unchanged until GUARD and PLAYER
migrations and their lifecycle acceptance gates are complete.
"""
import asyncio
import logging

from aiogram import Bot, Dispatcher

from app.config import ALLOWED_GROUP_IDS, GUARD_BOT_TOKEN, LOG_LEVEL
from app.database import initialize_database
from app.group_access_v3 import AllowedGroupMiddleware
from app.guard_router_v3 import create_guard_router

logging.basicConfig(level=getattr(logging, LOG_LEVEL, logging.INFO))
logger = logging.getLogger(__name__)

GUARD_ALLOWED_UPDATES = ["message", "my_chat_member"]


def build_guard_dispatcher():
    """Build the v3 dispatcher with allowlist middleware before all routers."""
    dispatcher = Dispatcher()
    dispatcher.update.outer_middleware(AllowedGroupMiddleware())
    dispatcher.include_router(create_guard_router())
    return dispatcher


async def run_guard_polling(bot, dispatcher=None):
    """Run polling and always close the supplied bot session exactly once."""
    dispatcher = dispatcher or build_guard_dispatcher()
    try:
        await bot.delete_webhook(drop_pending_updates=True)
        await dispatcher.start_polling(
            bot,
            allowed_updates=GUARD_ALLOWED_UPDATES,
            close_bot_session=False,
        )
    finally:
        await bot.session.close()


async def main():
    if not GUARD_BOT_TOKEN:
        raise SystemExit("GUARD_BOT_TOKEN is missing; configure it in .env.")
    if not ALLOWED_GROUP_IDS:
        raise SystemExit("ALLOWED_GROUP_IDS is missing; configure authorized group IDs in .env.")
    initialize_database()
    bot = Bot(token=GUARD_BOT_TOKEN)
    await run_guard_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
