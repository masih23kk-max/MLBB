"""Entry point for MLBB PLAYER (playback is not implemented yet)."""
import logging

from aiogram import Bot, Dispatcher, executor, types

from app.config import LOG_LEVEL, PLAYER_BOT_TOKEN
from app.database import initialize_database


logging.basicConfig(level=getattr(logging, LOG_LEVEL, logging.INFO))
logger = logging.getLogger(__name__)


def build_dispatcher(bot):
    dispatcher = Dispatcher(bot)

    @dispatcher.message_handler(commands=["start", "help"])
    async def start_help(message: types.Message):
        await message.answer(
            "سلام! این MLBB PLAYER است.\n"
            "زیرساخت اولیه ربات آماده شده، اما پخش زنده صوتی/تصویری هنوز پیاده‌سازی نشده است.\n"
            "تا زمان تکمیل و آزمایش اتصال به Voice Chat، هیچ ادعایی درباره پخش فعال نداریم."
        )

    return dispatcher


def main():
    if not PLAYER_BOT_TOKEN:
        raise SystemExit("PLAYER_BOT_TOKEN is missing. Configure it in your local .env file.")
    initialize_database()
    bot = Bot(token=PLAYER_BOT_TOKEN)
    dispatcher = build_dispatcher(bot)
    executor.start_polling(dispatcher, skip_updates=True)


if __name__ == "__main__":
    main()
