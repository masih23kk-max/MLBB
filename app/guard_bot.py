"""Entry point for MLBB GUARD (initial scaffold)."""
import logging

from aiogram import Bot, Dispatcher, executor, types

from app.config import GUARD_BOT_TOKEN, LOG_LEVEL
from app.database import initialize_database


logging.basicConfig(level=getattr(logging, LOG_LEVEL, logging.INFO))
logger = logging.getLogger(__name__)


def build_dispatcher(bot):
    dispatcher = Dispatcher(bot)

    @dispatcher.message_handler(commands=["start", "help"])
    async def start_help(message: types.Message):
        await message.answer(
            "سلام! این MLBB GUARD است.\n"
            "نسخه فعلی فقط اسکلت اولیه ربات است؛ ابزارهای مدیریت و ضداسپم هنوز فعال نشده‌اند.\n"
            "برای استفاده از امکانات مدیریتی، منتظر تکمیل و آزمایش نسخه‌های بعدی باشید."
        )

    @dispatcher.my_chat_member_handler()
    async def bot_added(update: types.ChatMemberUpdated):
        chat = update.chat
        if chat.type in ("group", "supergroup"):
            from app.database import get_connection
            with get_connection() as connection:
                connection.execute(
                    "INSERT INTO groups (chat_id, title) VALUES (?, ?) "
                    "ON CONFLICT(chat_id) DO UPDATE SET title = excluded.title",
                    (chat.id, chat.title or ""),
                )

    return dispatcher


def main():
    if not GUARD_BOT_TOKEN:
        raise SystemExit("GUARD_BOT_TOKEN is missing. Configure it in your local .env file.")
    initialize_database()
    bot = Bot(token=GUARD_BOT_TOKEN)
    dispatcher = build_dispatcher(bot)
    executor.start_polling(dispatcher, skip_updates=True)


if __name__ == "__main__":
    main()
