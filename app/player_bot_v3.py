"""Isolated aiogram 3 PLAYER polling lifecycle."""
import asyncio
import logging

from app.config import ALLOWED_GROUP_IDS, OWNER_TELEGRAM_ID, PLAYER_BOT_TOKEN
from app.database import initialize_database
from app.group_access_v3 import AllowedGroupMiddleware
from app.player_router_v3 import create_player_router

logger = logging.getLogger(__name__)

PLAYER_ALLOWED_UPDATES = ["message"]


def build_player_v3_dispatcher():
    from aiogram import Dispatcher

    dispatcher = Dispatcher()
    dispatcher.update.outer_middleware(AllowedGroupMiddleware("player"))
    dispatcher.include_router(create_player_router())
    return dispatcher


async def run_player_v3(bot=None, dispatcher=None, bot_token=None):
    token = (bot_token or PLAYER_BOT_TOKEN or "").strip()
    if bot is None and not token:
        raise RuntimeError("PLAYER_BOT_TOKEN is missing.")
    if OWNER_TELEGRAM_ID is None and not ALLOWED_GROUP_IDS:
        raise RuntimeError("Set OWNER_TELEGRAM_ID or configure ALLOWED_GROUP_IDS.")

    initialize_database()
    if bot is None:
        from aiogram import Bot
        bot = Bot(token=token)

    try:
        polling_dispatcher = dispatcher or build_player_v3_dispatcher()
        await bot.delete_webhook(drop_pending_updates=True)
        await polling_dispatcher.start_polling(
            bot,
            allowed_updates=PLAYER_ALLOWED_UPDATES,
            close_bot_session=False,
        )
    finally:
        try:
            await bot.session.close()
        except Exception:
            logger.exception("Could not close PLAYER aiogram 3 bot session")


def main():
    asyncio.run(run_player_v3())


if __name__ == "__main__":
    main()
