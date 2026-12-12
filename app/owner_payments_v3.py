"""Private owner inbox for reviewing submitted payment receipts.

Only the configured numeric owner ID can use these commands, and only in a
private chat with GUARD. Approval grants entitlements; it never activates bots.
"""
from datetime import datetime, timedelta, timezone

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

from app.config import OWNER_TELEGRAM_ID
from app.order_management import (
    OrderAuthorizationError,
    OrderError,
    create_plan,
    list_active_plans,
    list_pending_payments,
    review_payment,
    set_plan_active,
)


def _is_owner_private(message):
    return (
        OWNER_TELEGRAM_ID is not None
        and message.chat.type == "private"
        and message.from_user is not None
        and type(message.from_user.id) is int
        and message.from_user.id == OWNER_TELEGRAM_ID
    )


def create_owner_payments_router():
    router = Router(name="owner-payments")

    @router.message(Command("payments"))
    async def show_pending_payments(message: Message):
        if not _is_owner_private(message):
            return
        try:
            payments = list_pending_payments(OWNER_TELEGRAM_ID)
        except (OrderAuthorizationError, OrderError):
            await message.answer("امکان مشاهده فهرست پرداخت‌ها وجود ندارد.")
            return
        if not payments:
            await message.answer("در حال حاضر رسید پرداختِ در انتظار بررسی وجود ندارد.")
            return
        await message.answer("رسیدهای در انتظار بررسی: {}".format(len(payments)))
        for payment in payments:
            services = "، ".join(payment["services"])
            note = payment.get("customer_note") or "بدون توضیح"
            duration_days = payment.get("duration_days")
            approval_command = (
                "/approve {}".format(payment["order_id"])
                if duration_days else "/approve {} DAYS".format(payment["order_id"])
            )
            caption = (
                "سفارش: #{order_id}\n"
                "مشتری: {customer_id}\n"
                "گروه: {chat_id}\n"
                "سرویس‌ها: {services}\n"
                "پلن: {plan_code}\n"
                "مدت پلن: {duration_days} روز\n"
                "مبلغ ثبت‌شده: {amount_minor} {currency}\n"
                "توضیح مشتری: {note}\n\n"
                "تأیید: /approve {order_id} (مدت پلن)\n"
                "رد: /reject {order_id}"
            ).format(
                order_id=payment["order_id"],
                customer_id=payment["customer_id"],
                chat_id=payment["chat_id"],
                services=services,
                plan_code=payment["plan_code"],
                duration_days=duration_days or "نیازمند تعیین دستی",
                approval_command=approval_command,
                amount_minor=payment["amount_minor"],
                currency=payment["currency"],
                note=note,
            )
            file_id = payment.get("receipt_file_id")
            if file_id:
                await message.answer_document(document=file_id, caption=caption)
            else:
                await message.answer(caption + "\nرسید فایل‌شده‌ای برای این سفارش ثبت نشده است.")


    @router.message(Command("catalog"))
    async def show_catalog(message: Message):
        if not _is_owner_private(message):
            return
        plans = list_active_plans()
        if not plans:
            await message.answer("کاتالوگ خالی است. برای افزودن پلن از /catalog_add استفاده کن.")
            return
        lines = ["پلن‌های فعال:"]
        for plan in plans:
            lines.append(
                "{code} | {title} | {days} روز | {amount} {currency} | {services}".format(
                    code=plan["plan_code"], title=plan["title"],
                    days=plan["duration_days"], amount=plan["amount_minor"],
                    currency=plan["currency"], services="، ".join(plan["services"]),
                )
            )
        await message.answer("\\n".join(lines))

    @router.message(Command("catalog_add"))
    async def add_catalog_plan(message: Message):
        if not _is_owner_private(message):
            return
        parts = (message.text or "").split(maxsplit=6)
        if len(parts) != 7:
            await message.answer(
                "قالب: /catalog_add CODE DAYS AMOUNT CURRENCY SERVICES TITLE\\n"
                "نمونه قالب: /catalog_add guard30 30 750000 IRT guard عنوان_پلن"
            )
            return
        _, code, days_text, amount_text, currency, services_text, title = parts
        try:
            if not days_text.isdigit() or not amount_text.isdigit():
                raise ValueError("روز و مبلغ باید عدد صحیح باشند.")
            services = tuple(item.strip().lower() for item in services_text.split(","))
            create_plan(
                OWNER_TELEGRAM_ID, code, title.replace("_", " "),
                int(days_text), int(amount_text), currency, services,
            )
        except (OrderError, OrderAuthorizationError, ValueError) as exc:
            await message.answer("پلن ایجاد نشد: {}".format(exc))
            return
        await message.answer("پلن {} ایجاد شد و در فهرست خرید قرار گرفت.".format(code.lower()))

    @router.message(Command("catalog_on"))
    async def enable_catalog_plan(message: Message):
        if not _is_owner_private(message):
            return
        parts = (message.text or "").split()
        if len(parts) != 2:
            await message.answer("قالب: /catalog_on CODE")
            return
        try:
            set_plan_active(OWNER_TELEGRAM_ID, parts[1], True)
        except (OrderError, OrderAuthorizationError, ValueError) as exc:
            await message.answer("فعال‌سازی پلن انجام نشد: {}".format(exc))
            return
        await message.answer("پلن {} فعال شد.".format(parts[1]))

    @router.message(Command("catalog_off"))
    async def disable_catalog_plan(message: Message):
        if not _is_owner_private(message):
            return
        parts = (message.text or "").split()
        if len(parts) != 2:
            await message.answer("قالب: /catalog_off CODE")
            return
        try:
            set_plan_active(OWNER_TELEGRAM_ID, parts[1], False)
        except (OrderError, OrderAuthorizationError, ValueError) as exc:
            await message.answer("غیرفعال‌سازی پلن انجام نشد: {}".format(exc))
            return
        await message.answer("پلن {} از فهرست خرید حذف شد؛ سفارش‌های قبلی تغییر نمی‌کنند.".format(parts[1]))

    @router.message(Command("approve"))
    async def approve_payment(message: Message):
        if not _is_owner_private(message):
            return
        parts = (message.text or "").split()
        if len(parts) not in (2, 3) or not parts[1].isdigit() or (len(parts) == 3 and not parts[2].isdigit()):
            await message.answer("قالب صحیح: /approve ORDER_ID [DAYS]")
            return
        order_id = int(parts[1])
        days = int(parts[2]) if len(parts) == 3 else None
        if days is not None and not 1 <= days <= 3650:
            await message.answer("مدت اشتراک باید بین ۱ تا ۳۶۵۰ روز باشد.")
            return
        expiry = datetime.now(timezone.utc) + timedelta(days=days) if days is not None else None
        try:
            result = review_payment(order_id, OWNER_TELEGRAM_ID, True, expiry)
        except (OrderError, OrderAuthorizationError, ValueError) as exc:
            await message.answer("تأیید انجام نشد: {}".format(exc))
            return
        services = "، ".join(result["services"])
        await message.answer(
            "پرداخت سفارش #{order_id} تأیید شد.\n"
            "سرویس‌ها: {services}\n"
            "اعتبار: {days} روز\n"
            "ربات‌ها هنوز فعال نشده‌اند؛ برای فعال‌سازی باید فرمان مالک در گروه ارسال شود."
            .format(
                order_id=order_id, services=services,
                days=days if days is not None else (result.get("duration_days") or "مدت سفارشی"),
            )
        )

    @router.message(Command("reject"))
    async def reject_payment(message: Message):
        if not _is_owner_private(message):
            return
        parts = (message.text or "").split()
        if len(parts) != 2 or not parts[1].isdigit():
            await message.answer("قالب صحیح: /reject ORDER_ID")
            return
        order_id = int(parts[1])
        try:
            result = review_payment(order_id, OWNER_TELEGRAM_ID, False)
        except (OrderError, OrderAuthorizationError, ValueError) as exc:
            await message.answer("رد پرداخت انجام نشد: {}".format(exc))
            return
        await message.answer("پرداخت سفارش #{} رد شد.".format(result["order_id"]))

    return router
