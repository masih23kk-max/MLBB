"""Entry point and moderation handlers for MLBB GUARD."""
import asyncio
import functools
import logging
import sqlite3
from datetime import datetime, timedelta

from aiogram import Bot, Dispatcher, executor, types
from aiogram.utils.exceptions import BadRequest, TelegramAPIError

from app.config import ALLOWED_GROUP_IDS, GUARD_BOT_TOKEN, LOG_LEVEL
from app.group_access import AllowedGroupMiddleware, is_allowed_group
from app.database import initialize_database
from app.moderation import build_unmute_permissions, parse_duration
from app.guard_filters import (
    LINK_RE, contains_link, contains_blocked_word, is_advertisement,
    is_forwarded_message,
)
from app.guard_storage import (
    add_warning,
    add_blocked_word,
    remove_blocked_word,
    list_blocked_words,
    get_blocked_words,
    get_moderation_log,
    get_group_stats,
    count_warnings,
    clear_warnings,
    get_warning_history,
    ensure_group,
    get_setting,
    log_action,
    record_message,
    set_setting,
    save_mute_permissions,
    get_mute_permissions,
    delete_mute_permissions,
)

logging.basicConfig(level=getattr(logging, LOG_LEVEL, logging.INFO))
logger = logging.getLogger(__name__)
MEDIA_CONTENT_TYPES = [
    types.ContentType.PHOTO,
    types.ContentType.VIDEO,
    types.ContentType.DOCUMENT,
    types.ContentType.ANIMATION,
    types.ContentType.STICKER,
    types.ContentType.VOICE,
    types.ContentType.AUDIO,
    types.ContentType.VIDEO_NOTE,
]


async def is_group_admin(message):
    if (
        not message.chat
        or not is_allowed_group(message.chat.id)
        or message.chat.type not in ("group", "supergroup")
    ):
        return False

    # Telegram represents an anonymous group administrator with
    # sender_chat equal to the group itself. A channel posting into the group
    # has its own chat ID and must never inherit admin privileges from a
    # compatibility from_user field.
    sender_chat = getattr(message, "sender_chat", None)
    if sender_chat:
        return sender_chat.id == message.chat.id

    if not message.from_user:
        return False
    try:
        member = await message.bot.get_chat_member(message.chat.id, message.from_user.id)
        return member.status in ("creator", "administrator")
    except TelegramAPIError:
        return False


async def require_admin(message):
    if not message.chat or not is_allowed_group(message.chat.id):
        return False
    if not await is_group_admin(message):
        await message.reply("این دستور فقط برای مدیران گروه است.")
        return False
    return True


def get_moderation_actor_id(message):
    """Return the originating sender-chat ID, or the user's ID, for history."""
    # Telegram may attach a compatibility from_user to channel/anonymous posts.
    # sender_chat is the actual origin and must take precedence when present.
    sender_chat = getattr(message, "sender_chat", None)
    if sender_chat:
        return sender_chat.id
    from_user = getattr(message, "from_user", None)
    if from_user:
        return from_user.id
    return None

_moderation_target_locks = {}


def serialize_target_moderation(handler):
    """Serialize mute/unmute/ban/unban for the same group member in this process.

    Telegram moderation calls are external side effects. Without per-target
    serialization, overlapping mute/unmute or ban/unban updates can complete
    out of order and leave Telegram state inconsistent with our stored snapshot.
    The reference count lets unused locks be removed without racing waiters.
    """
    @functools.wraps(handler)
    async def wrapped(message, *args, **kwargs):
        chat = getattr(message, "chat", None)
        reply = getattr(message, "reply_to_message", None)
        target = getattr(reply, "from_user", None) if reply else None
        chat_id = getattr(chat, "id", None)
        user_id = getattr(target, "id", None)
        if chat_id is None or user_id is None:
            return await handler(message, *args, **kwargs)

        key = (chat_id, user_id)
        entry = _moderation_target_locks.get(key)
        if entry is None:
            entry = {"lock": asyncio.Lock(), "users": 0}
            _moderation_target_locks[key] = entry
        entry["users"] += 1
        try:
            async with entry["lock"]:
                return await handler(message, *args, **kwargs)
        finally:
            entry["users"] -= 1
            if entry["users"] == 0 and _moderation_target_locks.get(key) is entry:
                _moderation_target_locks.pop(key, None)

    return wrapped


def get_media_fingerprint(message):
    """Return a stable identity for media without a caption."""
    for attribute in (
        "photo", "video", "document", "animation", "sticker",
        "voice", "audio", "video_note",
    ):
        media = getattr(message, attribute, None)
        if media:
            if isinstance(media, (list, tuple)):
                media = media[-1] if media else None
            if media:
                unique_id = getattr(media, "file_unique_id", None)
                if unique_id:
                    return "[media:{}]".format(unique_id)
    return "[media:{}]".format(getattr(message, "content_type", "unknown"))


def get_normalized_command(message):
    """Return a command name without its slash or optional bot username."""
    command = message.get_command() or ""
    return command.split("@", 1)[0].lstrip("/").lower()


def _truncate_utf16_text(value, max_units):
    """Normalize untrusted text and truncate it within Telegram UTF-16 units."""
    normalized = " ".join(str(value or "").split())
    total_units = sum(2 if ord(character) > 0xFFFF else 1 for character in normalized)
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
    """Format the group's blocked-word list within Telegram's message limit."""
    header = "کلمات ممنوعه:"
    lines = [header]
    used_units = len(header.encode("utf-16-le")) // 2
    notice = "… ادامه فهرست در این پیام نمایش داده نشد."
    notice_units = len(notice.encode("utf-16-le")) // 2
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


def format_warning_history(total, history, max_utf16_units=3500):
    """Format recent warning history within Telegram's message-size ceiling."""
    header = "تعداد کل اخطارها: {}".format(total)
    lines = [header]
    used_units = len(header.encode("utf-16-le")) // 2
    notice = "… ادامه سوابق در این پیام نمایش داده نشد."
    notice_units = len(notice.encode("utf-16-le")) // 2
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


def format_moderation_log(entries, max_utf16_units=3500):
    """Format a bounded moderation log without oversized Telegram replies."""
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





def get_bot_permission_status(member):
    """Summarize the bot's group role and moderation permissions."""
    status = getattr(member, "status", "unknown")
    return {
        "is_admin": status in ("creator", "administrator"),
        "can_delete_messages": bool(getattr(member, "can_delete_messages", False)),
        "can_restrict_members": bool(getattr(member, "can_restrict_members", False)),
    }

def is_protected_moderation_target(target, actor_id=None, member=None):
    """Reject bots, the acting moderator, and group admins as moderation targets."""
    if target is None or bool(getattr(target, "is_bot", False)):
        return True
    target_id = getattr(target, "id", None)
    if target_id is None or (actor_id is not None and target_id == actor_id):
        return True
    if member is not None and getattr(member, "status", None) in (
        "creator", "administrator"
    ):
        return True
    return False


def is_banned_group_member(member):
    """Return whether Telegram reports the user as banned from this group."""
    return member.status == "kicked"


async def verify_ban_state(bot, chat_id, user_id, expected_banned):
    """Best-effort authoritative read after an ambiguous ban/unban API result.

    Returns True/False when Telegram's member lookup succeeds, otherwise None.
    """
    try:
        member = await bot.get_chat_member(chat_id, user_id)
    except TelegramAPIError as exc:
        logger.warning(
            "Could not verify ban state in chat %s for user %s: %s",
            chat_id, user_id, exc,
        )
        return None
    return is_banned_group_member(member) is expected_banned


async def verify_unmute_state(bot, chat_id, user_id, expected_permissions):
    """Verify an ambiguous unmute against Telegram's current member state.

    Returns True when the member is unrestricted or the exact saved permission
    snapshot is present, False when Telegram reports a different state, and
    None when the authoritative lookup itself is unavailable/incomplete.
    """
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


def is_active_group_member(member):
    """Return whether a Telegram chat-member record represents a present member."""
    if member.status == "member":
        return True
    return member.status == "restricted" and bool(
        getattr(member, "is_member", False)
    )


async def is_sender_admin(message):
    # Anonymous administrators and messages sent on behalf of a chat/channel
    # must not be treated as ordinary members by moderation filters.
    sender_chat = getattr(message, "sender_chat", None)
    if sender_chat:
        # Anonymous group administrators send on behalf of the group itself.
        # A different sender_chat may be a channel posting into the group and
        # must not automatically bypass moderation filters.
        return sender_chat.id == message.chat.id
    if not getattr(message, "from_user", None):
        return False
    try:
        member = await message.bot.get_chat_member(message.chat.id, get_moderation_actor_id(message))
        return member.status in ("creator", "administrator")
    except TelegramAPIError as exc:
        # None means UNKNOWN, not "administrator". Moderation handlers must
        # skip destructive actions for unknown identities to avoid deleting
        # an administrator's message during a Telegram API outage.
        logger.warning(
            "Sender role is unknown in chat %s; destructive moderation skipped: %s",
            message.chat.id, exc,
        )
        return None


async def safe_delete(message, action, details=""):
    try:
        await message.delete()
    except (BadRequest, TelegramAPIError) as exc:
        logger.info("Moderation delete failed in chat %s: %s", message.chat.id, exc)
        return False

    # A database/logging outage must not turn a successful deletion into an
    # unhandled update error or cause the moderation handler to retry it.
    actor_id = get_moderation_actor_id(message)
    try:
        safe_log_action(message.chat.id, message.bot.id, actor_id, action, details)
    except sqlite3.Error:
        logger.exception(
            "Message deleted in chat %s but moderation logging failed",
            message.chat.id,
        )
    return True


def safe_log_action(chat_id, actor_id, target_user_id, action, details=""):
    """Log a completed moderation action without breaking the Telegram operation."""
    try:
        log_action(chat_id, actor_id, target_user_id, action, details)
        return True
    except sqlite3.Error:
        logger.exception(
            "Moderation action %s completed but logging failed in chat %s",
            action, chat_id,
        )
        return False


async def reply_moderation_completion(
    message, success_text, audit_saved=True, warning_text=None
):
    """Report the external action truthfully, including audit/reply failures."""
    if warning_text:
        success_text += "\n⚠️ " + warning_text
    elif not audit_saved:
        success_text += (
            "\n⚠️ عملیات انجام شد، اما ثبت گزارش مدیریتی در پایگاه‌داده ناموفق بود."
        )
    try:
        await message.reply(success_text)
        return True
    except TelegramAPIError:
        logger.exception(
            "Moderation action completed in chat %s but confirmation could not be sent",
            message.chat.id,
        )
        return False


def build_dispatcher(bot):
    dispatcher = Dispatcher(bot)
    dispatcher.middleware.setup(AllowedGroupMiddleware())

    @dispatcher.message_handler(commands=["start", "help"])
    async def start_help(message: types.Message):
        await message.answer(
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
            "برای حذف پیام، ربات باید مجوز Delete messages و برای محدودسازی اعضا مجوز Restrict members داشته باشد."
        )

    @dispatcher.message_handler(content_types=types.ContentTypes.NEW_CHAT_MEMBERS)
    async def new_members(message: types.Message):
        if not is_allowed_group(message.chat.id):
            return
        try:
            ensure_group(message.chat.id, message.chat.title)
            if get_setting(message.chat.id, "welcome_enabled", "1") == "1":
                for member in message.new_chat_members:
                    if not member.is_bot:
                        await message.reply("خوش اومدی {}! 🌱".format(member.full_name))

        except sqlite3.Error:
            logger.exception("Could not process welcome event for chat %s", message.chat.id)
    @dispatcher.my_chat_member_handler()
    async def bot_membership_changed(update: types.ChatMemberUpdated):
        try:
            chat = update.chat
            if chat.type not in ("group", "supergroup") or not is_allowed_group(chat.id):
                return
            if update.new_chat_member.status in ("member", "administrator"):
                ensure_group(chat.id, chat.title)
                logger.info("MLBB GUARD is active in its authorized group %s", chat.id)
            elif update.new_chat_member.status in ("left", "kicked"):
                # Keep group settings and moderation history so a later re-add
                # does not silently reset the owner's configuration.
                logger.warning(
                    "MLBB GUARD was removed from its authorized group %s; "
                    "stored settings and history were retained",
                    chat.id,
                )

        except sqlite3.Error:
            logger.exception("Could not initialize group after bot membership update in chat %s", update.chat.id)
    @dispatcher.message_handler(commands=["guard_status"])
    async def guard_status(message: types.Message):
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
            logger.exception("Could not read guard settings for chat %s", message.chat.id)
            await message.reply("خواندن وضعیت محافظت به‌دلیل خطای پایگاه‌داده ممکن نشد.")
            return
        await message.reply(
            "وضعیت MLBB GUARD:\n" +
            "\n".join("{}: {}".format(k, "روشن" if v == "1" else "خاموش")
                       for k, v in values.items())
        )

    @dispatcher.message_handler(commands=[
        "guard_on", "guard_off", "antilink_on", "antilink_off",
        "antispam_on", "antispam_off", "medialock_on", "medialock_off", "wordfilter_on", "wordfilter_off",
        "adfilter_on", "adfilter_off", "forwardlock_on", "forwardlock_off",
        "welcome_on", "welcome_off",
    ])
    async def toggle_settings(message: types.Message):
        if not await require_admin(message):
            return
        try:
            ensure_group(message.chat.id, message.chat.title)
        except sqlite3.Error:
            logger.exception("Could not initialize settings for chat %s", message.chat.id)
            await message.reply("تنظیمات گروه به‌دلیل خطای پایگاه‌داده بارگذاری نشد؛ هیچ تغییری انجام نشد.")
            return
        command = get_normalized_command(message)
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
        key = next(value for prefix, value in prefixes.items()
                   if command.startswith(prefix))
        value = "1" if command.endswith("_on") else "0"
        try:
            set_setting(message.chat.id, key, value)
        except (sqlite3.Error, ValueError):
            logger.exception("Could not save setting %s for chat %s", key, message.chat.id)
            await message.reply("ذخیره تنظیمات انجام نشد؛ وضعیت قبلی بدون تغییر باقی ماند.")
            return
        audit_saved = safe_log_action(
            message.chat.id, get_moderation_actor_id(message), None, command,
            "setting={}".format(value)
        )
        await reply_moderation_completion(
            message,
            "{} {} شد.".format(key, "روشن" if value == "1" else "خاموش"),
            audit_saved,
        )


    @dispatcher.message_handler(commands=["guard_permissions"])
    async def guard_permissions(message: types.Message):
        if not await require_admin(message):
            return
        if message.chat.type not in ("group", "supergroup"):
            await message.reply("این دستور فقط داخل گروه قابل استفاده است.")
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
            await message.reply(
                "بررسی مجوزهای ربات از تلگرام ناموفق بود؛ بعداً دوباره امتحان کن."
            )
            return
        permissions = get_bot_permission_status(bot_member)
        await message.reply(
            "وضعیت دسترسی MLBB GUARD:\n"
            "مدیر گروه: {}\n"
            "حذف پیام: {}\n"
            "محدودسازی اعضا: {}".format(
                "دارد" if permissions["is_admin"] else "ندارد",
                "دارد" if permissions["can_delete_messages"] else "ندارد",
                "دارد" if permissions["can_restrict_members"] else "ندارد",
            )
        )

    @dispatcher.message_handler(commands=["guard_stats"])
    async def guard_stats(message: types.Message):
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
            logger.exception("Could not read guard statistics for chat %s", message.chat.id)
            await message.reply("خواندن آمار گروه به‌دلیل خطای پایگاه‌داده ممکن نشد.")
            return
        await message.reply(
            "آمار ثبت‌شده MLBB GUARD:\n"
            "تعداد عملیات مدیریتی ثبت‌شده: {}\n"
            "تعداد اخطارهای ثبت‌شده: {}\n"
            "تعداد عبارات ممنوعه: {}\n"
            "فیلترهای روشن: {}".format(
                stats["actions"], stats["warnings"], stats["blocked_words"],
                "، ".join(active) if active else "هیچ‌کدام"
            )
        )

    @dispatcher.message_handler(commands=["modlog"])
    async def show_moderation_log(message: types.Message):
        if not await require_admin(message):
            return
        try:
            ensure_group(message.chat.id, message.chat.title)
        except sqlite3.Error:
            logger.exception("Could not initialize moderation log for chat %s", message.chat.id)
            await message.reply("دسترسی به گزارش مدیریتی به‌دلیل خطای پایگاه‌داده ممکن نشد.")
            return
        try:
            limit = int((message.get_args() or "10").strip())
        except ValueError:
            await message.reply("روش استفاده: /modlog 10 (عدد بین 1 تا 20)")
            return
        if limit < 1 or limit > 20:
            await message.reply("تعداد رویدادها باید بین ۱ تا ۲۰ باشد.")
            return
        try:
            entries = get_moderation_log(message.chat.id, limit)
        except sqlite3.Error:
            logger.exception("Could not read moderation log for chat %s", message.chat.id)
            await message.reply("خواندن گزارش مدیریتی انجام نشد؛ دوباره تلاش کن.")
            return
        if not entries:
            await message.reply("هنوز رویداد مدیریتی در این گروه ثبت نشده است.")
            return
        await message.reply(format_moderation_log(entries))

    @dispatcher.message_handler(commands=["warn"])
    async def warn_user(message: types.Message):
        if not await require_admin(message):
            return
        if (not message.reply_to_message or message.reply_to_message.sender_chat
                or not message.reply_to_message.from_user):
            await message.reply("برای اخطار، روی پیام کاربر ریپلای کن و /warn بفرست.")
            return
        target = message.reply_to_message.from_user
        if is_protected_moderation_target(target, get_moderation_actor_id(message)):
            await message.reply("برای این کاربر نمی‌توان اخطار ثبت کرد.")
            return
        try:
            target_member = await message.bot.get_chat_member(message.chat.id, target.id)
        except TelegramAPIError as exc:
            logger.warning(
                "Could not verify warning target role in chat %s for user %s: %s",
                message.chat.id, target.id, exc,
            )
            await message.reply(
                "وضعیت کاربر در گروه بررسی نشد؛ برای جلوگیری از اخطار اشتباهی، "
                "هیچ اخطاری ثبت نشد."
            )
            return
        if is_protected_moderation_target(target, get_moderation_actor_id(message), target_member):
            await message.reply("برای مدیران گروه اخطار ثبت نمی‌شود.")
            return
        if not is_active_group_member(target_member):
            await message.reply("این کاربر در حال حاضر عضو فعال گروه نیست؛ اخطاری ثبت نشد.")
            return
        reason = (message.get_args() or "بدون توضیح").strip()[:500]
        try:
            add_warning(message.chat.id, target.id, get_moderation_actor_id(message), reason)
        except sqlite3.Error:
            logger.exception(
                "Could not save warning in chat %s for user %s",
                message.chat.id, target.id,
            )
            await message.reply(
                "ثبت اخطار به‌دلیل خطای پایگاه‌داده انجام نشد؛ هیچ اخطاری ثبت‌شده اعلام نمی‌شود."
            )
            return
        try:
            total = count_warnings(message.chat.id, target.id)
        except sqlite3.Error:
            logger.exception(
                "Warning saved but count failed in chat %s for user %s",
                message.chat.id, target.id,
            )
            audit_saved = safe_log_action(
                message.chat.id, get_moderation_actor_id(message), target.id,
                "warn", reason
            )
            await reply_moderation_completion(
                message,
                "اخطار ثبت شد، اما شمارش سوابق به‌دلیل خطای پایگاه‌داده ممکن نشد.",
                audit_saved,
            )
            return
        audit_saved = safe_log_action(
            message.chat.id, get_moderation_actor_id(message), target.id,
            "warn", reason
        )
        try:
            limit = int(get_setting(message.chat.id, "warning_limit", "3"))
        except sqlite3.Error:
            logger.exception("Warning saved but warning limit could not be read for chat %s", message.chat.id)
            await reply_moderation_completion(
                message,
                "اخطار ثبت شد و تعداد سوابق {} است؛ اما خواندن سقف اخطار به‌دلیل خطای پایگاه‌داده ممکن نشد.".format(total),
                audit_saved,
            )
            return
        response = "به {} اخطار داده شد. تعداد اخطارها: {}/{}.".format(
            target.full_name, total, limit
        )
        if total >= limit:
            response += "\nبه سقف اخطار رسیده است؛ مدیران می‌توانند با بررسی سوابق، درباره محدودسازی تصمیم بگیرند."
        await reply_moderation_completion(message, response, audit_saved)

    @dispatcher.message_handler(commands=["warnlimit"])
    async def set_warning_limit(message: types.Message):
        if not await require_admin(message):
            return
        try:
            ensure_group(message.chat.id, message.chat.title)
        except sqlite3.Error:
            logger.exception("Could not initialize warning settings for chat %s", message.chat.id)
            await message.reply("تنظیم سقف اخطار به‌دلیل خطای پایگاه‌داده انجام نشد.")
            return
        try:
            limit = int((message.get_args() or "").strip())
        except (TypeError, ValueError):
            await message.reply("روش استفاده: /warnlimit 3 (عدد بین ۲ تا ۱۰)")
            return
        if limit < 2 or limit > 10:
            await message.reply("سقف اخطار باید عددی بین ۲ تا ۱۰ باشد.")
            return
        try:
            set_setting(message.chat.id, "warning_limit", str(limit))
        except (sqlite3.Error, ValueError):
            logger.exception("Could not save warning limit for chat %s", message.chat.id)
            await message.reply("ذخیره سقف اخطار انجام نشد؛ مقدار قبلی حفظ شد.")
            return
        audit_saved = safe_log_action(
            message.chat.id, get_moderation_actor_id(message), None,
            "set_warning_limit", str(limit)
        )
        await reply_moderation_completion(
            message, "سقف اخطار این گروه روی {} تنظیم شد.".format(limit),
            audit_saved,
        )

    @dispatcher.message_handler(commands=["warns", "clearwarns"])
    async def warning_management(message: types.Message):
        if not await require_admin(message):
            return
        if (not message.reply_to_message or message.reply_to_message.sender_chat
                or not message.reply_to_message.from_user):
            await message.reply("این دستور را در پاسخ به پیام کاربر بفرست.")
            return
        target = message.reply_to_message.from_user
        if target.is_bot:
            await message.reply("برای ربات‌ها سابقه اخطار نمایش داده نمی‌شود.")
            return
        command = get_normalized_command(message)
        if command == "clearwarns":
            try:
                removed = clear_warnings(message.chat.id, target.id)
            except sqlite3.Error:
                logger.exception(
                    "Could not clear warnings in chat %s for user %s",
                    message.chat.id, target.id,
                )
                await message.reply("پاک‌کردن سوابق اخطار به‌دلیل خطای پایگاه‌داده انجام نشد.")
                return
            audit_saved = safe_log_action(
                message.chat.id, get_moderation_actor_id(message), target.id,
                "clear_warnings", "removed={}".format(removed)
            )
            await reply_moderation_completion(
                message, "تعداد {} اخطار از سوابق کاربر پاک شد.".format(removed),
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
            await message.reply("خواندن سوابق اخطار به‌دلیل خطای پایگاه‌داده ممکن نشد.")
            return
        if not history:
            await message.reply("این کاربر در این گروه اخطاری ندارد.")
            return
        await message.reply(format_warning_history(total, history))


    @dispatcher.message_handler(commands=["mute"])
    @serialize_target_moderation
    async def mute_user(message: types.Message):
        if not await require_admin(message):
            return
        reply = message.reply_to_message
        if (not reply or getattr(reply, "sender_chat", None)
                or not getattr(reply, "from_user", None)):
            await message.reply("برای سکوت، روی پیام عضو ریپلای کن و مثلاً /mute 10m بفرست.")
            return
        target = reply.from_user
        if is_protected_moderation_target(target, get_moderation_actor_id(message)):
            await message.reply("نمی‌توان این کاربر را بی‌صدا کرد.")
            return
        duration_text = (message.get_args() or "").strip()
        seconds = parse_duration(duration_text)
        if seconds is None:
            await message.reply("مدت نامعتبر است. نمونه: /mute 10m یا /mute 1h30m (از ۱ دقیقه تا ۳۰ روز).")
            return
        snapshot_saved = False
        restriction_request_attempted = False
        restriction_applied = False
        try:
            target_member = await message.bot.get_chat_member(message.chat.id, target.id)
            if is_protected_moderation_target(target, get_moderation_actor_id(message), target_member):
                await message.reply("امکان بی‌صدا کردن مدیران گروه وجود ندارد.")
                return
            if getattr(target_member, "status", None) != "member":
                await message.reply(
                    "این کاربر از قبل محدودیت یا وضعیت عضویت ویژه دارد؛ "
                    "برای حفظ دسترسی‌های اختصاصی او، سکوت جدید انجام نشد."
                )
                return
            # Save the group's effective defaults before applying the mute.
            # Unmute must restore this exact snapshot, not newer defaults that
            # might accidentally grant extra rights or erase custom restrictions.
            chat = await message.bot.get_chat(message.chat.id)
            original_permissions = build_unmute_permissions(chat.permissions)
            if original_permissions is None:
                await message.reply(
                    "مجوزهای فعلی گروه کامل دریافت نشد؛ برای جلوگیری از تغییر ناخواسته دسترسی‌ها، سکوت انجام نشد."
                )
                return
            # A group can already contain the bot when the process is deployed,
            # without a fresh my_chat_member update. Ensure the parent row exists
            # before saving the FK-protected permission snapshot.
            ensure_group(message.chat.id, message.chat.title)
            save_mute_permissions(message.chat.id, target.id, original_permissions)
            snapshot_saved = True
            until = datetime.utcnow() + timedelta(seconds=seconds)
            restriction_request_attempted = True
            await message.bot.restrict_chat_member(
                message.chat.id, target.id,
                permissions=types.ChatPermissions(
                    can_send_messages=False,
                    can_send_media_messages=False,
                    can_send_polls=False,
                    can_send_other_messages=False,
                    can_add_web_page_previews=False,
                ),
                until_date=until,
            )
            restriction_applied = True
            audit_saved = safe_log_action(
                message.chat.id, get_moderation_actor_id(message), target.id,
                "mute", "duration_seconds={}".format(seconds)
            )
            await reply_moderation_completion(
                message,
                "{} به مدت {} بی‌صدا شد.".format(target.full_name, duration_text),
                audit_saved,
            )
        except sqlite3.Error:
            # Never discard a snapshot after Telegram has confirmed the mute.
            # It is the only safe source for restoring the member's prior rights.
            if snapshot_saved and not restriction_applied:
                try:
                    delete_mute_permissions(message.chat.id, target.id)
                except sqlite3.Error:
                    logger.exception("Could not roll back mute snapshot for chat %s user %s", message.chat.id, target.id)
            logger.exception("Could not save mute permission snapshot in chat %s", message.chat.id)
            await message.reply("ثبت امن وضعیت دسترسی کاربر انجام نشد؛ سکوت اعمال نشد.")
        except BadRequest as exc:
            # A Telegram BadRequest is a definitive rejection of the API call.
            if snapshot_saved and not restriction_applied:
                try:
                    delete_mute_permissions(message.chat.id, target.id)
                except sqlite3.Error:
                    logger.exception("Could not remove rejected mute snapshot for chat %s user %s", message.chat.id, target.id)
            if restriction_request_attempted:
                logger.info("Mute request rejected in chat %s for user %s: %s", message.chat.id, target.id, exc)
                await message.reply("درخواست سکوت از طرف تلگرام رد شد. دسترسی Restrict members ربات و وضعیت عضو را بررسی کن.")
            else:
                logger.warning("Mute precondition lookup failed in chat %s for user %s: %s", message.chat.id, target.id, exc)
                await message.reply("بررسی اولیه وضعیت عضو یا مجوزهای گروه از تلگرام ناموفق بود؛ هیچ درخواست سکوتی ارسال نشد.")
        except TelegramAPIError as exc:
            if not restriction_request_attempted:
                # A failure while reading the member/group is not an ambiguous
                # moderation result: no restriction request has been sent.
                logger.warning("Could not verify mute preconditions in chat %s for user %s: %s", message.chat.id, target.id, exc)
                await message.reply("بررسی اولیه وضعیت عضو یا مجوزهای گروه ناموفق بود؛ هیچ درخواست سکوتی ارسال نشد. بعداً دوباره تلاش کن.")
                return
            # Network/server errors can be ambiguous after the restriction
            # request was sent. Keep the snapshot for a safe possible rollback.
            logger.warning("Mute outcome may be unknown in chat %s for user %s; keeping permission snapshot: %s", message.chat.id, target.id, exc)
            await message.reply(
                "پاسخ درخواست سکوت قطعی نبود؛ سابقه دسترسی قبلی حفظ شده است. وضعیت عضو را بررسی کن و فقط اگر سکوت اعمال شده بود، /unmute را اجرا کن."
            )

    @dispatcher.message_handler(commands=["unmute"])
    @serialize_target_moderation
    async def unmute_user(message: types.Message):
        if not await require_admin(message):
            return
        reply = message.reply_to_message
        if (not reply or getattr(reply, "sender_chat", None)
                or not getattr(reply, "from_user", None)):
            await message.reply("برای رفع سکوت، روی پیام عضو ریپلای کن و /unmute بفرست.")
            return
        target = reply.from_user
        if is_protected_moderation_target(target, get_moderation_actor_id(message)):
            await message.reply("برای این کاربر نمی‌توان رفع سکوت انجام داد.")
            return
        permissions_restored = False
        unmute_request_attempted = False
        restored_permissions = None
        try:
            target_member = await message.bot.get_chat_member(message.chat.id, target.id)
            if is_protected_moderation_target(target, get_moderation_actor_id(message), target_member):
                await message.reply("این کاربر مدیر گروه است و محدودیت سکوت ندارد.")
                return
            if getattr(target_member, "status", None) == "member":
                # Telegram may expire a mute automatically. A leftover snapshot
                # must never be applied to a member who is no longer restricted,
                # because group defaults may have changed since that old mute.
                try:
                    stale_snapshot_removed = delete_mute_permissions(
                        message.chat.id, target.id
                    )
                except sqlite3.Error:
                    logger.exception(
                        "Could not clean expired mute snapshot in chat %s for user %s",
                        message.chat.id, target.id,
                    )
                    await message.reply(
                        "این کاربر در حال حاضر محدودیت سکوت ندارد؛ "
                        "اما پاک‌سازی سابقه قدیمی در پایگاه‌داده ناموفق بود."
                    )
                    return
                if stale_snapshot_removed:
                    audit_saved = safe_log_action(
                        message.chat.id, get_moderation_actor_id(message), target.id,
                        "mute_snapshot_expired_cleanup", "member_no_longer_restricted"
                    )
                    await reply_moderation_completion(
                        message,
                        "این کاربر دیگر محدودیت سکوت ندارد؛ سابقه سکوت قبلی پاک شد و دسترسی‌هایش تغییر نکرد.",
                        audit_saved,
                    )
                else:
                    await message.reply("این کاربر در حال حاضر محدودیت سکوت ندارد.")
                return
            if not (
                getattr(target_member, "status", None) == "restricted"
                and bool(getattr(target_member, "is_member", False))
            ):
                await message.reply("این کاربر عضو فعالِ دارای محدودیت گروه نیست؛ رفع سکوت انجام نشد.")
                return
            restored_permissions = get_mute_permissions(message.chat.id, target.id)
            if restored_permissions is None:
                await message.reply(
                    "برای این کاربر سابقه امنِ پیش از سکوت ثبت نشده است؛ "
                    "برای جلوگیری از حذف محدودیت‌های دیگر، رفع سکوت خودکار انجام نشد."
                )
                return
            try:
                permissions = types.ChatPermissions(**restored_permissions)
            except (TypeError, ValueError):
                await message.reply("اطلاعات دسترسی ذخیره‌شده معتبر نیست؛ رفع سکوت انجام نشد.")
                return
            unmute_request_attempted = True
            await message.bot.restrict_chat_member(
                message.chat.id, target.id, permissions=permissions,
            )
            permissions_restored = True
            delete_mute_permissions(message.chat.id, target.id)
            audit_saved = safe_log_action(
                message.chat.id, get_moderation_actor_id(message), target.id,
                "unmute", "restored_pre_mute_permissions"
            )
            await reply_moderation_completion(
                message,
                "محدودیت سکوت {} برداشته شد و دسترسی‌های قبلی او بازگردانده شد.".format(target.full_name),
                audit_saved,
            )
        except sqlite3.Error:
            logger.exception("Could not read or clear mute snapshot in chat %s for user %s", message.chat.id, target.id)
            if permissions_restored:
                await reply_moderation_completion(
                    message,
                    "دسترسی‌های قبلی کاربر بازگردانده شد.",
                    warning_text="پاک‌سازی سابقه ذخیره‌شده در پایگاه‌داده ناموفق بود. دسترسی‌ها بازگردانده شده‌اند؛ دستور /unmute را بعداً دوباره اجرا کن تا سابقه پاک شود.",
                )
            else:
                await message.reply("بازیابی امن دسترسی‌ها به‌دلیل خطای پایگاه‌داده انجام نشد.")
        except BadRequest as exc:
            logger.info("Unmute request rejected in chat %s for user %s: %s", message.chat.id, target.id, exc)
            if permissions_restored:
                logger.warning("Unmute succeeded in chat %s for user %s but a follow-up Telegram request failed", message.chat.id, target.id)
                return
            await message.reply("تلگرام درخواست رفع سکوت را رد کرد؛ دسترسی Restrict members ربات و وضعیت عضو را بررسی کن.")
        except TelegramAPIError as exc:
            if permissions_restored:
                logger.warning("Unmute succeeded in chat %s for user %s but confirmation handling failed: %s", message.chat.id, target.id, exc)
                return
            if not unmute_request_attempted:
                logger.warning("Could not verify unmute preconditions in chat %s for user %s: %s", message.chat.id, target.id, exc)
                await message.reply("بررسی اولیه وضعیت عضو ناموفق بود؛ هیچ درخواست رفع سکوتی ارسال نشد. بعداً دوباره تلاش کن.")
                return
            # A timeout may happen after Telegram applied the restored
            # permissions. Verify the actual member state before reporting.
            confirmed = await verify_unmute_state(
                message.bot, message.chat.id, target.id, restored_permissions
            )
            if confirmed is True:
                try:
                    delete_mute_permissions(message.chat.id, target.id)
                except sqlite3.Error:
                    logger.exception(
                        "Unmute was confirmed but snapshot cleanup failed in chat %s for user %s",
                        message.chat.id, target.id,
                    )
                    await reply_moderation_completion(
                        message,
                        "رفع سکوت و بازگردانی دسترسی‌های قبلی تأیید شد.",
                        warning_text="پاک‌سازی سابقه ذخیره‌شده ناموفق بود؛ دستور /unmute را بعداً دوباره اجرا کن.",
                    )
                    return
                audit_saved = safe_log_action(
                    message.chat.id, get_moderation_actor_id(message), target.id,
                    "unmute", "restored_pre_mute_permissions; confirmed_after_ambiguous_response"
                )
                await reply_moderation_completion(
                    message,
                    "پاسخ اولیه تلگرام قطعی نبود، اما بازگردانی دسترسی‌های قبلی با بررسی مجدد تأیید شد.",
                    audit_saved,
                )
            elif confirmed is False:
                await message.reply("بررسی مجدد نشان می‌دهد دسترسی‌های قبلی هنوز کامل بازنگشته‌اند؛ سابقه امن حفظ شد و رفع سکوت کامل نشده است.")
            else:
                logger.warning("Unmute outcome remains unknown in chat %s for user %s: %s", message.chat.id, target.id, exc)
                await message.reply("نتیجه رفع سکوت نامشخص است؛ سابقه دسترسی قبلی حفظ شده است. وضعیت عضو را در تلگرام بررسی کن و فعلاً دستور را پشت‌سرهم تکرار نکن.")


    @dispatcher.message_handler(commands=["ban"])
    @serialize_target_moderation
    async def ban_user(message: types.Message):
        if not await require_admin(message):
            return
        if (not message.reply_to_message or message.reply_to_message.sender_chat
                or not message.reply_to_message.from_user):
            await message.reply("برای مسدودسازی، روی پیام عضو ریپلای کن و /ban بفرست.")
            return
        target = message.reply_to_message.from_user
        if is_protected_moderation_target(target, get_moderation_actor_id(message)):
            await message.reply("نمی‌توان این کاربر را مسدود کرد.")
            return
        ban_request_attempted = False
        ban_applied = False
        try:
            target_member = await message.bot.get_chat_member(message.chat.id, target.id)
            if is_protected_moderation_target(target, get_moderation_actor_id(message), target_member):
                await message.reply("امکان مسدودسازی مدیران گروه وجود ندارد.")
                return
            if target_member.status == "kicked":
                await message.reply("این کاربر از قبل مسدود است.")
                return
            if not is_active_group_member(target_member):
                await message.reply("این کاربر در حال حاضر عضو فعال گروه نیست؛ مسدودسازی انجام نشد.")
                return
            ban_request_attempted = True
            await message.bot.ban_chat_member(
                message.chat.id, target.id, revoke_messages=False
            )
            ban_applied = True
            audit_saved = safe_log_action(
                message.chat.id, get_moderation_actor_id(message), target.id,
                "ban", "permanent"
            )
            await reply_moderation_completion(
                message, "{} از گروه مسدود شد.".format(target.full_name), audit_saved
            )
        except BadRequest as exc:
            if ban_applied:
                logger.warning("Ban succeeded in chat %s for user %s but confirmation failed: %s", message.chat.id, target.id, exc)
                return
            logger.info("Ban precondition/API request failed in chat %s for user %s: %s", message.chat.id, target.id, exc)
            if ban_request_attempted:
                await message.reply("تلگرام درخواست مسدودسازی را رد کرد؛ وضعیت عضو و دسترسی Restrict members را بررسی کن.")
            else:
                await message.reply("وضعیت عضویت کاربر از تلگرام دریافت نشد؛ هیچ درخواست مسدودسازی ارسال نشد.")
        except TelegramAPIError as exc:
            if ban_applied:
                logger.warning("Ban succeeded in chat %s for user %s but confirmation failed: %s", message.chat.id, target.id, exc)
                return
            if not ban_request_attempted:
                logger.warning("Could not verify ban preconditions in chat %s for user %s: %s", message.chat.id, target.id, exc)
                await message.reply("بررسی اولیه وضعیت کاربر ناموفق بود؛ هیچ درخواست مسدودسازی ارسال نشد. بعداً دوباره تلاش کن.")
                return
            # A timeout/server error may arrive after Telegram applied the ban.
            confirmed = await verify_ban_state(
                message.bot, message.chat.id, target.id, expected_banned=True
            )
            if confirmed is True:
                audit_saved = safe_log_action(
                    message.chat.id, get_moderation_actor_id(message), target.id,
                    "ban", "permanent; confirmed_after_ambiguous_response",
                )
                await reply_moderation_completion(
                    message,
                    "پاسخ اولیه تلگرام قطع شد، اما مسدود بودن کاربر با بررسی مجدد تأیید شد.",
                    audit_saved,
                )
            elif confirmed is False:
                await message.reply("پس از خطای تلگرام، بررسی مجدد نشان داد کاربر مسدود نشده است؛ عملیات را دوباره بررسی کن.")
            else:
                logger.warning("Ban outcome remains unknown in chat %s for user %s: %s", message.chat.id, target.id, exc)
                await message.reply("نتیجه مسدودسازی نامشخص است؛ وضعیت کاربر را در تلگرام دستی بررسی کن و فعلاً دستور را پشت‌سرهم تکرار نکن.")

    @dispatcher.message_handler(commands=["unban"])
    @serialize_target_moderation
    async def unban_user(message: types.Message):
        if not await require_admin(message):
            return
        if (not message.reply_to_message or message.reply_to_message.sender_chat
                or not message.reply_to_message.from_user):
            await message.reply("برای رفع مسدودی، روی پیام قبلی کاربر ریپلای کن و /unban بفرست.")
            return
        target = message.reply_to_message.from_user
        if is_protected_moderation_target(target, get_moderation_actor_id(message)):
            await message.reply("برای این کاربر نمی‌توان رفع مسدودی انجام داد.")
            return
        unban_request_attempted = False
        unban_applied = False
        try:
            target_member = await message.bot.get_chat_member(message.chat.id, target.id)
            if is_protected_moderation_target(target, get_moderation_actor_id(message), target_member):
                await message.reply("این کاربر مدیر گروه است و مسدود نیست.")
                return
            if not is_banned_group_member(target_member):
                await message.reply("این کاربر در حال حاضر مسدود نیست؛ عملیات رفع مسدودی انجام نشد.")
                return
            unban_request_attempted = True
            await message.bot.unban_chat_member(
                message.chat.id, target.id, only_if_banned=True
            )
            unban_applied = True
            audit_saved = safe_log_action(
                message.chat.id, get_moderation_actor_id(message), target.id,
                "unban", "only_if_banned"
            )
            await reply_moderation_completion(
                message,
                "مسدودی {} برداشته شد؛ کاربر می‌تواند دوباره با لینک دعوت وارد شود.".format(target.full_name),
                audit_saved,
            )
        except BadRequest as exc:
            if unban_applied:
                logger.warning("Unban succeeded in chat %s for user %s but confirmation failed: %s", message.chat.id, target.id, exc)
                return
            logger.info("Unban precondition/API request failed in chat %s for user %s: %s", message.chat.id, target.id, exc)
            if unban_request_attempted:
                await message.reply("تلگرام درخواست رفع مسدودی را رد کرد؛ وضعیت عضو و دسترسی Restrict members را بررسی کن.")
            else:
                await message.reply("وضعیت عضویت کاربر از تلگرام دریافت نشد؛ هیچ درخواست رفع مسدودی ارسال نشد.")
        except TelegramAPIError as exc:
            if unban_applied:
                logger.warning("Unban succeeded in chat %s for user %s but confirmation failed: %s", message.chat.id, target.id, exc)
                return
            if not unban_request_attempted:
                logger.warning("Could not verify unban preconditions in chat %s for user %s: %s", message.chat.id, target.id, exc)
                await message.reply("بررسی اولیه وضعیت کاربر ناموفق بود؛ هیچ درخواست رفع مسدودی ارسال نشد. بعداً دوباره تلاش کن.")
                return
            # Confirm the postcondition instead of assuming a failed response
            # means Telegram left the ban in place.
            confirmed = await verify_ban_state(
                message.bot, message.chat.id, target.id, expected_banned=False
            )
            if confirmed is True:
                audit_saved = safe_log_action(
                    message.chat.id, get_moderation_actor_id(message), target.id,
                    "unban", "only_if_banned; confirmed_after_ambiguous_response",
                )
                await reply_moderation_completion(
                    message,
                    "پاسخ اولیه تلگرام قطع شد، اما رفع مسدودی با بررسی مجدد تأیید شد.",
                    audit_saved,
                )
            elif confirmed is False:
                await message.reply("بررسی مجدد نشان می‌دهد کاربر هنوز مسدود است؛ رفع مسدودی کامل نشده است.")
            else:
                logger.warning("Unban outcome remains unknown in chat %s for user %s: %s", message.chat.id, target.id, exc)
                await message.reply("نتیجه رفع مسدودی نامشخص است؛ وضعیت کاربر را در تلگرام دستی بررسی کن و فعلاً دستور را پشت‌سرهم تکرار نکن.")


    @dispatcher.message_handler(commands=["addword", "delword", "words"])
    async def manage_blocked_words(message: types.Message):
        if not await require_admin(message):
            return
        try:
            ensure_group(message.chat.id, message.chat.title)
        except sqlite3.Error:
            logger.exception("Could not initialize blocked-word storage for chat %s", message.chat.id)
            await message.reply("دسترسی به فهرست کلمات ممنوعه به‌دلیل خطای پایگاه‌داده ممکن نشد.")
            return
        command = get_normalized_command(message)
        if command == "words":
            try:
                words = list_blocked_words(message.chat.id, limit=1000)
            except sqlite3.Error:
                logger.exception("Could not read blocked words for chat %s", message.chat.id)
                await message.reply("خواندن فهرست کلمات ممنوعه انجام نشد؛ دوباره تلاش کن.")
                return
            if not words:
                await message.reply("فهرست کلمات ممنوعه این گروه خالی است.")
            else:
                await message.reply(format_blocked_words(words))
            return
        word = (message.get_args() or "").strip()
        if not word or len(word) > 60:
            await message.reply("یک کلمه یا عبارت تا ۶۰ نویسه وارد کن. نمونه: /addword کلمه")
            return
        if command == "addword":
            try:
                added = add_blocked_word(message.chat.id, word, get_moderation_actor_id(message))
            except sqlite3.Error:
                logger.exception("Could not add blocked word for chat %s", message.chat.id)
                await message.reply("افزودن عبارت انجام نشد؛ پایگاه‌داده خطا داد.")
                return
            if added:
                audit_saved = safe_log_action(
                    message.chat.id, get_moderation_actor_id(message), None,
                    "add_blocked_word", word
                )
                await reply_moderation_completion(
                    message, "این عبارت به فهرست ممنوعه اضافه شد.", audit_saved
                )
            else:
                await message.reply("این عبارت قبلاً ثبت شده یا معتبر نیست.")
        else:
            try:
                removed = remove_blocked_word(message.chat.id, word)
            except sqlite3.Error:
                logger.exception("Could not remove blocked word for chat %s", message.chat.id)
                await message.reply("حذف عبارت انجام نشد؛ پایگاه‌داده خطا داد.")
                return
            if removed:
                audit_saved = safe_log_action(
                    message.chat.id, get_moderation_actor_id(message), None,
                    "remove_blocked_word", word
                )
                await reply_moderation_completion(
                    message, "عبارت از فهرست ممنوعه حذف شد.", audit_saved
                )
            else:
                await message.reply("این عبارت در فهرست ممنوعه نبود.")

    @dispatcher.message_handler(content_types=types.ContentTypes.TEXT)
    async def moderate_text(message: types.Message):
        if not is_allowed_group(message.chat.id):
            return
        try:
            if message.chat.type not in ("group", "supergroup") or not (message.from_user or message.sender_chat):
                return
            ensure_group(message.chat.id, message.chat.title)
            if get_setting(message.chat.id, "guard_enabled", "1") != "1":
                return
            if await is_sender_admin(message) is not False:
                return
            text_value = message.text or ""
            if get_setting(message.chat.id, "forwardlock_enabled", "0") == "1" and is_forwarded_message(message):
                await safe_delete(message, "delete_forwarded", "forward lock enabled")
                return
            if get_setting(message.chat.id, "wordfilter_enabled", "0") == "1":
                matched_word = contains_blocked_word(text_value, get_blocked_words(message.chat.id))
                if matched_word:
                    await safe_delete(message, "delete_blocked_word", "matched={}".format(matched_word))
                    return
            if get_setting(message.chat.id, "adfilter_enabled", "0") == "1" and is_advertisement(text_value, message.entities):
                await safe_delete(message, "delete_advertisement", "promotional link detected")
                return
            if get_setting(message.chat.id, "antilink_enabled", "0") == "1" and contains_link(text_value, message.entities):
                await safe_delete(message, "delete_link", "link detected")
                return
            if get_setting(message.chat.id, "antispam_enabled", "0") == "1":
                actor_id = get_moderation_actor_id(message)
                result = record_message(message.chat.id, actor_id, text_value)
                if result:
                    await safe_delete(message, "delete_" + result, result)

        except sqlite3.Error:
            logger.exception("Database error while moderating text in chat %s", message.chat.id)
    @dispatcher.message_handler(content_types=MEDIA_CONTENT_TYPES)
    async def moderate_media(message: types.Message):
        if not is_allowed_group(message.chat.id):
            return
        try:
            if message.chat.type not in ("group", "supergroup") or not (message.from_user or message.sender_chat):
                return
            ensure_group(message.chat.id, message.chat.title)
            if get_setting(message.chat.id, "guard_enabled", "1") != "1":
                return
            forward_lock = get_setting(message.chat.id, "forwardlock_enabled", "0") == "1"
            media_lock = get_setting(message.chat.id, "medialock_enabled", "0") == "1"
            caption = message.caption or ""
            antispam_enabled = get_setting(
                message.chat.id, "antispam_enabled", "0"
            ) == "1"
            caption_filters = caption and any(
                get_setting(message.chat.id, key, "0") == "1"
                for key in (
                    "wordfilter_enabled", "adfilter_enabled",
                    "antilink_enabled", "antispam_enabled",
                )
            )
            # Anti-spam also covers media messages without captions.
            if not forward_lock and not media_lock and not caption_filters and not antispam_enabled:
                return
            # Group administrators are exempt from every moderation filter,
            # including caption checks and the forwarded-message lock.
            if await is_sender_admin(message) is not False:
                return
            if forward_lock and is_forwarded_message(message):
                await safe_delete(message, "delete_forwarded", "forward lock enabled")
                return

            # Captions on photos, videos and documents receive the same
            # text-based checks as ordinary group messages.
            if caption:
                if get_setting(message.chat.id, "wordfilter_enabled", "0") == "1":
                    matched_word = contains_blocked_word(
                        caption, get_blocked_words(message.chat.id)
                    )
                    if matched_word:
                        await safe_delete(
                            message, "delete_blocked_word",
                            "caption matched={}".format(matched_word),
                        )
                        return
                if (
                    get_setting(message.chat.id, "adfilter_enabled", "0") == "1"
                    and is_advertisement(caption, message.caption_entities)
                ):
                    await safe_delete(
                        message, "delete_advertisement",
                        "promotional link detected in caption",
                    )
                    return
                if (
                    get_setting(message.chat.id, "antilink_enabled", "0") == "1"
                    and contains_link(caption, message.caption_entities)
                ):
                    await safe_delete(
                        message, "delete_link", "link detected in media caption"
                    )
                    return
                if antispam_enabled:
                    actor_id = get_moderation_actor_id(message)
                    # Include the media identity so equal captions on different
                    # photos/files are not mistaken for duplicate messages.
                    fingerprint = "{} {}".format(
                        get_media_fingerprint(message), caption
                    )
                    result = record_message(message.chat.id, actor_id, fingerprint)
                    if result:
                        await safe_delete(message, "delete_" + result, result)
                        return
            elif antispam_enabled:
                # Use a stable marker so repeated uncaptained media is detected.
                actor_id = get_moderation_actor_id(message)
                result = record_message(message.chat.id, actor_id, get_media_fingerprint(message))
                if result:
                    await safe_delete(message, "delete_" + result, result)
                    return

            if media_lock:
                await safe_delete(message, "delete_media", "media lock enabled")

        except sqlite3.Error:
            logger.exception("Database error while moderating media in chat %s", message.chat.id)
    return dispatcher


def main():
    if not GUARD_BOT_TOKEN:
        raise SystemExit("GUARD_BOT_TOKEN is missing. Configure it in your local .env file.")
    if not ALLOWED_GROUP_IDS:
        raise SystemExit("ALLOWED_GROUP_IDS is missing. Set one or more authorized group IDs in .env.")
    initialize_database()
    bot = Bot(token=GUARD_BOT_TOKEN)
    dispatcher = build_dispatcher(bot)
    executor.start_polling(
        dispatcher,
        skip_updates=True,
        allowed_updates=["message", "my_chat_member"],
    )


if __name__ == "__main__":
    main()
