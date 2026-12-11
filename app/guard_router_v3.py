"""First isolated aiogram 3 GUARD router.

This router is not yet attached to the production aiogram 2 entry point.
It provides a safe, testable first handler migration without changing runtime
behavior until the complete GUARD router is ready to be switched over.
"""
from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message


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


def create_guard_router():
    """Create the aiogram 3 GUARD router with the migrated help handler."""
    router = Router(name="mlbb_guard")

    @router.message(Command("start", "help"))
    async def start_help(message: Message):
        await message.answer(GUARD_HELP_TEXT)

    return router
