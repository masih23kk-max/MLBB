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

from app.guard_storage import ensure_group, get_setting

logger = logging.getLogger(__name__)


def get_bot_permission_status(member):
    """Summarize bot role and moderation permissions without aiogram 2 imports."""
    status = getattr(member, "status", "unknown")
    return {
        "is_admin": status in ("creator", "administrator"),
        "can_delete_messages": bool(getattr(member, "can_delete_messages", False)),
        "can_restrict_members": bool(getattr(member, "can_restrict_members", False)),
    }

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

    return router
