"""Isolated aiogram 3 PLAYER command router.

This router is not attached to the production aiogram 2 polling entry point.
"""
import logging
import sqlite3

from aiogram import Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.types import Message

from app.group_access_v3 import is_allowed_group as _is_allowed_group
from app.group_activation import OwnerActivationFilter, handle_owner_activation_message
from app.guard_storage import ensure_group
from app import player_storage

logger = logging.getLogger(__name__)


def is_allowed_group(chat_id):
    """Check PLAYER entitlement for this group (or legacy allowlist pre-migration)."""
    return _is_allowed_group(chat_id, "player")


PLAYER_HELP_TEXT = (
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


def _truncate_telegram_title(value, max_utf16_units=120):
    title = " ".join(str(value).split())
    total_units = sum(2 if ord(character) > 0xFFFF else 1 for character in title)
    if total_units <= max_utf16_units:
        return title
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
    media_label = "صوت" if item["media_type"] == "audio" else "ویدئو"
    title = _truncate_telegram_title(item["title"])
    return "{}. #{} [{}] {}".format(index, item["id"], media_label, title)


def _is_group_message(message):
    chat = getattr(message, "chat", None)
    return bool(
        chat
        and getattr(chat, "type", None) in ("group", "supergroup")
        and is_allowed_group(chat.id)
    )


async def is_group_admin(message):
    if not _is_group_message(message):
        return False
    sender_chat = getattr(message, "sender_chat", None)
    if sender_chat is not None:
        return getattr(sender_chat, "id", None) == message.chat.id
    sender = getattr(message, "from_user", None)
    if sender is None:
        return False
    try:
        member = await message.bot.get_chat_member(message.chat.id, sender.id)
        return getattr(member, "status", None) in ("creator", "administrator")
    except TelegramAPIError as exc:
        logger.warning(
            "Could not verify PLAYER admin in chat %s: %s", message.chat.id, exc
        )
        return False


async def require_group_admin(message):
    if not getattr(message, "chat", None) or not is_allowed_group(message.chat.id):
        return False
    if getattr(message.chat, "type", None) not in ("group", "supergroup"):
        await message.answer("این دستور فقط داخل گروه قابل استفاده است.")
        return False
    if not await is_group_admin(message):
        await message.answer("این دستور فقط برای مدیران گروه است.")
        return False
    return True


def _command_args(message):
    parts = (getattr(message, "text", None) or "").split(maxsplit=1)
    return parts[1].strip() if len(parts) > 1 else ""


def create_player_router():
    router = Router(name="mlbb_player")

    @router.message(OwnerActivationFilter())
    async def owner_activation(message: Message):
        await handle_owner_activation_message(message)

    @router.message(Command("start", "help"))
    async def start_help(message: Message):
        await message.answer(PLAYER_HELP_TEXT)

    @router.message(Command("add"))
    async def add_to_queue(message: Message):
        if not is_allowed_group(message.chat.id):
            return
        if message.chat.type not in ("group", "supergroup"):
            await message.answer("افزودن به صف فقط داخل گروه امکان‌پذیر است.")
            return
        if not getattr(message, "from_user", None) or getattr(message, "sender_chat", None):
            await message.answer(
                "برای ثبت درخواست در صف، از حساب شخصی تلگرام پیام بفرست؛ "
                "درخواست‌های ناشناس یا ارسالی از طرف کانال قابل انتساب نیستند."
            )
            return
        args = _command_args(message).split(maxsplit=2)
        if len(args) != 3:
            await message.answer(
                "قالب دستور:\n/add audio SOURCE TITLE\nیا\n/add video SOURCE TITLE"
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
            await message.answer("اطلاعات ورودی معتبر نیست: {}".format(exc))
            return
        except sqlite3.Error:
            logger.exception("Could not enqueue media in chat %s", message.chat.id)
            await message.answer("ذخیره مورد در صف ممکن نشد؛ خطای پایگاه‌داده.")
            return
        await message.answer(
            "به صف اضافه شد: {}\nشناسه صف: #{}".format(
                _truncate_telegram_title(title), item_id
            )
        )

    @router.message(Command("queue"))
    async def show_queue(message: Message):
        if not is_allowed_group(message.chat.id):
            return
        if message.chat.type not in ("group", "supergroup"):
            await message.answer("صف پخش فقط داخل گروه نمایش داده می‌شود.")
            return
        try:
            ensure_group(message.chat.id, message.chat.title)
            items = player_storage.get_queue(message.chat.id, limit=20)
        except sqlite3.Error:
            logger.exception("Could not read queue in chat %s", message.chat.id)
            await message.answer("خواندن صف ممکن نشد؛ دوباره تلاش کن.")
            return
        if not items:
            await message.answer("صف این گروه خالی است.")
            return
        lines = [
            format_queue_item(index, item)
            for index, item in enumerate(items, 1)
        ]
        await message.answer("صف پخش این گروه:\n" + "\n".join(lines))

    @router.message(Command("remove"))
    async def remove_from_queue(message: Message):
        if not getattr(message, "chat", None) or not is_allowed_group(message.chat.id):
            return
        if (
            message.chat.type not in ("group", "supergroup")
            or not getattr(message, "from_user", None)
            or getattr(message, "sender_chat", None)
        ):
            await message.answer(
                "برای حذف درخواست از صف، از حساب شخصی تلگرام استفاده کن؛ "
                "هویت فرستنده ناشناس یا کانالی قابل تأیید نیست."
            )
            return
        try:
            item_id = int(_command_args(message))
        except (TypeError, ValueError):
            await message.answer("قالب دستور: /remove شناسه\nشناسه هر مورد را از /queue ببین.")
            return
        try:
            ensure_group(message.chat.id, message.chat.title)
            removed = player_storage.remove_queue_item(
                message.chat.id, item_id, message.from_user.id,
                allow_any=await is_group_admin(message),
            )
        except (ValueError, sqlite3.Error):
            logger.exception(
                "Could not remove queue item %s in chat %s", item_id, message.chat.id
            )
            await message.answer("حذف درخواست انجام نشد؛ دوباره تلاش کن.")
            return
        if removed is None:
            await message.answer(
                "این مورد پیدا نشد یا درخواست متعلق به تو نیست. "
                "فقط مدیران می‌توانند درخواست دیگران را حذف کنند."
            )
            return
        await message.answer(
            "درخواست «{}» از صف حذف شد.".format(
                _truncate_telegram_title(removed["title"])
            )
        )

    @router.message(Command("skip"))
    async def skip_queue_item(message: Message):
        if not await require_group_admin(message):
            return
        try:
            ensure_group(message.chat.id, message.chat.title)
            item = player_storage.skip_current(message.chat.id)
        except sqlite3.Error:
            logger.exception("Could not skip queue item in chat %s", message.chat.id)
            await message.answer("ردکردن مورد صف ممکن نشد؛ خطای پایگاه‌داده.")
            return
        if item is None:
            await message.answer("صف انتظار خالی است؛ وضعیت مورد جاری پاک شد.")
        else:
            await message.answer(
                "مورد جاری به این مورد بعدی تغییر کرد: {}\n"
                "سرویس پخش زنده در نوبت بعدی همگام‌سازی این تغییر را اعمال می‌کند.".format(
                    _truncate_telegram_title(item["title"])
                )
            )

    @router.message(Command("clearqueue"))
    async def clear_group_queue(message: Message):
        if not await require_group_admin(message):
            return
        try:
            ensure_group(message.chat.id, message.chat.title)
            removed = player_storage.clear_queue(message.chat.id)
        except sqlite3.Error:
            logger.exception("Could not clear queue in chat %s", message.chat.id)
            await message.answer("پاک‌کردن صف انجام نشد؛ خطای پایگاه‌داده.")
            return
        await message.answer("{} مورد از صف همین گروه پاک شد.".format(removed))

    @router.message(Command("playnext"))
    async def play_next_metadata(message: Message):
        if not await require_group_admin(message):
            return
        try:
            ensure_group(message.chat.id, message.chat.title)
            item = player_storage.start_next(message.chat.id)
        except sqlite3.Error:
            logger.exception("Could not set current item in chat %s", message.chat.id)
            await message.answer("ثبت مورد جاری ممکن نشد؛ خطای پایگاه‌داده.")
            return
        if item is None:
            try:
                state = player_storage.get_playback_state(message.chat.id)
            except sqlite3.Error:
                logger.exception("Could not read playback state in chat %s", message.chat.id)
                await message.answer("خواندن وضعیت پخش ممکن نشد؛ دوباره تلاش کن.")
                return
            if state["status"] in ("playing", "paused"):
                await message.answer("برای این گروه از قبل یک مورد جاری ثبت شده است.")
            else:
                await message.answer("صف این گروه خالی است.")
            return
        await message.answer(
            "این مورد به‌عنوان مورد جاری ثبت شد: {}\n"
            "سرویس پخش زنده در صورت فعال بودن، این مورد را اجرا می‌کند.".format(
                _truncate_telegram_title(item["title"])
            )
        )

    @router.message(Command("now"))
    async def show_current_item(message: Message):
        if not is_allowed_group(message.chat.id):
            return
        if message.chat.type not in ("group", "supergroup"):
            await message.answer("وضعیت پخش فقط داخل گروه نمایش داده می‌شود.")
            return
        try:
            state = player_storage.get_playback_state(message.chat.id)
        except sqlite3.Error:
            logger.exception("Could not read playback state in chat %s", message.chat.id)
            await message.answer("خواندن وضعیت پخش ممکن نشد.")
            return
        if state["status"] == "idle":
            await message.answer("در حال حاضر موردی به‌عنوان جاری ثبت نشده است.")
        else:
            await message.answer(
                "مورد جاری: {}\nنوع: {}\nوضعیت: {}".format(
                    _truncate_telegram_title(state["title"]), state["media_type"],
                    "در حال پخش" if state["status"] == "playing" else "متوقف موقت",
                )
            )

    @router.message(Command("volume"))
    async def set_group_volume(message: Message):
        if not await require_group_admin(message):
            return
        try:
            volume = int(_command_args(message))
        except (TypeError, ValueError):
            await message.answer("قالب دستور: /volume 0 تا 200")
            return
        if not 0 <= volume <= 200:
            await message.answer("میزان صدا باید بین 0 تا 200 باشد.")
            return
        try:
            ensure_group(message.chat.id, message.chat.title)
            player_storage.set_volume(message.chat.id, volume)
        except sqlite3.Error:
            logger.exception("Could not save group volume in chat %s", message.chat.id)
            await message.answer("ذخیره میزان صدا ممکن نشد؛ خطای پایگاه‌داده.")
            return
        except ValueError as exc:
            await message.answer("تنظیم صدا انجام نشد: {}".format(exc))
            return
        await message.answer(
            "صدای پخش این گروه روی {}٪ تنظیم شد. "
            "سرویس پخش زنده در صورت فعال بودن، تغییر را اعمال می‌کند.".format(volume)
        )

    @router.message(Command("pause", "resume", "stop"))
    async def playback_state_command(message: Message):
        if not await require_group_admin(message):
            return
        command = (message.text or "").split(maxsplit=1)[0].split("@", 1)[0].lstrip("/").lower()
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
            await message.answer("تغییر وضعیت پخش به‌دلیل خطای پایگاه‌داده انجام نشد.")
            return
        if changed:
            await message.answer(
                success + "\nسرویس پخش زنده در صورت فعال بودن، این تغییر را اعمال می‌کند."
            )
        else:
            await message.answer(failure)

    return router
