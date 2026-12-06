"""Entry point and moderation handlers for MLBB GUARD."""
import logging
import re

from aiogram import Bot, Dispatcher, executor, types
from aiogram.utils.exceptions import BadRequest, TelegramAPIError

from app.config import GUARD_BOT_TOKEN, LOG_LEVEL
from app.database import initialize_database
from app.guard_storage import (
    add_warning,
    count_warnings,
    ensure_group,
    get_setting,
    log_action,
    set_setting,
)

logging.basicConfig(level=getattr(logging, LOG_LEVEL, logging.INFO))
logger = logging.getLogger(__name__)
LINK_RE = re.compile(r"(https?://|www\\.|t\\.me/|telegram\\.me/)", re.IGNORECASE)


async def is_group_admin(message):
    if not message.chat or message.chat.type not in ("group", "supergroup"):
        return False
    try:
        member = await message.bot.get_chat_member(message.chat.id, message.from_user.id)
        return member.status in ("creator", "administrator")
    except TelegramAPIError:
        return False


async def require_admin(message):
    if not await is_group_admin(message):
        await message.reply("این دستور فقط برای مدیران گروه است.")
        return False
    return True


def build_dispatcher(bot):
    dispatcher = Dispatcher(bot)

    @dispatcher.message_handler(commands=["start", "help"])
    async def start_help(message: types.Message):
        await message.answer(
            "سلام! من MLBB GUARD هستم.\n\n"
            "دستورهای مدیران در گروه:\n"
            "/guard_status - وضعیت محافظت\n"
            "/guard_on و /guard_off - روشن/خاموش کردن محافظت\n"
            "/antilink_on و /antilink_off - کنترل لینک‌ها\n"
            "/warn - اخطار به کاربر (در پاسخ به پیام او)\n\n"
            "برای حذف پیام‌های لینک‌دار، ربات باید مدیر گروه و دارای دسترسی حذف پیام باشد."
        )

    @dispatcher.message_handler(content_types=types.ContentTypes.NEW_CHAT_MEMBERS)
    async def new_members(message: types.Message):
        ensure_group(message.chat.id, message.chat.title)
        if get_setting(message.chat.id, "welcome_enabled", "1") == "1":
            for member in message.new_chat_members:
                if member.id != bot.id:
                    await message.reply("خوش اومدی {}! 🌱".format(member.full_name))

    @dispatcher.my_chat_member_handler()
    async def bot_membership_changed(update: types.ChatMemberUpdated):
        chat = update.chat
        if chat.type not in ("group", "supergroup"):
            return
        if update.new_chat_member.status in ("member", "administrator"):
            ensure_group(chat.id, chat.title)

    @dispatcher.message_handler(commands=["guard_status"])
    async def guard_status(message: types.Message):
        if not await require_admin(message):
            return
        ensure_group(message.chat.id, message.chat.title)
        guard = get_setting(message.chat.id, "guard_enabled", "1")
        links = get_setting(message.chat.id, "antilink_enabled", "0")
        welcome = get_setting(message.chat.id, "welcome_enabled", "1")
        await message.reply(
            "وضعیت MLBB GUARD برای این گروه:\n"
            "محافظت: {}\nضدلینک: {}\nخوشامدگویی: {}".format(
                "روشن" if guard == "1" else "خاموش",
                "روشن" if links == "1" else "خاموش",
                "روشن" if welcome == "1" else "خاموش",
            )
        )

    @dispatcher.message_handler(commands=["guard_on", "guard_off", "antilink_on", "antilink_off"])
    async def toggle_settings(message: types.Message):
        if not await require_admin(message):
            return
        ensure_group(message.chat.id, message.chat.title)
        command = message.get_command().lower()
        if command.startswith("guard_"):
            key = "guard_enabled"
        else:
            key = "antilink_enabled"
        value = "1" if command.endswith("_on") else "0"
        set_setting(message.chat.id, key, value)
        log_action(message.chat.id, message.from_user.id, None, command, "setting={}".format(value))
        await message.reply("تنظیم {} با موفقیت {} شد.".format(
            "محافظت" if key == "guard_enabled" else "ضدلینک",
            "روشن" if value == "1" else "خاموش",
        ))

    @dispatcher.message_handler(commands=["warn"], commands_prefix="/")
    async def warn_user(message: types.Message):
        if not await require_admin(message):
            return
        if not message.reply_to_message or not message.reply_to_message.from_user:
            await message.reply("برای اخطار، روی پیام کاربر ریپلای کن و /warn بفرست.")
            return
        target = message.reply_to_message.from_user
        if target.is_bot or target.id == message.from_user.id:
            await message.reply("برای این کاربر نمی‌توان اخطار ثبت کرد.")
            return
        reason = (message.get_args() or "بدون توضیح").strip()[:500]
        add_warning(message.chat.id, target.id, message.from_user.id, reason)
        total = count_warnings(message.chat.id, target.id)
        log_action(message.chat.id, message.from_user.id, target.id, "warn", reason)
        await message.reply("به {} اخطار داده شد. تعداد اخطارها در این گروه: {}".format(
            target.full_name, total
        ))

    @dispatcher.message_handler(content_types=types.ContentTypes.TEXT)
    async def moderate_text(message: types.Message):
        if message.chat.type not in ("group", "supergroup") or not message.from_user:
            return
        ensure_group(message.chat.id, message.chat.title)
        if get_setting(message.chat.id, "guard_enabled", "1") != "1":
            return
        if get_setting(message.chat.id, "antilink_enabled", "0") != "1":
            return
        if not LINK_RE.search(message.text or ""):
            return
        try:
            member = await bot.get_chat_member(message.chat.id, message.from_user.id)
            if member.status in ("creator", "administrator"):
                return
            await message.delete()
            log_action(message.chat.id, bot.id, message.from_user.id, "delete_link", "link detected")
        except BadRequest as exc:
            logger.info("Could not delete a link message in chat %s: %s", message.chat.id, exc)
        except TelegramAPIError as exc:
            logger.warning("Telegram API error while moderating chat %s: %s", message.chat.id, exc)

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
