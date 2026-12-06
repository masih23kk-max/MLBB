"""Entry point and queue commands for MLBB PLAYER.

This module manages queue metadata only. It does not claim to stream media
into Telegram voice/video chats.
"""
import logging
import sqlite3

from aiogram import Bot, Dispatcher, executor, types
from aiogram.utils.exceptions import TelegramAPIError

from app.config import LOG_LEVEL, PLAYER_BOT_TOKEN
from app.database import initialize_database
from app.guard_storage import ensure_group
from app import player_storage


logging.basicConfig(level=getattr(logging, LOG_LEVEL, logging.INFO))
logger = logging.getLogger(__name__)


async def is_group_admin(message):
    if (not message.chat
            or message.chat.type not in ("group", "supergroup")
            or not message.from_user):
        return False
    try:
        member = await message.bot.get_chat_member(
            message.chat.id, message.from_user.id
        )
        return member.status in ("creator", "administrator")
    except TelegramAPIError:
        return False


async def require_group_admin(message):
    if message.chat.type not in ("group", "supergroup"):
        await message.reply("این دستور فقط داخل گروه قابل استفاده است.")
        return False
    if not await is_group_admin(message):
        await message.reply("این دستور فقط برای مدیران گروه است.")
        return False
    return True


def build_dispatcher(bot):
    dispatcher = Dispatcher(bot)

    @dispatcher.message_handler(commands=["start", "help"])
    async def start_help(message: types.Message):
        await message.answer(
            "سلام! من MLBB PLAYER هستم.\n\n"
            "مدیریت صف در گروه:\n"
            "/add audio SOURCE TITLE - افزودن آهنگ به صف\n"
            "/add video SOURCE TITLE - افزودن ویدئو به صف\n"
            "/queue - نمایش صف همین گروه\n"
            "/skip - حذف مورد اول صف (مدیران)\n"
            "/clearqueue - پاک‌کردن صف همین گروه (مدیران)\n\n"
            "SOURCE فعلاً شناسه فایل یا نشانی منبع است؛ "
            "اتصال به موتور پخش زنده هنوز پیاده‌سازی نشده است."
        )

    @dispatcher.message_handler(commands=["add"])
    async def add_to_queue(message: types.Message):
        if message.chat.type not in ("group", "supergroup"):
            await message.reply("افزودن به صف فقط داخل گروه امکان‌پذیر است.")
            return
        args = (message.get_args() or "").strip().split(maxsplit=2)
        if len(args) != 3:
            await message.reply(
                "قالب دستور:\n/add audio SOURCE TITLE\n"
                "یا\n/add video SOURCE TITLE"
            )
            return
        media_type, source, title = args
        try:
            ensure_group(message.chat.id, message.chat.title)
            item_id = player_storage.enqueue(
                message.chat.id, message.from_user.id,
                media_type.lower(), source, title,
            )
        except ValueError as exc:
            await message.reply("اطلاعات ورودی معتبر نیست: {}".format(exc))
            return
        except sqlite3.Error:
            logger.exception("Could not enqueue media in chat %s", message.chat.id)
            await message.reply("ذخیره مورد در صف ممکن نشد؛ خطای پایگاه‌داده.")
            return
        await message.reply(
            "به صف اضافه شد: {}\nشناسه صف: #{}".format(title.strip(), item_id)
        )

    @dispatcher.message_handler(commands=["queue"])
    async def show_queue(message: types.Message):
        if message.chat.type not in ("group", "supergroup"):
            await message.reply("صف پخش فقط داخل گروه نمایش داده می‌شود.")
            return
        try:
            ensure_group(message.chat.id, message.chat.title)
            items = player_storage.get_queue(message.chat.id, limit=20)
        except sqlite3.Error:
            logger.exception("Could not read queue in chat %s", message.chat.id)
            await message.reply("خواندن صف ممکن نشد؛ دوباره تلاش کن.")
            return
        if not items:
            await message.reply("صف این گروه خالی است.")
            return
        lines = [
            "{}. [{}] {} (درخواست‌دهنده: {})".format(
                index, item["media_type"], item["title"], item["requested_by"]
            )
            for index, item in enumerate(items, 1)
        ]
        await message.reply("صف پخش این گروه:\n" + "\n".join(lines))

    @dispatcher.message_handler(commands=["skip"])
    async def skip_queue_item(message: types.Message):
        if not await require_group_admin(message):
            return
        try:
            ensure_group(message.chat.id, message.chat.title)
            item = player_storage.pop_next(message.chat.id)
        except sqlite3.Error:
            logger.exception("Could not skip queue item in chat %s", message.chat.id)
            await message.reply("ردکردن مورد صف ممکن نشد؛ خطای پایگاه‌داده.")
            return
        if item is None:
            await message.reply("صف این گروه خالی است.")
        else:
            await message.reply(
                "مورد اول از صف حذف شد: {}".format(item["title"])
            )

    @dispatcher.message_handler(commands=["clearqueue"])
    async def clear_group_queue(message: types.Message):
        if not await require_group_admin(message):
            return
        try:
            ensure_group(message.chat.id, message.chat.title)
            removed = player_storage.clear_queue(message.chat.id)
        except sqlite3.Error:
            logger.exception("Could not clear queue in chat %s", message.chat.id)
            await message.reply("پاک‌کردن صف انجام نشد؛ خطای پایگاه‌داده.")
            return
        await message.reply("{} مورد از صف همین گروه پاک شد.".format(removed))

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
