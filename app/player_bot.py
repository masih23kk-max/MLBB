"""Entry point and queue commands for MLBB PLAYER.

Commands persist queue and playback state. The separate player_service process
applies those changes to real Telegram group-call streams when it is running.
"""
import logging
import sqlite3

from aiogram import Bot, Dispatcher, executor, types
from aiogram.utils.exceptions import TelegramAPIError

from app.config import ALLOWED_GROUP_IDS, LOG_LEVEL, PLAYER_BOT_TOKEN
from app.group_access import AllowedGroupMiddleware, is_allowed_group
from app.database import initialize_database
from app.guard_storage import ensure_group
from app import player_storage


logging.basicConfig(level=getattr(logging, LOG_LEVEL, logging.INFO))
logger = logging.getLogger(__name__)


async def is_group_admin(message):
    if (not message.chat
            or not is_allowed_group(message.chat.id)
            or message.chat.type not in ("group", "supergroup")):
        return False

    # Match GUARD's Telegram identity handling: an anonymous group admin
    # speaks as the group itself; a channel posting into the group is not an
    # administrator and must not inherit privileges from a compatibility user.
    sender_chat = getattr(message, "sender_chat", None)
    if sender_chat:
        return sender_chat.id == message.chat.id
    if not getattr(message, "from_user", None):
        return False
    try:
        member = await message.bot.get_chat_member(
            message.chat.id, message.from_user.id
        )
        return member.status in ("creator", "administrator")
    except TelegramAPIError:
        return False


def _truncate_telegram_title(value, max_utf16_units=120):
    """Normalize and bound an untrusted title by Telegram's UTF-16 text units."""
    title = " ".join(str(value).split())
    total_units = sum(2 if ord(character) > 0xFFFF else 1 for character in title)
    if total_units <= max_utf16_units:
        return title

    # Reserve one UTF-16 unit for the ellipsis when truncation is required.
    units = 0
    kept = []
    for character in title:
        character_units = 2 if ord(character) > 0xFFFF else 1
        if units + character_units > max_utf16_units - 1:
            break
        kept.append(character)
        units += character_units
    return "".join(kept) + "…"


def format_queue_item(index, item):
    """Format a bounded public queue line without IDs or source URLs."""
    media_label = "صوت" if item["media_type"] == "audio" else "ویدئو"
    title = _truncate_telegram_title(item["title"])
    return "{}. #{} [{}] {}".format(index, item["id"], media_label, title)


async def require_group_admin(message):
    if not message.chat or not is_allowed_group(message.chat.id):
        return False
    if message.chat.type not in ("group", "supergroup"):
        await message.reply("این دستور فقط داخل گروه قابل استفاده است.")
        return False
    if not await is_group_admin(message):
        await message.reply("این دستور فقط برای مدیران گروه است.")
        return False
    return True


def build_dispatcher(bot):
    dispatcher = Dispatcher(bot)
    dispatcher.middleware.setup(AllowedGroupMiddleware())

    @dispatcher.message_handler(commands=["start", "help"])
    async def start_help(message: types.Message):
        await message.answer(
            "سلام! من MLBB PLAYER هستم.\n\n"
            "مدیریت صف در گروه:\n"
            "/add audio SOURCE TITLE - افزودن آهنگ به صف\n"
            "/add video SOURCE TITLE - افزودن ویدئو به صف\n"
            "/queue - نمایش صف همین گروه\n"
            "/remove ID - حذف درخواست خودت از صف (مدیران: هر مورد)\n"
            "/skip - ردکردن مورد جاری و رفتن به بعدی (مدیران)\n"
            "/clearqueue - پاک‌کردن صف همین گروه (مدیران)\n"
            "/playnext - ثبت مورد بعدی به‌عنوان مورد جاری (مدیران)\n"
            "/now - نمایش مورد جاری\n"
            "/volume 0-200 - تنظیم صدای پخش (مدیران)\n"
            "/pause و /resume و /stop - کنترل مورد جاری (مدیران)\n\n"
            "برای پخش واقعی، سرویس player_service باید روی سرور فعال باشد. "
            "هر دو برنامه باید از یک DATABASE_PATH استفاده کنند."
        )

    @dispatcher.message_handler(commands=["add"])
    async def add_to_queue(message: types.Message):
        if not is_allowed_group(message.chat.id):
            return
        if message.chat.type not in ("group", "supergroup"):
            await message.reply("افزودن به صف فقط داخل گروه امکان‌پذیر است.")
            return
        if not getattr(message, "from_user", None) or getattr(message, "sender_chat", None):
            await message.reply(
                "برای ثبت درخواست در صف، از حساب شخصی تلگرام پیام بفرست؛ "
                "درخواست‌های ناشناس یا ارسالی از طرف کانال قابل انتساب نیستند."
            )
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
            "به صف اضافه شد: {}\nشناسه صف: #{}".format(_truncate_telegram_title(title), item_id)
        )

    @dispatcher.message_handler(commands=["queue"])
    async def show_queue(message: types.Message):
        if not is_allowed_group(message.chat.id):
            return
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
            format_queue_item(index, item)
            for index, item in enumerate(items, 1)
        ]
        await message.reply("صف پخش این گروه:\n" + "\n".join(lines))

    @dispatcher.message_handler(commands=["remove"])
    async def remove_from_queue(message: types.Message):
        if not message.chat or not is_allowed_group(message.chat.id):
            return
        if (message.chat.type not in ("group", "supergroup")
                or not getattr(message, "from_user", None)
                or getattr(message, "sender_chat", None)):
            await message.reply(
                "برای حذف درخواست از صف، از حساب شخصی تلگرام استفاده کن؛ "
                "هویت فرستنده ناشناس یا کانالی قابل تأیید نیست."
            )
            return
        raw_id = (message.get_args() or "").strip()
        try:
            item_id = int(raw_id)
        except (TypeError, ValueError):
            await message.reply("قالب دستور: /remove شناسه\nشناسه هر مورد را از /queue ببین.")
            return
        try:
            ensure_group(message.chat.id, message.chat.title)
            removed = player_storage.remove_queue_item(
                message.chat.id, item_id, message.from_user.id,
                allow_any=await is_group_admin(message),
            )
        except (ValueError, sqlite3.Error):
            logger.exception("Could not remove queue item %s in chat %s", item_id, message.chat.id)
            await message.reply("حذف درخواست انجام نشد؛ دوباره تلاش کن.")
            return
        if removed is None:
            await message.reply(
                "این مورد پیدا نشد یا درخواست متعلق به تو نیست. "
                "فقط مدیران می‌توانند درخواست دیگران را حذف کنند."
            )
            return
        await message.reply("درخواست «{}» از صف حذف شد.".format(_truncate_telegram_title(removed["title"])))

    @dispatcher.message_handler(commands=["skip"])
    async def skip_queue_item(message: types.Message):
        if not await require_group_admin(message):
            return
        try:
            ensure_group(message.chat.id, message.chat.title)
            item = player_storage.skip_current(message.chat.id)
        except sqlite3.Error:
            logger.exception("Could not skip queue item in chat %s", message.chat.id)
            await message.reply("ردکردن مورد صف ممکن نشد؛ خطای پایگاه‌داده.")
            return
        if item is None:
            await message.reply("صف انتظار خالی است؛ وضعیت مورد جاری پاک شد.")
        else:
            await message.reply(
                "مورد جاری به این مورد بعدی تغییر کرد: {}\n"
                "سرویس پخش زنده در نوبت بعدی همگام‌سازی این تغییر را اعمال می‌کند.".format(_truncate_telegram_title(item["title"]))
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

    @dispatcher.message_handler(commands=["playnext"])
    async def play_next_metadata(message: types.Message):
        if not await require_group_admin(message):
            return
        try:
            ensure_group(message.chat.id, message.chat.title)
            item = player_storage.start_next(message.chat.id)
        except sqlite3.Error:
            logger.exception("Could not set current item in chat %s", message.chat.id)
            await message.reply("ثبت مورد جاری ممکن نشد؛ خطای پایگاه‌داده.")
            return
        if item is None:
            try:
                state = player_storage.get_playback_state(message.chat.id)
            except sqlite3.Error:
                logger.exception("Could not read playback state in chat %s", message.chat.id)
                await message.reply("خواندن وضعیت پخش ممکن نشد؛ دوباره تلاش کن.")
                return
            if state["status"] in ("playing", "paused"):
                await message.reply("برای این گروه از قبل یک مورد جاری ثبت شده است.")
            else:
                await message.reply("صف این گروه خالی است.")
            return
        await message.reply(
            "این مورد به‌عنوان مورد جاری ثبت شد: {}\n"
            "سرویس پخش زنده در صورت فعال بودن، این مورد را اجرا می‌کند.".format(_truncate_telegram_title(item["title"]))
        )

    @dispatcher.message_handler(commands=["now"])
    async def show_current_item(message: types.Message):
        if not is_allowed_group(message.chat.id):
            return
        if message.chat.type not in ("group", "supergroup"):
            await message.reply("وضعیت پخش فقط داخل گروه نمایش داده می‌شود.")
            return
        try:
            state = player_storage.get_playback_state(message.chat.id)
        except sqlite3.Error:
            logger.exception("Could not read playback state in chat %s", message.chat.id)
            await message.reply("خواندن وضعیت پخش ممکن نشد.")
            return
        if state["status"] == "idle":
            await message.reply("در حال حاضر موردی به‌عنوان جاری ثبت نشده است.")
        else:
            await message.reply(
                "مورد جاری: {}\nنوع: {}\nوضعیت: {}".format(
                    _truncate_telegram_title(state["title"]), state["media_type"],
                    "در حال پخش" if state["status"] == "playing" else "متوقف موقت",
                )
            )


    @dispatcher.message_handler(commands=["volume"])
    async def set_group_volume(message: types.Message):
        if not await require_group_admin(message):
            return
        raw_volume = (message.get_args() or "").strip()
        try:
            volume = int(raw_volume)
        except (TypeError, ValueError):
            await message.reply("قالب دستور: /volume 0 تا 200")
            return
        if not 0 <= volume <= 200:
            await message.reply("میزان صدا باید بین 0 تا 200 باشد.")
            return
        try:
            ensure_group(message.chat.id, message.chat.title)
            player_storage.set_volume(message.chat.id, volume)
        except sqlite3.Error:
            logger.exception("Could not save group volume in chat %s", message.chat.id)
            await message.reply("ذخیره میزان صدا ممکن نشد؛ خطای پایگاه‌داده.")
            return
        except ValueError as exc:
            await message.reply("تنظیم صدا انجام نشد: {}".format(exc))
            return
        await message.reply(
            "صدای پخش این گروه روی {}٪ تنظیم شد. "
            "سرویس پخش زنده در صورت فعال بودن، تغییر را اعمال می‌کند.".format(volume)
        )

    @dispatcher.message_handler(commands=["pause", "resume", "stop"])
    async def playback_state_command(message: types.Message):
        if not await require_group_admin(message):
            return
        command = (message.get_command() or "").split("@", 1)[0].lstrip("/").lower()
        try:
            ensure_group(message.chat.id, message.chat.title)
            if command == "pause":
                changed = player_storage.pause_playback(message.chat.id)
                success = "وضعیت مورد جاری به توقف موقت تغییر کرد."
                failure = "مورد جاری در وضعیت قابل توقف موقت نیست."
            elif command == "resume":
                changed = player_storage.resume_playback(message.chat.id)
                success = "وضعیت مورد جاری به ادامه تغییر کرد."
                failure = "موردی برای ادامه‌دادن در حالت توقف موقت وجود ندارد."
            else:
                changed = player_storage.stop_playback(message.chat.id)
                success = "مورد جاری از وضعیت پخش خارج شد؛ صف انتظار دست‌نخورده ماند."
                failure = "مورد جاری فعالی برای توقف وجود ندارد."
        except sqlite3.Error:
            logger.exception("Could not update playback state in chat %s", message.chat.id)
            await message.reply("تغییر وضعیت پخش به‌دلیل خطای پایگاه‌داده انجام نشد.")
            return
        if changed:
            await message.reply(
                success + "\n"
                "سرویس پخش زنده در صورت فعال بودن، این تغییر را اعمال می‌کند."
            )
        else:
            await message.reply(failure)

    return dispatcher


def main():
    if not PLAYER_BOT_TOKEN:
        raise SystemExit("PLAYER_BOT_TOKEN is missing. Configure it in your local .env file.")
    if not ALLOWED_GROUP_IDS:
        raise SystemExit("ALLOWED_GROUP_IDS is missing. Set one or more authorized group IDs in .env.")
    initialize_database()
    bot = Bot(token=PLAYER_BOT_TOKEN)
    dispatcher = build_dispatcher(bot)
    executor.start_polling(
        dispatcher,
        skip_updates=True,
        allowed_updates=["message"],
    )


if __name__ == "__main__":
    main()
