"""Isolated aiogram 3 GUARD router with fail-closed admin checks.

This router remains separate from the production aiogram 2 entry point until
both bots and their lifecycle have completed migration.
"""
import logging
import sqlite3

from aiogram import Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.types import Message

from app.guard_storage import (
    ensure_group, get_setting, get_group_stats, get_moderation_log,
    set_setting, log_action, add_blocked_word, remove_blocked_word,
    list_blocked_words,
)

logger = logging.getLogger(__name__)


def get_bot_permission_status(member):
    """Summarize bot role and moderation permissions without aiogram 2 imports."""
    status = getattr(member, "status", "unknown")
    return {
        "is_admin": status in ("creator", "administrator"),
        "can_delete_messages": bool(getattr(member, "can_delete_messages", False)),
        "can_restrict_members": bool(getattr(member, "can_restrict_members", False)),
    }


def _truncate_utf16_text(value, max_units):
    """Normalize untrusted text and truncate it within Telegram UTF-16 units."""
    normalized = " ".join(str(value or "").split())
    total_units = len(normalized.encode("utf-16-le")) // 2
    if total_units <= max_units:
        return normalized
    units = 0
    kept = []
    for character in normalized:
        character_units = 2 if ord(character) > 0xFFFF else 1
        if units + character_units > max_units - 1:
            break
        kept.append(character)
        units += character_units
    return "".join(kept) + "…"


def format_blocked_words(words, max_utf16_units=3500):
    """Format untrusted blocked words within Telegram's message-size ceiling."""
    header = "کلمات ممنوعه:"
    notice = "… ادامه فهرست در این پیام نمایش داده نشد."
    notice_units = len(notice.encode("utf-16-le")) // 2
    lines = [header]
    used_units = len(header.encode("utf-16-le")) // 2
    content_limit = max_utf16_units - notice_units - 1
    for word in words:
        value = _truncate_utf16_text(word, 60)
        line_units = len(value.encode("utf-16-le")) // 2
        if used_units + 1 + line_units > content_limit:
            if used_units + 1 + notice_units <= max_utf16_units:
                lines.append(notice)
            break
        lines.append(value)
        used_units += 1 + line_units
    return "\n".join(lines)


def format_moderation_log(entries, max_utf16_units=3500):
    """Format untrusted moderation details as bounded, single-line entries."""
    header = "آخرین رویدادهای مدیریتی:"
    lines = [header]
    used_units = len(header.encode("utf-16-le")) // 2
    for index, entry in enumerate(entries, 1):
        action = _truncate_utf16_text(entry.get("action", ""), 80)
        timestamp = _truncate_utf16_text(entry.get("created_at", ""), 40)
        detail = _truncate_utf16_text(entry.get("details", ""), 160)
        line = "{}. {} | {}".format(index, action, timestamp)
        if detail:
            line += " | " + detail
        line_units = len(line.encode("utf-16-le")) // 2
        if used_units + 1 + line_units > max_utf16_units:
            notice = "… ادامه گزارش در پیام بعدی نمایش داده نشد."
            notice_units = len(notice.encode("utf-16-le")) // 2
            if used_units + 1 + notice_units <= max_utf16_units:
                lines.append(notice)
            break
        lines.append(line)
        used_units += 1 + line_units
    return "\n".join(lines)

GUARD_HELP_TEXT = (
    "سلام! من MLBB GUARD هستم.\n\n"
    "دستورهای مدیران در گروه:\n"
    "/guard_status - نمایش وضعیت محافظت\n"
    "/guard_permissions - بررسی دسترسی‌های ربات\n"
    "/guard_on و /guard_off - روشن/خاموش کردن محافظت\n"
    "/antilink_on و /antilink_off - کنترل لینک‌ها\n"
    "/antispam_on و /antispam_off - کنترل ضداسپم\n"
    "/medialock_on و /medialock_off - محدودیت رسانه‌ها\n"
    "/welcome_on و /welcome_off - روشن/خاموش کردن خوشامدگویی\n"
    "/wordfilter_on و /wordfilter_off - فیلتر کلمات ممنوعه\n"
    "/addword عبارت و /delword عبارت و /words - مدیریت فهرست کلمات\n"
    "/adfilter_on و /adfilter_off - فیلتر تبلیغات\n"
    "/warn، /warns، /clearwarns و /warnlimit - مدیریت اخطارها\n"
    "/mute 10m و /unmute - سکوت و رفع سکوت با ریپلای\n"
    "/ban و /unban - مسدودسازی و رفع مسدودی با ریپلای\n\n"
    "برای حذف پیام، ربات باید مجوز Delete messages و برای محدودسازی اعضا "
    "مجوز Restrict members داشته باشد."
)


async def is_group_admin(message: Message) -> bool:
    """Verify group admin identity; API errors never grant privileges."""
    chat = getattr(message, "chat", None)
    if (
        chat is None
        or getattr(chat, "type", None) not in ("group", "supergroup")
    ):
        return False

    sender_chat = getattr(message, "sender_chat", None)
    if sender_chat is not None:
        # Only the group's own anonymous-admin identity is privileged.
        # Never trust a compatibility from_user on channel-originated posts.
        return getattr(sender_chat, "id", None) == chat.id

    user = getattr(message, "from_user", None)
    if user is None or getattr(user, "id", None) is None:
        return False
    try:
        member = await message.bot.get_chat_member(chat.id, user.id)
    except TelegramAPIError as exc:
        logger.warning(
            "Could not verify GUARD admin in chat %s: %s", chat.id, exc
        )
        return False
    return getattr(member, "status", None) in ("creator", "administrator")


async def require_admin(message: Message) -> bool:
    """Command-level authorization; middleware alone is not sufficient."""
    if not await is_group_admin(message):
        await message.answer("این دستور فقط برای مدیران گروه است.")
        return False
    return True


def create_guard_router():
    """Create the aiogram 3 GUARD router for migrated commands."""
    router = Router(name="mlbb_guard")

    @router.message(Command("start", "help"))
    async def start_help(message: Message):
        await message.answer(GUARD_HELP_TEXT)

    @router.message(Command("guard_status"))
    async def guard_status(message: Message):
        if not await require_admin(message):
            return
        try:
            ensure_group(message.chat.id, message.chat.title)
            values = {
                "محافظت": get_setting(message.chat.id, "guard_enabled", "1"),
                "ضدلینک": get_setting(message.chat.id, "antilink_enabled", "0"),
                "ضداسپم": get_setting(message.chat.id, "antispam_enabled", "0"),
                "قفل رسانه": get_setting(message.chat.id, "medialock_enabled", "0"),
                "فیلتر کلمات": get_setting(message.chat.id, "wordfilter_enabled", "0"),
                "فیلتر تبلیغات": get_setting(message.chat.id, "adfilter_enabled", "0"),
                "قفل فوروارد": get_setting(message.chat.id, "forwardlock_enabled", "0"),
                "خوشامدگویی": get_setting(message.chat.id, "welcome_enabled", "1"),
            }
        except sqlite3.Error:
            # Storage failures are logged and fail closed.
            logger.exception("Could not read GUARD settings for chat %s", message.chat.id)
            await message.answer("خواندن وضعیت محافظت به‌دلیل خطای پایگاه‌داده ممکن نشد.")
            return
        await message.answer(
            "وضعیت MLBB GUARD:\n" +
            "\n".join(
                "{}: {}".format(key, "روشن" if value == "1" else "خاموش")
                for key, value in values.items()
            )
        )

    @router.message(Command("guard_permissions"))
    async def guard_permissions(message: Message):
        if not await require_admin(message):
            return
        try:
            bot_member = await message.bot.get_chat_member(
                message.chat.id, message.bot.id
            )
        except TelegramAPIError as exc:
            logger.warning(
                "Could not inspect bot permissions in chat %s: %s",
                message.chat.id, exc,
            )
            await message.answer(
                "بررسی مجوزهای ربات از تلگرام ناموفق بود؛ بعداً دوباره امتحان کن."
            )
            return
        permissions = get_bot_permission_status(bot_member)
        await message.answer(
            "وضعیت دسترسی MLBB GUARD:\n"
            "مدیر گروه: {}\n"
            "حذف پیام: {}\n"
            "محدودسازی اعضا: {}".format(
                "دارد" if permissions["is_admin"] else "ندارد",
                "دارد" if permissions["can_delete_messages"] else "ندارد",
                "دارد" if permissions["can_restrict_members"] else "ندارد",
            )
        )


    @router.message(Command("guard_stats"))
    async def guard_stats(message: Message):
        if not await require_admin(message):
            return
        try:
            ensure_group(message.chat.id, message.chat.title)
            stats = get_group_stats(message.chat.id)
            settings = {
                "محافظت کلی": "guard_enabled",
                "ضدلینک": "antilink_enabled",
                "ضداسپم": "antispam_enabled",
                "قفل رسانه": "medialock_enabled",
                "فیلتر کلمات": "wordfilter_enabled",
                "فیلتر تبلیغات": "adfilter_enabled",
                "قفل فوروارد": "forwardlock_enabled",
            }
            active = [
                name for name, key in settings.items()
                if get_setting(message.chat.id, key, "0") == "1"
            ]
        except sqlite3.Error:
            logger.exception(
                "Could not read GUARD statistics for chat %s", message.chat.id
            )
            await message.answer(
                "خواندن آمار گروه به‌دلیل خطای پایگاه‌داده ممکن نشد."
            )
            return
        await message.answer(
            "آمار ثبت‌شده MLBB GUARD:\n"
            "تعداد عملیات مدیریتی ثبت‌شده: {}\n"
            "تعداد اخطارهای ثبت‌شده: {}\n"
            "تعداد عبارات ممنوعه: {}\n"
            "فیلترهای روشن: {}".format(
                stats["actions"], stats["warnings"], stats["blocked_words"],
                "، ".join(active) if active else "هیچ‌کدام"
            )
        )

    @router.message(Command("modlog"))
    async def show_moderation_log(message: Message):
        if not await require_admin(message):
            return
        try:
            ensure_group(message.chat.id, message.chat.title)
        except sqlite3.Error:
            logger.exception(
                "Could not initialize GUARD moderation log for chat %s",
                message.chat.id,
            )
            await message.answer(
                "دسترسی به گزارش مدیریتی به‌دلیل خطای پایگاه‌داده ممکن نشد."
            )
            return
        parts = (message.text or "").split(maxsplit=1)
        raw_limit = parts[1].strip() if len(parts) > 1 else "10"
        try:
            limit = int(raw_limit)
        except ValueError:
            await message.answer(
                "روش استفاده: /modlog 10 (عدد بین 1 تا 20)"
            )
            return
        if limit < 1 or limit > 20:
            await message.answer("تعداد رویدادها باید بین ۱ تا ۲۰ باشد.")
            return
        try:
            entries = get_moderation_log(message.chat.id, limit)
        except sqlite3.Error:
            logger.exception(
                "Could not read GUARD moderation log for chat %s",
                message.chat.id,
            )
            await message.answer(
                "خواندن گزارش مدیریتی انجام نشد؛ دوباره تلاش کن."
            )
            return
        if not entries:
            await message.answer(
                "هنوز رویداد مدیریتی در این گروه ثبت نشده است."
            )
            return
        await message.answer(format_moderation_log(entries))


    @router.message(Command(
        "guard_on", "guard_off", "antilink_on", "antilink_off",
        "antispam_on", "antispam_off", "medialock_on", "medialock_off",
        "wordfilter_on", "wordfilter_off", "adfilter_on", "adfilter_off",
        "forwardlock_on", "forwardlock_off", "welcome_on", "welcome_off",
    ))
    async def toggle_settings(message: Message):
        if not await require_admin(message):
            return
        try:
            ensure_group(message.chat.id, message.chat.title)
        except sqlite3.Error:
            logger.exception(
                "Could not initialize GUARD settings for chat %s",
                message.chat.id,
            )
            await message.answer(
                "تنظیمات گروه به‌دلیل خطای پایگاه‌داده بارگذاری نشد؛ هیچ تغییری انجام نشد."
            )
            return

        command_text = (message.text or "").split(maxsplit=1)[0]
        command = command_text.split("@", 1)[0].lstrip("/").lower()
        prefixes = {
            "guard_": "guard_enabled",
            "antilink_": "antilink_enabled",
            "antispam_": "antispam_enabled",
            "medialock_": "medialock_enabled",
            "wordfilter_": "wordfilter_enabled",
            "adfilter_": "adfilter_enabled",
            "forwardlock_": "forwardlock_enabled",
            "welcome_": "welcome_enabled",
        }
        key = next(
            (value for prefix, value in prefixes.items()
             if command.startswith(prefix)),
            None,
        )
        if key is None or not command.endswith(("_on", "_off")):
            return
        value = "1" if command.endswith("_on") else "0"
        try:
            set_setting(message.chat.id, key, value)
        except (sqlite3.Error, ValueError):
            logger.exception(
                "Could not save GUARD setting %s for chat %s",
                key, message.chat.id,
            )
            await message.answer(
                "ذخیره تنظیمات انجام نشد؛ وضعیت قبلی بدون تغییر باقی ماند."
            )
            return

        actor = getattr(message, "sender_chat", None)
        if actor is not None:
            actor_id = getattr(actor, "id", None)
        else:
            actor_id = getattr(getattr(message, "from_user", None), "id", None)
        audit_saved = True
        try:
            log_action(
                message.chat.id, actor_id, None, command,
                "setting={}".format(value),
            )
        except sqlite3.Error:
            audit_saved = False
            logger.exception(
                "GUARD setting %s changed in chat %s but audit logging failed",
                key, message.chat.id,
            )

        response = "{} {} شد.".format(
            key, "روشن" if value == "1" else "خاموش"
        )
        if not audit_saved:
            response += (
                "\n⚠️ تنظیم تغییر کرد، اما ثبت گزارش مدیریتی در پایگاه‌داده ناموفق بود."
            )
        await message.answer(response)


    @router.message(Command("addword", "delword", "words"))
    async def manage_blocked_words(message: Message):
        if not await require_admin(message):
            return
        try:
            ensure_group(message.chat.id, message.chat.title)
        except sqlite3.Error:
            logger.exception(
                "Could not initialize blocked-word storage for chat %s",
                message.chat.id,
            )
            await message.answer(
                "دسترسی به فهرست کلمات ممنوعه به‌دلیل خطای پایگاه‌داده ممکن نشد."
            )
            return

        command_text = (message.text or "").split(maxsplit=1)[0]
        command = command_text.split("@", 1)[0].lstrip("/").lower()
        if command == "words":
            try:
                words = list_blocked_words(message.chat.id, limit=1000)
            except sqlite3.Error:
                logger.exception(
                    "Could not read blocked words for chat %s", message.chat.id
                )
                await message.answer(
                    "خواندن فهرست کلمات ممنوعه انجام نشد؛ دوباره تلاش کن."
                )
                return
            if not words:
                await message.answer("فهرست کلمات ممنوعه این گروه خالی است.")
            else:
                await message.answer(format_blocked_words(words))
            return

        parts = (message.text or "").split(maxsplit=1)
        word = parts[1].strip() if len(parts) > 1 else ""
        if not word or len(word) > 60:
            await message.answer(
                "یک کلمه یا عبارت تا ۶۰ نویسه وارد کن. نمونه: /addword کلمه"
            )
            return

        actor = getattr(message, "sender_chat", None)
        actor_id = (
            getattr(actor, "id", None) if actor is not None
            else getattr(getattr(message, "from_user", None), "id", None)
        )
        if command == "addword":
            try:
                added = add_blocked_word(message.chat.id, word, actor_id)
            except sqlite3.Error:
                logger.exception(
                    "Could not add blocked word for chat %s", message.chat.id
                )
                await message.answer("افزودن عبارت انجام نشد؛ پایگاه‌داده خطا داد.")
                return
            if not added:
                await message.answer("این عبارت قبلاً ثبت شده یا معتبر نیست.")
                return
            action = "add_blocked_word"
            success_text = "این عبارت به فهرست ممنوعه اضافه شد."
        else:
            try:
                removed = remove_blocked_word(message.chat.id, word)
            except sqlite3.Error:
                logger.exception(
                    "Could not remove blocked word for chat %s", message.chat.id
                )
                await message.answer("حذف عبارت انجام نشد؛ پایگاه‌داده خطا داد.")
                return
            if not removed:
                await message.answer("این عبارت در فهرست ممنوعه نبود.")
                return
            action = "remove_blocked_word"
            success_text = "عبارت از فهرست ممنوعه حذف شد."

        audit_saved = True
        try:
            log_action(message.chat.id, actor_id, None, action, word)
        except sqlite3.Error:
            audit_saved = False
            logger.exception(
                "Blocked word %s in chat %s changed but audit logging failed",
                action, message.chat.id,
            )
        if audit_saved:
            await message.answer(success_text)
        else:
            await message.answer(
                success_text +
                "\n⚠️ تغییر انجام شد، اما ثبت گزارش مدیریتی در پایگاه‌داده ناموفق بود."
            )

    return router
