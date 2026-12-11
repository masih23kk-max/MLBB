"""Isolated aiogram 3 GUARD router with fail-closed admin checks.

This router remains separate from the production aiogram 2 entry point until
both bots and their lifecycle have completed migration.
"""
import asyncio
import functools
import logging
import sqlite3
from datetime import datetime, timedelta

from aiogram import Router
from aiogram.exceptions import TelegramBadRequest as BadRequest, TelegramAPIError
from aiogram.filters import Command
from aiogram.types import ChatPermissions, Message

from app.group_access_v3 import is_allowed_group
from app.moderation import build_unmute_permissions, parse_duration

from app.guard_storage import (
    ensure_group, get_setting, get_group_stats, get_moderation_log,
    set_setting, log_action, add_blocked_word, remove_blocked_word,
    list_blocked_words, add_warning, count_warnings, get_warning_history,
    clear_warnings, save_mute_permissions, get_mute_permissions,
    delete_mute_permissions,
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


def _moderation_actor_id(message):
    sender_chat = getattr(message, "sender_chat", None)
    if sender_chat is not None:
        return getattr(sender_chat, "id", None)
    return getattr(getattr(message, "from_user", None), "id", None)


def _is_protected_warning_target(target, actor_id=None, member=None):
    if target is None or bool(getattr(target, "is_bot", False)):
        return True
    target_id = getattr(target, "id", None)
    if target_id is None or (actor_id is not None and target_id == actor_id):
        return True
    return member is not None and getattr(member, "status", None) in (
        "creator", "administrator"
    )


def _is_active_group_member(member):
    status = getattr(member, "status", None)
    return status == "member" or (
        status == "restricted" and bool(getattr(member, "is_member", False))
    )


def format_warning_history(total, history, max_utf16_units=3500):
    """Format recent warning history within Telegram's message-size ceiling."""
    header = "تعداد کل اخطارها: {}".format(total)
    notice = "… ادامه سوابق در این پیام نمایش داده نشد."
    notice_units = len(notice.encode("utf-16-le")) // 2
    lines = [header]
    used_units = len(header.encode("utf-16-le")) // 2
    content_limit = max_utf16_units - notice_units - 1
    for index, item in enumerate(history, 1):
        reason = _truncate_utf16_text(item.get("reason") or "بدون توضیح", 180)
        created_at = _truncate_utf16_text(item.get("created_at", ""), 40)
        line = "{}. {} | {}".format(index, reason, created_at)
        line_units = len(line.encode("utf-16-le")) // 2
        if used_units + 1 + line_units > content_limit:
            if used_units + 1 + notice_units <= max_utf16_units:
                lines.append(notice)
            break
        lines.append(line)
        used_units += 1 + line_units
    return "\n".join(lines)


async def reply_moderation_completion(message, success_text, audit_saved=True, warning_text=None):
    if warning_text:
        success_text += "\n⚠️ " + warning_text
    if not audit_saved:
        success_text += (
            "\n⚠️ عملیات انجام شد، اما ثبت گزارش مدیریتی در پایگاه‌داده ناموفق بود."
        )
    try:
        await message.answer(success_text)
        return True
    except TelegramAPIError:
        logger.exception(
            "GUARD action completed in chat %s but confirmation could not be sent",
            message.chat.id,
        )
        return False


_moderation_target_locks = {}


def _get_moderation_lock(chat_id, user_id):
    key = (chat_id, user_id)
    lock = _moderation_target_locks.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _moderation_target_locks[key] = lock
    return lock


def _is_protected_moderation_target(target, actor_id=None, member=None):
    if target is None or bool(getattr(target, "is_bot", False)):
        return True
    target_id = getattr(target, "id", None)
    if target_id is None or (actor_id is not None and target_id == actor_id):
        return True
    return member is not None and getattr(member, "status", None) in (
        "creator", "administrator"
    )


def _reply_target(message, instruction=None):
    reply = getattr(message, "reply_to_message", None)
    if (
        reply is None or getattr(reply, "sender_chat", None) is not None
        or getattr(reply, "from_user", None) is None
    ):
        return None
    return reply.from_user

def serialize_target_moderation(handler):
    """Serialize state-changing moderation for each group/member pair."""
    @functools.wraps(handler)
    async def wrapped(message):
        target = _reply_target(message)
        if target is None:
            return await handler(message)
        async with _get_moderation_lock(message.chat.id, target.id):
            return await handler(message)
    return wrapped





def _safe_log_action(chat_id, actor_id, target_id, action, details):
    try:
        log_action(chat_id, actor_id, target_id, action, details)
        return True
    except sqlite3.Error:
        logger.exception(
            "GUARD action %s completed in chat %s but audit logging failed",
            action, chat_id,
        )
        return False



async def verify_unmute_state(bot, chat_id, user_id, expected_permissions):
    """Verify an ambiguous unmute against the exact saved permission snapshot."""
    try:
        member = await bot.get_chat_member(chat_id, user_id)
    except TelegramAPIError as exc:
        logger.warning(
            "Could not verify unmute state in chat %s for user %s: %s",
            chat_id, user_id, exc,
        )
        return None
    status = getattr(member, "status", None)
    if status == "member":
        return True
    if status != "restricted" or not bool(getattr(member, "is_member", False)):
        return False
    actual = {
        key: getattr(member, key, None) for key in expected_permissions
    }
    if any(type(value) is not bool for value in actual.values()):
        return None
    return actual == expected_permissions


async def _verify_ban_state(bot, chat_id, user_id, expected_banned):
    """Return True/False for confirmed ban state, or None if unverifiable."""
    try:
        member = await bot.get_chat_member(chat_id, user_id)
    except TelegramAPIError:
        logger.exception(
            "Could not verify ban state in chat %s for user %s",
            chat_id, user_id,
        )
        return None
    is_banned = getattr(member, "status", None) == "kicked"
    return is_banned is expected_banned



async def verify_unmute_state(bot, chat_id, user_id, expected_permissions):
    """Verify an ambiguous unmute against Telegram's current member state."""
    try:
        member = await bot.get_chat_member(chat_id, user_id)
    except TelegramAPIError as exc:
        logger.warning(
            "Could not verify unmute state in chat %s for user %s: %s",
            chat_id, user_id, exc,
        )
        return None
    status = getattr(member, "status", None)
    if status == "member":
        return True
    if status != "restricted" or not bool(getattr(member, "is_member", False)):
        return False
    actual = {
        key: getattr(member, key, None) for key in expected_permissions
    }
    if any(type(value) is not bool for value in actual.values()):
        return None
    return actual == expected_permissions


async def verify_unmute_state(bot, chat_id, user_id, expected_permissions):
    """Verify exact restored permissions after an ambiguous Telegram response."""
    try:
        member = await bot.get_chat_member(chat_id, user_id)
    except TelegramAPIError as exc:
        logger.warning(
            "Could not verify unmute state in chat %s for user %s: %s",
            chat_id, user_id, exc,
        )
        return None
    status = getattr(member, "status", None)
    if status == "member":
        return True
    if status != "restricted" or not bool(getattr(member, "is_member", False)):
        return False
    actual = {key: getattr(member, key, None) for key in expected_permissions}
    if any(type(value) is not bool for value in actual.values()):
        return None
    return actual == expected_permissions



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
        or not is_allowed_group(getattr(chat, "id", None))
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


    @router.message(Command("warn"))
    async def warn_user(message: Message):
        if not await require_admin(message):
            return
        reply = getattr(message, "reply_to_message", None)
        target = getattr(reply, "from_user", None) if reply else None
        if reply is None or getattr(reply, "sender_chat", None) is not None or target is None:
            await message.answer(
                "برای اخطار، روی پیام کاربر ریپلای کن و /warn بفرست."
            )
            return
        actor_id = _moderation_actor_id(message)
        if _is_protected_warning_target(target, actor_id):
            await message.answer("برای این کاربر نمی‌توان اخطار ثبت کرد.")
            return
        try:
            target_member = await message.bot.get_chat_member(
                message.chat.id, target.id
            )
        except TelegramAPIError as exc:
            logger.warning(
                "Could not verify warning target role in chat %s for user %s: %s",
                message.chat.id, target.id, exc,
            )
            await message.answer(
                "وضعیت کاربر در گروه بررسی نشد؛ برای جلوگیری از اخطار اشتباهی، "
                "هیچ اخطاری ثبت نشد."
            )
            return
        if _is_protected_warning_target(target, actor_id, target_member):
            await message.answer("برای مدیران گروه اخطار ثبت نمی‌شود.")
            return
        if not _is_active_group_member(target_member):
            await message.answer(
                "این کاربر در حال حاضر عضو فعال گروه نیست؛ اخطاری ثبت نشد."
            )
            return
        parts = (message.text or "").split(maxsplit=1)
        reason = (parts[1].strip() if len(parts) > 1 else "بدون توضیح")[:500]
        try:
            add_warning(message.chat.id, target.id, actor_id, reason)
        except sqlite3.Error:
            logger.exception(
                "Could not save warning in chat %s for user %s",
                message.chat.id, target.id,
            )
            await message.answer(
                "ثبت اخطار به‌دلیل خطای پایگاه‌داده انجام نشد؛ "
                "هیچ اخطاری ثبت‌شده اعلام نمی‌شود."
            )
            return
        try:
            total = count_warnings(message.chat.id, target.id)
        except sqlite3.Error:
            logger.exception(
                "Warning saved but count failed in chat %s for user %s",
                message.chat.id, target.id,
            )
            audit_saved = True
            try:
                log_action(message.chat.id, actor_id, target.id, "warn", reason)
            except sqlite3.Error:
                audit_saved = False
            await reply_moderation_completion(
                message,
                "اخطار ثبت شد، اما شمارش سوابق به‌دلیل خطای پایگاه‌داده ممکن نشد.",
                audit_saved,
            )
            return
        audit_saved = True
        try:
            log_action(message.chat.id, actor_id, target.id, "warn", reason)
        except sqlite3.Error:
            audit_saved = False
            logger.exception(
                "Warning saved but audit logging failed in chat %s for user %s",
                message.chat.id, target.id,
            )
        try:
            limit = int(get_setting(message.chat.id, "warning_limit", "3"))
        except sqlite3.Error:
            logger.exception(
                "Warning saved but warning limit could not be read for chat %s",
                message.chat.id,
            )
            await reply_moderation_completion(
                message,
                "اخطار ثبت شد و تعداد سوابق {} است؛ اما خواندن سقف اخطار "
                "به‌دلیل خطای پایگاه‌داده ممکن نشد.".format(total),
                audit_saved,
            )
            return
        response = "به {} اخطار داده شد. تعداد اخطارها: {}/{}.".format(
            getattr(target, "full_name", str(target.id)), total, limit
        )
        if total >= limit:
            response += (
                "\nبه سقف اخطار رسیده است؛ مدیران می‌توانند با بررسی سوابق، "
                "درباره محدودسازی تصمیم بگیرند."
            )
        await reply_moderation_completion(message, response, audit_saved)

    @router.message(Command("warnlimit"))
    async def set_warning_limit(message: Message):
        if not await require_admin(message):
            return
        try:
            ensure_group(message.chat.id, message.chat.title)
        except sqlite3.Error:
            logger.exception(
                "Could not initialize warning settings for chat %s",
                message.chat.id,
            )
            await message.answer(
                "تنظیم سقف اخطار به‌دلیل خطای پایگاه‌داده انجام نشد."
            )
            return
        parts = (message.text or "").split(maxsplit=1)
        raw_limit = parts[1].strip() if len(parts) > 1 else ""
        try:
            limit = int(raw_limit)
        except (TypeError, ValueError):
            await message.answer("روش استفاده: /warnlimit 3 (عدد بین ۲ تا ۱۰)")
            return
        if limit < 2 or limit > 10:
            await message.answer("سقف اخطار باید عددی بین ۲ تا ۱۰ باشد.")
            return
        try:
            set_setting(message.chat.id, "warning_limit", str(limit))
        except (sqlite3.Error, ValueError):
            logger.exception(
                "Could not save warning limit for chat %s", message.chat.id
            )
            await message.answer("ذخیره سقف اخطار انجام نشد؛ مقدار قبلی حفظ شد.")
            return
        actor_id = _moderation_actor_id(message)
        audit_saved = True
        try:
            log_action(
                message.chat.id, actor_id, None, "set_warning_limit", str(limit)
            )
        except sqlite3.Error:
            audit_saved = False
            logger.exception(
                "Warning limit changed in chat %s but audit logging failed",
                message.chat.id,
            )
        await reply_moderation_completion(
            message,
            "سقف اخطار این گروه روی {} تنظیم شد.".format(limit),
            audit_saved,
        )

    @router.message(Command("warns", "clearwarns"))
    async def warning_management(message: Message):
        if not await require_admin(message):
            return
        reply = getattr(message, "reply_to_message", None)
        target = getattr(reply, "from_user", None) if reply else None
        if reply is None or getattr(reply, "sender_chat", None) is not None or target is None:
            await message.answer("این دستور را در پاسخ به پیام کاربر بفرست.")
            return
        if bool(getattr(target, "is_bot", False)):
            await message.answer("برای ربات‌ها سابقه اخطار نمایش داده نمی‌شود.")
            return
        command_text = (message.text or "").split(maxsplit=1)[0]
        command = command_text.split("@", 1)[0].lstrip("/").lower()
        if command == "clearwarns":
            try:
                removed = clear_warnings(message.chat.id, target.id)
            except sqlite3.Error:
                logger.exception(
                    "Could not clear warnings in chat %s for user %s",
                    message.chat.id, target.id,
                )
                await message.answer(
                    "پاک‌کردن سوابق اخطار به‌دلیل خطای پایگاه‌داده انجام نشد."
                )
                return
            actor_id = _moderation_actor_id(message)
            audit_saved = True
            try:
                log_action(
                    message.chat.id, actor_id, target.id, "clear_warnings",
                    "removed={}".format(removed),
                )
            except sqlite3.Error:
                audit_saved = False
                logger.exception(
                    "Warnings cleared in chat %s for user %s but audit failed",
                    message.chat.id, target.id,
                )
            await reply_moderation_completion(
                message,
                "تعداد {} اخطار از سوابق کاربر پاک شد.".format(removed),
                audit_saved,
            )
            return
        try:
            total = count_warnings(message.chat.id, target.id)
            history = get_warning_history(message.chat.id, target.id, limit=5)
        except sqlite3.Error:
            logger.exception(
                "Could not read warning history in chat %s for user %s",
                message.chat.id, target.id,
            )
            await message.answer(
                "خواندن سوابق اخطار به‌دلیل خطای پایگاه‌داده ممکن نشد."
            )
            return
        if not history:
            await message.answer("این کاربر در این گروه اخطاری ندارد.")
            return
        await message.answer(format_warning_history(total, history))



    @router.message(Command("mute"))
    @serialize_target_moderation
    async def mute_user(message: Message):
        if not await require_admin(message):
            return
        target = _reply_target(message, "mute")
        if target is None:
            await message.answer(
                "برای سکوت، روی پیام عضو ریپلای کن و مثلاً /mute 10m بفرست."
            )
            return
        actor_id = _moderation_actor_id(message)
        if _is_protected_moderation_target(target, actor_id):
            await message.answer("نمی‌توان این کاربر را بی‌صدا کرد.")
            return
        parts = (message.text or "").split(maxsplit=1)
        duration_text = parts[1].strip() if len(parts) > 1 else ""
        seconds = parse_duration(duration_text)
        if seconds is None:
            await message.answer(
                "مدت نامعتبر است. نمونه: /mute 10m یا /mute 1h30m "
                "(از ۱ دقیقه تا ۳۰ روز)."
            )
            return

        snapshot_saved = False
        restriction_request_attempted = False
        restriction_applied = False
        try:
            target_member = await message.bot.get_chat_member(
                message.chat.id, target.id
            )
            if _is_protected_moderation_target(target, actor_id, target_member):
                await message.answer("امکان بی‌صدا کردن مدیران گروه وجود ندارد.")
                return
            if getattr(target_member, "status", None) != "member":
                await message.answer(
                    "این کاربر از قبل محدودیت یا وضعیت عضویت ویژه دارد؛ "
                    "برای حفظ دسترسی‌های اختصاصی او، سکوت جدید انجام نشد."
                )
                return
            chat = await message.bot.get_chat(message.chat.id)
            original_permissions = build_unmute_permissions(
                getattr(chat, "permissions", None)
            )
            if original_permissions is None:
                await message.answer(
                    "مجوزهای فعلی گروه کامل دریافت نشد؛ برای جلوگیری از تغییر "
                    "ناخواسته دسترسی‌ها، سکوت انجام نشد."
                )
                return
            ensure_group(message.chat.id, message.chat.title)
            save_mute_permissions(
                message.chat.id, target.id, original_permissions
            )
            snapshot_saved = True
            until = datetime.utcnow() + timedelta(seconds=seconds)
            restriction_request_attempted = True
            await message.bot.restrict_chat_member(
                message.chat.id,
                target.id,
                permissions=ChatPermissions(
                    can_send_messages=False,
                    can_send_audios=False,
                    can_send_documents=False,
                    can_send_photos=False,
                    can_send_videos=False,
                    can_send_video_notes=False,
                    can_send_voice_notes=False,
                    can_send_polls=False,
                    can_send_other_messages=False,
                    can_add_web_page_previews=False,
                ),
                until_date=until,
            )
            restriction_applied = True
            audit_saved = _safe_log_action(
                message.chat.id, actor_id, target.id, "mute",
                "duration_seconds={}".format(seconds),
            )
            await reply_moderation_completion(
                message,
                "{} به مدت {} بی‌صدا شد.".format(
                    getattr(target, "full_name", str(target.id)),
                    duration_text,
                ),
                audit_saved,
            )
        except sqlite3.Error:
            if snapshot_saved and not restriction_applied:
                try:
                    delete_mute_permissions(message.chat.id, target.id)
                except sqlite3.Error:
                    logger.exception(
                        "Could not roll back mute snapshot in chat %s user %s",
                        message.chat.id, target.id,
                    )
            logger.exception(
                "Could not save mute permission snapshot in chat %s",
                message.chat.id,
            )
            await message.answer(
                "ثبت امن وضعیت دسترسی کاربر انجام نشد؛ سکوت اعمال نشد."
            )
        except (TypeError, ValueError):
            if snapshot_saved and not restriction_applied:
                try:
                    delete_mute_permissions(message.chat.id, target.id)
                except sqlite3.Error:
                    logger.exception(
                        "Could not remove invalid mute snapshot in chat %s user %s",
                        message.chat.id, target.id,
                    )
            logger.exception(
                "Invalid mute permission snapshot in chat %s for user %s",
                message.chat.id, target.id,
            )
            await message.answer(
                "اطلاعات دسترسی گروه برای ثبت امن سکوت معتبر نبود؛ "
                "هیچ محدودیتی اعمال نشد."
            )
        except BadRequest as exc:
            if snapshot_saved and not restriction_applied:
                try:
                    delete_mute_permissions(message.chat.id, target.id)
                except sqlite3.Error:
                    logger.exception(
                        "Could not remove rejected mute snapshot in chat %s user %s",
                        message.chat.id, target.id,
                    )
            if restriction_request_attempted:
                logger.info(
                    "Mute request rejected in chat %s for user %s: %s",
                    message.chat.id, target.id, exc,
                )
                await message.answer(
                    "درخواست سکوت از طرف تلگرام رد شد. دسترسی Restrict members "
                    "ربات و وضعیت عضو را بررسی کن."
                )
            else:
                logger.warning(
                    "Mute precondition lookup failed in chat %s for user %s: %s",
                    message.chat.id, target.id, exc,
                )
                await message.answer(
                    "بررسی اولیه وضعیت عضو یا مجوزهای گروه از تلگرام ناموفق بود؛ "
                    "هیچ درخواست سکوتی ارسال نشد."
                )
        except TelegramAPIError as exc:
            if not restriction_request_attempted:
                logger.warning(
                    "Could not verify mute preconditions in chat %s for user %s: %s",
                    message.chat.id, target.id, exc,
                )
                await message.answer(
                    "بررسی اولیه وضعیت عضو یا مجوزهای گروه ناموفق بود؛ "
                    "هیچ درخواست سکوتی ارسال نشد. بعداً دوباره تلاش کن."
                )
                return
            logger.warning(
                "Mute outcome may be unknown in chat %s for user %s; "
                "keeping permission snapshot: %s",
                message.chat.id, target.id, exc,
            )
            await message.answer(
                "پاسخ درخواست سکوت قطعی نبود؛ سابقه دسترسی قبلی حفظ شده است. "
                "وضعیت عضو را بررسی کن و فقط اگر سکوت اعمال شده بود، "
                "/unmute را اجرا کن."
            )


    @router.message(Command("mute"))
    @serialize_target_moderation
    async def mute_user(message: Message):
        if not await require_admin(message):
            return
        target = _reply_target(message, "mute")
        if target is None:
            await message.answer("برای سکوت، روی پیام عضو ریپلای کن و مثلاً /mute 10m بفرست.")
            return
        actor_id = _moderation_actor_id(message)
        if _is_protected_moderation_target(target, actor_id):
            await message.answer("نمی‌توان این کاربر را بی‌صدا کرد.")
            return
        parts = (message.text or "").split(maxsplit=1)
        duration_text = parts[1].strip() if len(parts) > 1 else ""
        seconds = parse_duration(duration_text)
        if seconds is None:
            await message.answer("مدت نامعتبر است. نمونه: /mute 10m یا /mute 1h30m (از ۱ دقیقه تا ۳۰ روز).")
            return

        snapshot_saved = False
        restriction_request_attempted = False
        restriction_applied = False
        try:
            target_member = await message.bot.get_chat_member(
                message.chat.id, target.id
            )
            if _is_protected_moderation_target(target, actor_id, target_member):
                await message.answer("امکان بی‌صدا کردن مدیران گروه وجود ندارد.")
                return
            if getattr(target_member, "status", None) != "member":
                await message.answer(
                    "این کاربر از قبل محدودیت یا وضعیت عضویت ویژه دارد؛ برای حفظ دسترسی‌های اختصاصی او، سکوت جدید انجام نشد."
                )
                return
            chat = await message.bot.get_chat(message.chat.id)
            original_permissions = build_unmute_permissions(
                getattr(chat, "permissions", None)
            )
            if original_permissions is None:
                await message.answer(
                    "مجوزهای فعلی گروه کامل دریافت نشد؛ برای جلوگیری از تغییر ناخواسته دسترسی‌ها، سکوت انجام نشد."
                )
                return
            ensure_group(message.chat.id, message.chat.title)
            save_mute_permissions(message.chat.id, target.id, original_permissions)
            snapshot_saved = True
            until = datetime.utcnow() + timedelta(seconds=seconds)
            restriction_request_attempted = True
            async with _get_moderation_lock(message.chat.id, target.id):
                await message.bot.restrict_chat_member(
                    message.chat.id,
                    target.id,
                    permissions=ChatPermissions(
                        can_send_messages=False,
                        can_send_audios=False,
                        can_send_documents=False,
                        can_send_photos=False,
                        can_send_videos=False,
                        can_send_video_notes=False,
                        can_send_voice_notes=False,
                        can_send_polls=False,
                        can_send_other_messages=False,
                        can_add_web_page_previews=False,
                    ),
                    until_date=until,
                )
            restriction_applied = True
            audit_saved = _safe_log_action(
                message.chat.id, actor_id, target.id, "mute",
                "duration_seconds={}".format(seconds),
            )
            await reply_moderation_completion(
                message,
                "{} به مدت {} بی‌صدا شد.".format(
                    getattr(target, "full_name", str(target.id)), duration_text
                ),
                audit_saved,
            )
        except sqlite3.Error:
            if snapshot_saved and not restriction_applied:
                try:
                    delete_mute_permissions(message.chat.id, target.id)
                except sqlite3.Error:
                    logger.exception(
                        "Could not roll back mute snapshot in chat %s for user %s",
                        message.chat.id, target.id,
                    )
            logger.exception(
                "Could not save mute permission snapshot in chat %s", message.chat.id
            )
            await message.answer("ثبت امن وضعیت دسترسی کاربر انجام نشد؛ سکوت اعمال نشد.")
        except BadRequest as exc:
            if snapshot_saved and not restriction_applied:
                try:
                    delete_mute_permissions(message.chat.id, target.id)
                except sqlite3.Error:
                    logger.exception(
                        "Could not remove rejected mute snapshot in chat %s for user %s",
                        message.chat.id, target.id,
                    )
            if restriction_request_attempted:
                logger.info(
                    "Mute request rejected in chat %s for user %s: %s",
                    message.chat.id, target.id, exc,
                )
                await message.answer(
                    "درخواست سکوت از طرف تلگرام رد شد. دسترسی Restrict members ربات و وضعیت عضو را بررسی کن."
                )
            else:
                await message.answer(
                    "بررسی اولیه وضعیت عضو یا مجوزهای گروه از تلگرام ناموفق بود؛ هیچ درخواست سکوتی ارسال نشد."
                )
        except TelegramAPIError as exc:
            if not restriction_request_attempted:
                logger.warning(
                    "Could not verify mute preconditions in chat %s for user %s: %s",
                    message.chat.id, target.id, exc,
                )
                await message.answer(
                    "بررسی اولیه وضعیت عضو یا مجوزهای گروه ناموفق بود؛ هیچ درخواست سکوتی ارسال نشد."
                )
                return
            await message.answer(
                "پاسخ درخواست سکوت قطعی نبود؛ سابقه دسترسی قبلی حفظ شده است. وضعیت عضو را بررسی کن و فقط اگر سکوت اعمال شده بود، /unmute را اجرا کن."
            )

    @router.message(Command("ban"))
    @serialize_target_moderation
    async def ban_user(message: Message):
        if not await require_admin(message):
            return
        target = _reply_target(message, "ban")
        if target is None:
            await message.answer("برای مسدودسازی، روی پیام عضو ریپلای کن و /ban بفرست.")
            return
        actor_id = _moderation_actor_id(message)
        if _is_protected_moderation_target(target, actor_id):
            await message.answer("نمی‌توان این کاربر را مسدود کرد.")
            return
        ban_request_attempted = False
        ban_applied = False
        try:
            target_member = await message.bot.get_chat_member(message.chat.id, target.id)
            if _is_protected_moderation_target(target, actor_id, target_member):
                await message.answer("امکان مسدودسازی مدیران گروه وجود ندارد.")
                return
            if getattr(target_member, "status", None) == "kicked":
                await message.answer("این کاربر از قبل مسدود است.")
                return
            if not _is_active_group_member(target_member):
                await message.answer("این کاربر در حال حاضر عضو فعال گروه نیست؛ مسدودسازی انجام نشد.")
                return
            ban_request_attempted = True
            await message.bot.ban_chat_member(
                message.chat.id, target.id, revoke_messages=False
            )
            ban_applied = True
            audit_saved = _safe_log_action(
                message.chat.id, actor_id, target.id, "ban", "permanent"
            )
            await reply_moderation_completion(
                message,
                "{} از گروه مسدود شد.".format(
                    getattr(target, "full_name", str(target.id))
                ),
                audit_saved,
            )
        except TelegramAPIError as exc:
            if ban_applied:
                logger.warning(
                    "Ban succeeded but follow-up failed in chat %s for user %s: %s",
                    message.chat.id, target.id, exc,
                )
                return
            if not ban_request_attempted:
                await message.answer(
                    "بررسی اولیه وضعیت کاربر ناموفق بود؛ هیچ درخواست مسدودسازی ارسال نشد."
                )
                return
            confirmed = await _verify_ban_state(
                message.bot, message.chat.id, target.id, True
            )
            if confirmed is True:
                audit_saved = _safe_log_action(
                    message.chat.id, actor_id, target.id, "ban",
                    "permanent; confirmed_after_ambiguous_response",
                )
                await reply_moderation_completion(
                    message,
                    "پاسخ اولیه تلگرام قطعی نبود، اما مسدود بودن کاربر با بررسی مجدد تأیید شد.",
                    audit_saved,
                )
            elif confirmed is False:
                await message.answer("بررسی مجدد نشان داد کاربر مسدود نشده است؛ عملیات کامل نشد.")
            else:
                await message.answer("نتیجه مسدودسازی نامشخص است؛ وضعیت کاربر را در تلگرام بررسی کن و فعلاً دستور را تکرار نکن.")

    @router.message(Command("unban"))
    @serialize_target_moderation
    async def unban_user(message: Message):
        if not await require_admin(message):
            return
        target = _reply_target(message, "unban")
        if target is None:
            await message.answer("برای رفع مسدودی، روی پیام قبلی کاربر ریپلای کن و /unban بفرست.")
            return
        actor_id = _moderation_actor_id(message)
        if _is_protected_moderation_target(target, actor_id):
            await message.answer("برای این کاربر نمی‌توان رفع مسدودی انجام داد.")
            return
        unban_request_attempted = False
        unban_applied = False
        try:
            target_member = await message.bot.get_chat_member(message.chat.id, target.id)
            if _is_protected_moderation_target(target, actor_id, target_member):
                await message.answer("این کاربر مدیر گروه است و مسدود نیست.")
                return
            if getattr(target_member, "status", None) != "kicked":
                await message.answer("این کاربر در حال حاضر مسدود نیست؛ عملیات رفع مسدودی انجام نشد.")
                return
            unban_request_attempted = True
            await message.bot.unban_chat_member(
                message.chat.id, target.id, only_if_banned=True
            )
            unban_applied = True
            audit_saved = _safe_log_action(
                message.chat.id, actor_id, target.id, "unban", "only_if_banned"
            )
            await reply_moderation_completion(
                message,
                "مسدودی {} برداشته شد؛ کاربر می‌تواند دوباره با لینک دعوت وارد شود.".format(
                    getattr(target, "full_name", str(target.id))
                ),
                audit_saved,
            )
        except TelegramAPIError as exc:
            if unban_applied:
                logger.warning(
                    "Unban succeeded but follow-up failed in chat %s for user %s: %s",
                    message.chat.id, target.id, exc,
                )
                return
            if not unban_request_attempted:
                await message.answer(
                    "بررسی اولیه وضعیت کاربر ناموفق بود؛ هیچ درخواست رفع مسدودی ارسال نشد."
                )
                return
            confirmed = await _verify_ban_state(
                message.bot, message.chat.id, target.id, False
            )
            if confirmed is True:
                audit_saved = _safe_log_action(
                    message.chat.id, actor_id, target.id, "unban",
                    "only_if_banned; confirmed_after_ambiguous_response",
                )
                await reply_moderation_completion(
                    message,
                    "پاسخ اولیه تلگرام قطعی نبود، اما رفع مسدودی با بررسی مجدد تأیید شد.",
                    audit_saved,
                )
            elif confirmed is False:
                await message.answer("بررسی مجدد نشان می‌دهد کاربر هنوز مسدود است؛ رفع مسدودی کامل نشده است.")
            else:
                await message.answer("نتیجه رفع مسدودی نامشخص است؛ وضعیت کاربر را در تلگرام بررسی کن و فعلاً دستور را تکرار نکن.")




    @router.message(Command("mute"))
    async def mute_user(message: Message):
        if not await require_admin(message):
            return
        target = _reply_target(message, "mute")
        if target is None:
            await message.answer(
                "برای سکوت، روی پیام عضو ریپلای کن و مثلاً /mute 10m بفرست."
            )
            return
        actor_id = _moderation_actor_id(message)
        if _is_protected_moderation_target(target, actor_id):
            await message.answer("نمی‌توان این کاربر را بی‌صدا کرد.")
            return
        parts = (message.text or "").split(maxsplit=1)
        duration_text = parts[1].strip() if len(parts) > 1 else ""
        seconds = parse_duration(duration_text)
        if seconds is None:
            await message.answer(
                "مدت نامعتبر است. نمونه: /mute 10m یا /mute 1h30m "
                "(از ۱ دقیقه تا ۳۰ روز)."
            )
            return

        async with _get_moderation_lock(message.chat.id, target.id):
            snapshot_saved = False
            restriction_request_attempted = False
            restriction_applied = False
            try:
                target_member = await message.bot.get_chat_member(
                    message.chat.id, target.id
                )
                if _is_protected_moderation_target(target, actor_id, target_member):
                    await message.answer("امکان بی‌صدا کردن مدیران گروه وجود ندارد.")
                    return
                if getattr(target_member, "status", None) != "member":
                    await message.answer(
                        "این کاربر از قبل محدودیت یا وضعیت عضویت ویژه دارد؛ "
                        "برای حفظ دسترسی‌های اختصاصی او، سکوت جدید انجام نشد."
                    )
                    return
                chat = await message.bot.get_chat(message.chat.id)
                original_permissions = build_unmute_permissions(
                    getattr(chat, "permissions", None)
                )
                if original_permissions is None:
                    await message.answer(
                        "مجوزهای فعلی گروه کامل دریافت نشد؛ برای جلوگیری از تغییر "
                        "ناخواسته دسترسی‌ها، سکوت انجام نشد."
                    )
                    return
                ensure_group(message.chat.id, message.chat.title)
                save_mute_permissions(
                    message.chat.id, target.id, original_permissions
                )
                snapshot_saved = True
                restriction_request_attempted = True
                await message.bot.restrict_chat_member(
                    message.chat.id,
                    target.id,
                    permissions=ChatPermissions(
                        can_send_messages=False,
                        can_send_audios=False,
                        can_send_documents=False,
                        can_send_photos=False,
                        can_send_videos=False,
                        can_send_video_notes=False,
                        can_send_voice_notes=False,
                        can_send_polls=False,
                        can_send_other_messages=False,
                        can_add_web_page_previews=False,
                    ),
                    until_date=datetime.utcnow() + timedelta(seconds=seconds),
                )
                restriction_applied = True
                audit_saved = _safe_log_action(
                    message.chat.id, actor_id, target.id, "mute",
                    "duration_seconds={}".format(seconds),
                )
                await reply_moderation_completion(
                    message,
                    "{} به مدت {} بی‌صدا شد.".format(
                        getattr(target, "full_name", str(target.id)), duration_text
                    ),
                    audit_saved,
                )
            except sqlite3.Error:
                if snapshot_saved and not restriction_applied:
                    try:
                        delete_mute_permissions(message.chat.id, target.id)
                    except sqlite3.Error:
                        logger.exception(
                            "Could not roll back mute snapshot in chat %s user %s",
                            message.chat.id, target.id,
                        )
                logger.exception(
                    "Could not save mute permission snapshot in chat %s",
                    message.chat.id,
                )
                await message.answer(
                    "ثبت امن وضعیت دسترسی کاربر انجام نشد؛ سکوت اعمال نشد."
                )
            except BadRequest as exc:
                if snapshot_saved and not restriction_applied:
                    try:
                        delete_mute_permissions(message.chat.id, target.id)
                    except sqlite3.Error:
                        logger.exception(
                            "Could not remove rejected mute snapshot in chat %s user %s",
                            message.chat.id, target.id,
                        )
                if restriction_request_attempted:
                    logger.info(
                        "Mute request rejected in chat %s for user %s: %s",
                        message.chat.id, target.id, exc,
                    )
                    await message.answer(
                        "درخواست سکوت از طرف تلگرام رد شد. دسترسی Restrict "
                        "members ربات و وضعیت عضو را بررسی کن."
                    )
                else:
                    await message.answer(
                        "بررسی اولیه وضعیت عضو یا مجوزهای گروه از تلگرام ناموفق بود؛ "
                        "هیچ درخواست سکوتی ارسال نشد."
                    )
            except TelegramAPIError as exc:
                if not restriction_request_attempted:
                    logger.warning(
                        "Could not verify mute preconditions in chat %s for user %s: %s",
                        message.chat.id, target.id, exc,
                    )
                    await message.answer(
                        "بررسی اولیه وضعیت عضو یا مجوزهای گروه ناموفق بود؛ "
                        "هیچ درخواست سکوتی ارسال نشد. بعداً دوباره تلاش کن."
                    )
                    return
                logger.warning(
                    "Mute outcome may be unknown in chat %s for user %s; "
                    "keeping permission snapshot: %s",
                    message.chat.id, target.id, exc,
                )
                await message.answer(
                    "پاسخ درخواست سکوت قطعی نبود؛ سابقه دسترسی قبلی حفظ شده است. "
                    "وضعیت عضو را بررسی کن و فقط اگر سکوت اعمال شده بود، "
                    "/unmute را اجرا کن."
                )

    @router.message(Command("ban"))
    @serialize_target_moderation
    async def ban_user(message: Message):
        if not await require_admin(message):
            return
        target = _reply_target(message, "ban")
        if target is None:
            await message.answer("برای مسدودسازی، روی پیام عضو ریپلای کن و /ban بفرست.")
            return
        actor_id = _moderation_actor_id(message)
        if _is_protected_moderation_target(target, actor_id):
            await message.answer("نمی‌توان این کاربر را مسدود کرد.")
            return
        ban_request_attempted = False
        ban_applied = False
        try:
            target_member = await message.bot.get_chat_member(
                message.chat.id, target.id
            )
            if _is_protected_moderation_target(target, actor_id, target_member):
                await message.answer("امکان مسدودسازی مدیران گروه وجود ندارد.")
                return
            if getattr(target_member, "status", None) == "kicked":
                await message.answer("این کاربر از قبل مسدود است.")
                return
            if not _is_active_group_member(target_member):
                await message.answer(
                    "این کاربر در حال حاضر عضو فعال گروه نیست؛ مسدودسازی انجام نشد."
                )
                return
            ban_request_attempted = True
            await message.bot.ban_chat_member(
                message.chat.id, target.id, revoke_messages=False
            )
            ban_applied = True
            audit_saved = _safe_log_action(
                message.chat.id, actor_id, target.id, "ban", "permanent"
            )
            await reply_moderation_completion(
                message,
                "{} از گروه مسدود شد.".format(
                    getattr(target, "full_name", str(target.id))
                ),
                audit_saved,
            )
        except TelegramAPIError as exc:
            if ban_applied:
                logger.warning(
                    "Ban succeeded in chat %s for user %s but follow-up failed: %s",
                    message.chat.id, target.id, exc,
                )
                return
            if not ban_request_attempted:
                await message.answer(
                    "بررسی اولیه وضعیت کاربر ناموفق بود؛ هیچ درخواست مسدودسازی ارسال نشد."
                )
                return
            confirmed = await _verify_ban_state(
                message.bot, message.chat.id, target.id, expected_banned=True
            )
            if confirmed is True:
                audit_saved = _safe_log_action(
                    message.chat.id, actor_id, target.id, "ban",
                    "permanent; confirmed_after_ambiguous_response",
                )
                await reply_moderation_completion(
                    message,
                    "پاسخ اولیه تلگرام قطعی نبود، اما مسدود بودن کاربر با بررسی مجدد تأیید شد.",
                    audit_saved,
                )
            elif confirmed is False:
                await message.answer(
                    "بررسی مجدد نشان داد کاربر مسدود نشده است؛ عملیات کامل نشد."
                )
            else:
                await message.answer(
                    "نتیجه مسدودسازی نامشخص است؛ وضعیت کاربر را در تلگرام دستی بررسی کن و فعلاً دستور را تکرار نکن."
                )

    @router.message(Command("unban"))
    @serialize_target_moderation
    async def unban_user(message: Message):
        if not await require_admin(message):
            return
        target = _reply_target(message, "unban")
        if target is None:
            await message.answer(
                "برای رفع مسدودی، روی پیام قبلی کاربر ریپلای کن و /unban بفرست."
            )
            return
        actor_id = _moderation_actor_id(message)
        if _is_protected_moderation_target(target, actor_id):
            await message.answer("برای این کاربر نمی‌توان رفع مسدودی انجام داد.")
            return
        unban_request_attempted = False
        unban_applied = False
        try:
            target_member = await message.bot.get_chat_member(
                message.chat.id, target.id
            )
            if _is_protected_moderation_target(target, actor_id, target_member):
                await message.answer("این کاربر مدیر گروه است و مسدود نیست.")
                return
            if getattr(target_member, "status", None) != "kicked":
                await message.answer(
                    "این کاربر در حال حاضر مسدود نیست؛ عملیات رفع مسدودی انجام نشد."
                )
                return
            unban_request_attempted = True
            await message.bot.unban_chat_member(
                message.chat.id, target.id, only_if_banned=True
            )
            unban_applied = True
            audit_saved = _safe_log_action(
                message.chat.id, actor_id, target.id, "unban", "only_if_banned"
            )
            await reply_moderation_completion(
                message,
                "مسدودی {} برداشته شد؛ کاربر می‌تواند دوباره با لینک دعوت وارد شود.".format(
                    getattr(target, "full_name", str(target.id))
                ),
                audit_saved,
            )
        except TelegramAPIError as exc:
            if unban_applied:
                logger.warning(
                    "Unban succeeded in chat %s for user %s but follow-up failed: %s",
                    message.chat.id, target.id, exc,
                )
                return
            if not unban_request_attempted:
                await message.answer(
                    "بررسی اولیه وضعیت کاربر ناموفق بود؛ هیچ درخواست رفع مسدودی ارسال نشد."
                )
                return
            confirmed = await _verify_ban_state(
                message.bot, message.chat.id, target.id, expected_banned=False
            )
            if confirmed is True:
                audit_saved = _safe_log_action(
                    message.chat.id, actor_id, target.id, "unban",
                    "only_if_banned; confirmed_after_ambiguous_response",
                )
                await reply_moderation_completion(
                    message,
                    "پاسخ اولیه تلگرام قطعی نبود، اما رفع مسدودی با بررسی مجدد تأیید شد.",
                    audit_saved,
                )
            elif confirmed is False:
                await message.answer(
                    "بررسی مجدد نشان می‌دهد کاربر هنوز مسدود است؛ رفع مسدودی کامل نشده است."
                )
            else:
                await message.answer(
                    "نتیجه رفع مسدودی نامشخص است؛ وضعیت کاربر را در تلگرام دستی بررسی کن و فعلاً دستور را تکرار نکن."
                )

    @router.message(Command("unmute"))
    @serialize_target_moderation
    async def unmute_user(message: Message):
        if not await require_admin(message):
            return
        target = _reply_target(message, "unmute")
        if target is None:
            await message.answer(
                "برای رفع سکوت، روی پیام عضو ریپلای کن و /unmute بفرست."
            )
            return
        actor_id = _moderation_actor_id(message)
        if _is_protected_moderation_target(target, actor_id):
            await message.answer("برای این کاربر نمی‌توان رفع سکوت انجام داد.")
            return

        permissions_restored = False
        unmute_request_attempted = False
        restored_permissions = None
        try:
            target_member = await message.bot.get_chat_member(
                message.chat.id, target.id
            )
            if _is_protected_moderation_target(target, actor_id, target_member):
                await message.answer("این کاربر مدیر گروه است و محدودیت سکوت ندارد.")
                return

            if getattr(target_member, "status", None) == "member":
                try:
                    stale_removed = delete_mute_permissions(
                        message.chat.id, target.id
                    )
                except sqlite3.Error:
                    logger.exception(
                        "Could not clean expired mute snapshot in chat %s for user %s",
                        message.chat.id, target.id,
                    )
                    await message.answer(
                        "این کاربر در حال حاضر محدودیت سکوت ندارد؛ اما پاک‌سازی سابقه قدیمی ناموفق بود."
                    )
                    return
                if stale_removed:
                    audit_saved = _safe_log_action(
                        message.chat.id, actor_id, target.id,
                        "mute_snapshot_expired_cleanup",
                        "member_no_longer_restricted",
                    )
                    await reply_moderation_completion(
                        message,
                        "این کاربر دیگر محدودیت سکوت ندارد؛ سابقه قبلی پاک شد و دسترسی‌هایش تغییر نکرد.",
                        audit_saved,
                    )
                else:
                    await message.answer("این کاربر در حال حاضر محدودیت سکوت ندارد.")
                return

            if not (
                getattr(target_member, "status", None) == "restricted"
                and bool(getattr(target_member, "is_member", False))
            ):
                await message.answer(
                    "این کاربر عضو فعالِ دارای محدودیت گروه نیست؛ رفع سکوت انجام نشد."
                )
                return

            restored_permissions = get_mute_permissions(
                message.chat.id, target.id
            )
            if restored_permissions is None:
                await message.answer(
                    "برای این کاربر سابقه امنِ پیش از سکوت ثبت نشده است؛ برای جلوگیری از حذف محدودیت‌های دیگر، رفع سکوت خودکار انجام نشد."
                )
                return
            try:
                permissions = ChatPermissions(**restored_permissions)
            except (TypeError, ValueError):
                await message.answer(
                    "اطلاعات دسترسی ذخیره‌شده معتبر نیست؛ رفع سکوت انجام نشد."
                )
                return

            unmute_request_attempted = True
            await message.bot.restrict_chat_member(
                message.chat.id, target.id, permissions=permissions
            )
            permissions_restored = True
            delete_mute_permissions(message.chat.id, target.id)
            audit_saved = _safe_log_action(
                message.chat.id, actor_id, target.id, "unmute",
                "restored_pre_mute_permissions",
            )
            await reply_moderation_completion(
                message,
                "محدودیت سکوت {} برداشته شد و دسترسی‌های قبلی او بازگردانده شد.".format(
                    getattr(target, "full_name", str(target.id))
                ),
                audit_saved,
            )
        except sqlite3.Error:
            logger.exception(
                "Could not read or clear mute snapshot in chat %s for user %s",
                message.chat.id, target.id,
            )
            if permissions_restored:
                await reply_moderation_completion(
                    message,
                    "دسترسی‌های قبلی کاربر بازگردانده شد.",
                    warning_text="پاک‌سازی سابقه ذخیره‌شده ناموفق بود؛ دسترسی‌ها بازگردانده شده‌اند و سابقه باید بعداً پاک شود.",
                )
            else:
                await message.answer(
                    "بازیابی امن دسترسی‌ها به‌دلیل خطای پایگاه‌داده انجام نشد."
                )
        except BadRequest as exc:
            logger.info(
                "Unmute request rejected in chat %s for user %s: %s",
                message.chat.id, target.id, exc,
            )
            if not permissions_restored:
                await message.answer(
                    "تلگرام درخواست رفع سکوت را رد کرد؛ دسترسی Restrict members ربات و وضعیت عضو را بررسی کن."
                )
        except TelegramAPIError as exc:
            if permissions_restored:
                logger.warning(
                    "Unmute succeeded in chat %s for user %s but follow-up failed: %s",
                    message.chat.id, target.id, exc,
                )
                return
            if not unmute_request_attempted:
                logger.warning(
                    "Could not verify unmute preconditions in chat %s for user %s: %s",
                    message.chat.id, target.id, exc,
                )
                await message.answer(
                    "بررسی اولیه وضعیت عضو ناموفق بود؛ هیچ درخواست رفع سکوتی ارسال نشد."
                )
                return
            confirmed = await verify_unmute_state(
                message.bot, message.chat.id, target.id, restored_permissions
            )
            if confirmed is True:
                try:
                    delete_mute_permissions(message.chat.id, target.id)
                except sqlite3.Error:
                    logger.exception(
                        "Unmute confirmed but snapshot cleanup failed in chat %s for user %s",
                        message.chat.id, target.id,
                    )
                    await reply_moderation_completion(
                        message,
                        "رفع سکوت و بازگردانی دسترسی‌های قبلی تأیید شد.",
                        warning_text="پاک‌سازی سابقه ذخیره‌شده ناموفق بود؛ دستور /unmute را بعداً دوباره اجرا کن.",
                    )
                    return
                audit_saved = _safe_log_action(
                    message.chat.id, actor_id, target.id, "unmute",
                    "restored_pre_mute_permissions; confirmed_after_ambiguous_response",
                )
                await reply_moderation_completion(
                    message,
                    "پاسخ اولیه تلگرام قطعی نبود، اما بازگردانی دسترسی‌های قبلی با بررسی مجدد تأیید شد.",
                    audit_saved,
                )
            elif confirmed is False:
                await message.answer(
                    "بررسی مجدد نشان می‌دهد دسترسی‌های قبلی هنوز کامل بازنگشته‌اند؛ سابقه امن حفظ شد و رفع سکوت کامل نشده است."
                )
            else:
                await message.answer(
                    "نتیجه رفع سکوت نامشخص است؛ سابقه دسترسی قبلی حفظ شده است. وضعیت عضو را در تلگرام بررسی کن و فعلاً دستور را تکرار نکن."
                )


    @router.message(Command("ban"))
    @serialize_target_moderation
    async def ban_user(message: Message):
        if not await require_admin(message):
            return
        target = _reply_target(message, "ban")
        if target is None:
            await message.answer(
                "برای مسدودسازی، روی پیام عضو ریپلای کن و /ban بفرست."
            )
            return
        actor_id = _moderation_actor_id(message)
        if _is_protected_moderation_target(target, actor_id):
            await message.answer("نمی‌توان این کاربر را مسدود کرد.")
            return
        request_attempted = False
        ban_applied = False
        try:
            target_member = await message.bot.get_chat_member(
                message.chat.id, target.id
            )
            if _is_protected_moderation_target(target, actor_id, target_member):
                await message.answer("امکان مسدودسازی مدیران گروه وجود ندارد.")
                return
            if getattr(target_member, "status", None) == "kicked":
                await message.answer("این کاربر از قبل مسدود است.")
                return
            if not _is_active_group_member(target_member):
                await message.answer(
                    "این کاربر در حال حاضر عضو فعال گروه نیست؛ مسدودسازی انجام نشد."
                )
                return
            request_attempted = True
            await message.bot.ban_chat_member(
                message.chat.id, target.id, revoke_messages=False
            )
            ban_applied = True
            audit_saved = _safe_log_action(
                message.chat.id, actor_id, target.id, "ban", "permanent"
            )
            await reply_moderation_completion(
                message,
                "{} از گروه مسدود شد.".format(
                    getattr(target, "full_name", str(target.id))
                ),
                audit_saved,
            )
        except BadRequest as exc:
            logger.info(
                "Ban request rejected in chat %s for user %s: %s",
                message.chat.id, target.id, exc,
            )
            await message.answer(
                "تلگرام درخواست مسدودسازی را رد کرد؛ وضعیت عضو و دسترسی ربات را بررسی کن."
            )
        except TelegramAPIError as exc:
            if ban_applied:
                logger.warning(
                    "Ban succeeded in chat %s for user %s but follow-up failed: %s",
                    message.chat.id, target.id, exc,
                )
                return
            if not request_attempted:
                logger.warning(
                    "Could not verify ban preconditions in chat %s for user %s: %s",
                    message.chat.id, target.id, exc,
                )
                await message.answer(
                    "بررسی اولیه وضعیت کاربر ناموفق بود؛ هیچ درخواست مسدودسازی ارسال نشد."
                )
                return
            confirmed = await _verify_ban_state(
                message.bot, message.chat.id, target.id, expected_banned=True
            )
            if confirmed is True:
                audit_saved = _safe_log_action(
                    message.chat.id, actor_id, target.id, "ban",
                    "permanent; confirmed_after_ambiguous_response",
                )
                await reply_moderation_completion(
                    message,
                    "پاسخ اولیه تلگرام قطعی نبود، اما مسدود بودن کاربر با بررسی مجدد تأیید شد.",
                    audit_saved,
                )
            elif confirmed is False:
                await message.answer(
                    "بررسی مجدد نشان داد کاربر مسدود نشده است؛ عملیات کامل نشد."
                )
            else:
                await message.answer(
                    "نتیجه مسدودسازی نامشخص است؛ وضعیت کاربر را در تلگرام دستی بررسی کن و فعلاً دستور را تکرار نکن."
                )

    @router.message(Command("unban"))
    @serialize_target_moderation
    async def unban_user(message: Message):
        if not await require_admin(message):
            return
        target = _reply_target(message, "unban")
        if target is None:
            await message.answer(
                "برای رفع مسدودی، روی پیام قبلی کاربر ریپلای کن و /unban بفرست."
            )
            return
        actor_id = _moderation_actor_id(message)
        if _is_protected_moderation_target(target, actor_id):
            await message.answer("برای این کاربر نمی‌توان رفع مسدودی انجام داد.")
            return
        request_attempted = False
        unban_applied = False
        try:
            target_member = await message.bot.get_chat_member(
                message.chat.id, target.id
            )
            if _is_protected_moderation_target(target, actor_id, target_member):
                await message.answer("این کاربر مدیر گروه است و مسدود نیست.")
                return
            if getattr(target_member, "status", None) != "kicked":
                await message.answer(
                    "این کاربر در حال حاضر مسدود نیست؛ عملیات رفع مسدودی انجام نشد."
                )
                return
            request_attempted = True
            await message.bot.unban_chat_member(
                message.chat.id, target.id, only_if_banned=True
            )
            unban_applied = True
            audit_saved = _safe_log_action(
                message.chat.id, actor_id, target.id, "unban", "only_if_banned"
            )
            await reply_moderation_completion(
                message,
                "مسدودی {} برداشته شد؛ کاربر می‌تواند دوباره با لینک دعوت وارد شود.".format(
                    getattr(target, "full_name", str(target.id))
                ),
                audit_saved,
            )
        except BadRequest as exc:
            logger.info(
                "Unban request rejected in chat %s for user %s: %s",
                message.chat.id, target.id, exc,
            )
            await message.answer(
                "تلگرام درخواست رفع مسدودی را رد کرد؛ وضعیت کاربر و دسترسی ربات را بررسی کن."
            )
        except TelegramAPIError as exc:
            if unban_applied:
                logger.warning(
                    "Unban succeeded in chat %s for user %s but follow-up failed: %s",
                    message.chat.id, target.id, exc,
                )
                return
            if not request_attempted:
                logger.warning(
                    "Could not verify unban preconditions in chat %s for user %s: %s",
                    message.chat.id, target.id, exc,
                )
                await message.answer(
                    "بررسی اولیه وضعیت کاربر ناموفق بود؛ هیچ درخواست رفع مسدودی ارسال نشد."
                )
                return
            confirmed = await _verify_ban_state(
                message.bot, message.chat.id, target.id, expected_banned=False
            )
            if confirmed is True:
                audit_saved = _safe_log_action(
                    message.chat.id, actor_id, target.id, "unban",
                    "only_if_banned; confirmed_after_ambiguous_response",
                )
                await reply_moderation_completion(
                    message,
                    "پاسخ اولیه تلگرام قطعی نبود، اما رفع مسدودی با بررسی مجدد تأیید شد.",
                    audit_saved,
                )
            elif confirmed is False:
                await message.answer(
                    "بررسی مجدد نشان می‌دهد کاربر هنوز مسدود است؛ رفع مسدودی کامل نشده است."
                )
            else:
                await message.answer(
                    "نتیجه رفع مسدودی نامشخص است؛ وضعیت کاربر را در تلگرام دستی بررسی کن و فعلاً دستور را تکرار نکن."
                )

    return router
