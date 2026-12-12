"""Private customer purchase and receipt-submission flow for GUARD."""
import logging

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.types import Message

from app.config import OWNER_TELEGRAM_ID, PLAYER_BOT_TOKEN
from app.order_management import (
    OrderAuthorizationError,
    OrderError,
    cancel_order,
    create_order_from_plan,
    list_active_plans,
    list_customer_orders,
    submit_payment,
)

logger = logging.getLogger(__name__)


def _is_private_customer(message):
    return (
        message.chat.type == "private"
        and message.from_user is not None
        and type(message.from_user.id) is int
        and message.from_user.id > 0
    )


def _status_value(member):
    status = getattr(member, "status", "")
    return getattr(status, "value", status)


async def _verify_group_purchase_access(message, chat_id, services):
    """Require the buyer to be a group admin and every purchased bot to be present."""
    customer_id = message.from_user.id
    try:
        guard_user = await message.bot.get_chat_member(chat_id, customer_id)
        if _status_value(guard_user) not in ("creator", "administrator"):
            return False, "فقط مالک یا مدیر گروه می‌تواند برای آن سفارش ثبت کند."
        guard_self = await message.bot.get_me()
        guard_member = await message.bot.get_chat_member(chat_id, guard_self.id)
        guard_status = _status_value(guard_member)
        if guard_status not in ("creator", "administrator"):
            return False, "ربات GUARD باید در گروه مدیر باشد."
        if guard_status == "administrator" and not (
            getattr(guard_member, "can_delete_messages", False)
            and getattr(guard_member, "can_restrict_members", False)
        ):
            return False, "به GUARD دسترسی حذف پیام و محدودکردن اعضا بده."
        if "player" in services:
            if not PLAYER_BOT_TOKEN:
                return False, "اتصال ربات PLAYER هنوز در تنظیمات فروش فعال نشده است."
            from aiogram import Bot
            player_bot = Bot(token=PLAYER_BOT_TOKEN)
            try:
                player_self = await player_bot.get_me()
                player_member = await player_bot.get_chat_member(chat_id, player_self.id)
                if _status_value(player_member) not in ("creator", "administrator", "member"):
                    return False, "ابتدا ربات PLAYER را به همان گروه اضافه کن."
            finally:
                await player_bot.session.close()
    except (TelegramAPIError, ValueError):
        logger.info("Unable to verify customer/group bot membership for %s", chat_id)
        return False, "دسترسی ربات به گروه تأیید نشد؛ شناسه گروه و حضور ربات‌ها را بررسی کن."
    return True, ""


def create_customer_store_router():
    router = Router(name="customer-store")

    @router.message(Command("plans"))
    async def show_plans(message: Message):
        if not _is_private_customer(message):
            return
        plans = list_active_plans()
        if not plans:
            await message.answer("فعلاً پلن فعالی برای خرید ثبت نشده است.")
            return
        lines = ["پلن‌های قابل خرید:"]
        for plan in plans:
            lines.append(
                "{code} — {title}\n"
                "مدت: {days} روز | مبلغ: {amount} {currency}\n"
                "سرویس: {services}".format(
                    code=plan["plan_code"], title=plan["title"],
                    days=plan["duration_days"], amount=plan["amount_minor"],
                    currency=plan["currency"], services="، ".join(plan["services"]),
                )
            )
        lines.append("\nثبت سفارش: /buy CODE GROUP_ID")
        await message.answer("\n\n".join(lines))

    @router.message(Command("buy"))
    async def buy_plan(message: Message):
        if not _is_private_customer(message):
            return
        parts = (message.text or "").split()
        if len(parts) != 3:
            await message.answer("قالب صحیح: /buy PLAN_CODE GROUP_ID")
            return
        try:
            chat_id = int(parts[2])
        except ValueError:
            await message.answer("شناسه گروه باید عددی و منفی باشد.")
            return
        if chat_id >= 0:
            await message.answer("شناسه گروه باید با علامت منفی شروع شود.")
            return
        plans = {plan["plan_code"]: plan for plan in list_active_plans()}
        plan = plans.get(parts[1].lower())
        if plan is None:
            await message.answer("این پلن وجود ندارد یا فعلاً غیرفعال است. /plans")
            return
        allowed, reason = await _verify_group_purchase_access(
            message, chat_id, plan["services"]
        )
        if not allowed:
            await message.answer(reason)
            return
        try:
            order_id = create_order_from_plan(
                message.from_user.id, chat_id, plan["plan_code"]
            )
        except (OrderError, OrderAuthorizationError, ValueError) as exc:
            await message.answer("ثبت سفارش انجام نشد: {}".format(exc))
            return
        await message.answer(
            "سفارش شما ثبت شد.\n"
            "شماره سفارش: #{order_id}\n"
            "پلن: {title}\n"
            "مبلغ: {amount} {currency}\n"
            "برای پرداخت، رسید را به‌صورت عکس یا فایل بفرست و در کپشن بنویس: "
            "/receipt {order_id}".format(
                order_id=order_id, title=plan["title"],
                amount=plan["amount_minor"], currency=plan["currency"],
            )
        )


    @router.message(Command("orders"))
    async def show_customer_orders(message: Message):
        if not _is_private_customer(message):
            return
        orders = list_customer_orders(message.from_user.id)
        if not orders:
            await message.answer("هنوز سفارشی ثبت نکرده‌ای.")
            return
        status_labels = {
            "pending_payment": "در انتظار پرداخت",
            "submitted": "رسید ارسال شده؛ در انتظار بررسی",
            "approved": "تأیید شده",
            "rejected": "رد شده",
            "cancelled": "لغو شده",
        }
        lines = ["آخرین سفارش‌های شما:"]
        for order in orders:
            lines.append(
                "#{order_id} | {plan} | {status}\n"
                "گروه: {chat_id} | مبلغ: {amount} {currency} | سرویس: {services}".format(
                    order_id=order["order_id"], plan=order["plan_code"],
                    status=status_labels.get(order["status"], order["status"]),
                    chat_id=order["chat_id"], amount=order["amount_minor"],
                    currency=order["currency"], services="، ".join(order["services"]),
                )
            )
        lines.append("\nلغو سفارش پرداخت‌نشده: /cancel ORDER_ID")
        await message.answer("\n\n".join(lines))

    @router.message(Command("cancel"))
    async def cancel_customer_order(message: Message):
        if not _is_private_customer(message):
            return
        parts = (message.text or "").split()
        if len(parts) != 2 or not parts[1].isdigit():
            await message.answer("قالب صحیح: /cancel ORDER_ID")
            return
        try:
            order_id = cancel_order(int(parts[1]), message.from_user.id)
        except (OrderError, OrderAuthorizationError, ValueError) as exc:
            await message.answer("لغو سفارش انجام نشد: {}".format(exc))
            return
        await message.answer("سفارش #{} لغو شد.".format(order_id))

    @router.message(F.chat.type == "private", F.document | F.photo)
    async def receive_receipt(message: Message):
        if not _is_private_customer(message):
            return
        caption = (message.caption or "").strip()
        parts = caption.split(maxsplit=2)
        if len(parts) < 2 or parts[0].split("@", 1)[0].lower() != "/receipt":
            return
        if not parts[1].isdigit():
            await message.answer("قالب صحیح کپشن: /receipt ORDER_ID")
            return
        order_id = int(parts[1])
        note = parts[2] if len(parts) == 3 else None
        receipt_file_id = (
            message.document.file_id if message.document
            else message.photo[-1].file_id
        )
        try:
            submit_payment(
                order_id, message.from_user.id, receipt_file_id, note
            )
        except (OrderError, OrderAuthorizationError, ValueError) as exc:
            await message.answer("ثبت رسید انجام نشد: {}".format(exc))
            return
        if OWNER_TELEGRAM_ID is not None:
            try:
                await message.bot.send_message(
                    OWNER_TELEGRAM_ID,
                    "رسید جدید برای سفارش #{order_id} ثبت شد.\\n"
                    "مشتری: {customer_id} | گروه: {chat_id}\\n"
                    "برای بررسی رسید و تصمیم‌گیری: /payments".format(
                        order_id=order_id, customer_id=message.from_user.id,
                        chat_id=message.chat.id,
                    ),
                )
            except TelegramAPIError:
                logger.info("Owner notification unavailable; receipt remains in review queue")
        await message.answer(
            "رسید سفارش #{} ثبت شد و برای بررسی به مالک سامانه ارسال می‌شود."
            .format(order_id)
        )

    return router
