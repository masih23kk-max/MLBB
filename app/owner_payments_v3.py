"""Private owner inbox for reviewing customer payment receipts (aiogram 3)."""
import logging
from datetime import datetime, timedelta, timezone
from io import BytesIO

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import BufferedInputFile, Message

from app.config import OWNER_TELEGRAM_ID
from app.order_management import (
    OrderError, list_pending_payments, review_payment,
)

logger = logging.getLogger(__name__)


def create_owner_payments_router():
    router = Router(name="owner_payments")

    def is_owner_private(message):
        return (
            OWNER_TELEGRAM_ID is not None
            and getattr(message.chat, "type", None) == "private"
            and getattr(getattr(message, "from_user", None), "id", None) == OWNER_TELEGRAM_ID
        )

    @router.message(Command("payments"), F.chat.type == "private")
    async def pending_payments(message: Message):
        if not is_owner_private(message):
            return
        try:
            items = list_pending_payments(message.from_user.id)
        except Exception:
            logger.exception("Could not load owner payment queue")
            await message.answer("خواندن صف پرداخت‌ها ممکن نشد؛ دوباره تلاش کن.")
            return
        if not items:
            await message.answer("در حال حاضر رسید پرداختِ منتظر بررسی وجود ندارد.")
            return
        await message.answer("رسیدهای منتظر بررسی: {}".format(len(items)))
        for item in items:
            services = " + ".join(item["services"]).upper()
            caption = (
                "سفارش #{order_id}\nمشتری: {customer_id}\nگروه: {chat_id}\n"
                "سرویس: {services}\nپلن: {plan_code}\nمبلغ: {amount} {currency}\n"
                "یادداشت: {note}\n\n"
                "تأیید: /approve {order_id} 30\nرد: /reject {order_id}"
            ).format(
                order_id=item["order_id"], customer_id=item["customer_id"],
                chat_id=item["chat_id"], services=services,
                plan_code=item["plan_code"], amount=item["amount_minor"],
                currency=item["currency"], note=item.get("customer_note") or "—",
            )
            try:
                remote_file = await message.bot.get_file(item["receipt_file_id"])
                buffer = BytesIO()
                await message.bot.download_file(remote_file.file_path, destination=buffer)
                receipt = BufferedInputFile(
                    buffer.getvalue(), filename="payment-receipt-{}.bin".format(item["order_id"])
                )
                await message.answer_document(receipt, caption=caption)
            except Exception:
                logger.exception("Could not deliver receipt for order %s", item["order_id"])
                await message.answer(
                    caption + "\n\n⚠️ دریافت فایل رسید از تلگرام ناموفق بود؛ "
                    "شناسه فایل: " + item["receipt_file_id"]
                )

    @router.message(Command("approve"), F.chat.type == "private")
    async def approve_payment(message: Message):
        if not is_owner_private(message):
            return
        parts = (message.text or "").split()
        if len(parts) != 3 or not parts[1].isdigit() or not parts[2].isdigit():
            await message.answer("قالب صحیح: /approve شماره_سفارش تعداد_روز (مثلاً /approve 12 30)")
            return
        order_id, days = int(parts[1]), int(parts[2])
        if not 1 <= days <= 3650:
            await message.answer("مدت اشتراک باید بین ۱ تا ۳۶۵۰ روز باشد.")
            return
        try:
            result = review_payment(
                order_id, message.from_user.id, True,
                datetime.now(timezone.utc) + timedelta(days=days),
            )
        except (OrderError, ValueError, PermissionError) as exc:
            await message.answer("تأیید انجام نشد: {}".format(exc))
            return
        except Exception:
            logger.exception("Owner approval failed for order %s", order_id)
            await message.answer("تأیید سفارش به‌دلیل خطای داخلی انجام نشد.")
            return
        await message.answer(
            "پرداخت سفارش #{order_id} تأیید شد.\nگروه: {chat_id}\nسرویس‌ها: {services}\n"
            "اعتبار: {days} روز\nربات‌ها هنوز غیرفعال‌اند و باید در گروه با فرمان مالک فعال شوند."
            .format(
                order_id=result["order_id"], chat_id=result["chat_id"],
                services=" + ".join(result["services"]).upper(), days=days,
            )
        )

    @router.message(Command("reject"), F.chat.type == "private")
    async def reject_payment(message: Message):
        if not is_owner_private(message):
            return
        parts = (message.text or "").split(maxsplit=2)
        if len(parts) < 2 or not parts[1].isdigit():
            await message.answer("قالب صحیح: /reject شماره_سفارش")
            return
        try:
            result = review_payment(int(parts[1]), message.from_user.id, False)
        except (OrderError, ValueError, PermissionError) as exc:
            await message.answer("رد سفارش انجام نشد: {}".format(exc))
            return
        except Exception:
            logger.exception("Owner rejection failed for order %s", parts[1])
            await message.answer("رد سفارش به‌دلیل خطای داخلی انجام نشد.")
            return
        await message.answer("پرداخت سفارش #{} رد شد؛ هیچ دسترسی‌ای صادر نشد.".format(result["order_id"]))

    return router
