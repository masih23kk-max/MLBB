"""Owner-only Telegram group activation command handling."""
import logging
from app.config import GUARD_BOT_TOKEN, OWNER_TELEGRAM_ID, PLAYER_BOT_TOKEN
from app.group_entitlements import (
    OwnerAuthorizationError, EntitlementError, activate_group_service,
    activate_group_services, deactivate_group_service, deactivate_group_services, get_test_duration,
    is_owner, parse_owner_activation_command, set_test_duration,
    claim_owner_command,
)
logger = logging.getLogger(__name__)

def _is_activation_candidate(text):
    try:
        return parse_owner_activation_command(text) is not None
    except ValueError:
        return str(text or '').strip().startswith('مدت تست')


class OwnerActivationFilter:
    """Match exact owner-authored activation phrases in group messages."""
    async def __call__(self, message):
        chat = getattr(message, "chat", None)
        sender = getattr(message, "from_user", None)
        return bool(OWNER_TELEGRAM_ID is not None and chat is not None
            and getattr(chat, "type", None) in ("group", "supergroup")
            and getattr(message, "sender_chat", None) is None
            and is_owner(getattr(sender, "id", None))
            and _is_activation_candidate(getattr(message, "text", None)))

async def _verify_service_bot_access(message, services):
    """Verify every selected bot is present with the permissions its service needs."""
    tokens = {"guard": GUARD_BOT_TOKEN, "player": PLAYER_BOT_TOKEN}
    for service in services:
        token = (tokens[service] or "").strip()
        if not token:
            raise EntitlementError("{} bot token is not configured.".format(_service_label(service)))
        client = message.bot
        created = False
        try:
            current_identity = await message.bot.get_me()
            if getattr(current_identity, "id", None) is None:
                raise EntitlementError("Could not verify the current Telegram bot identity.")
            if token != getattr(message.bot, "token", None):
                from aiogram import Bot
                client = Bot(token=token)
                created = True
                identity = await client.get_me()
            else:
                identity = current_identity
            member = await client.get_chat_member(message.chat.id, identity.id)
            status = getattr(member, "status", None)
            if service == "guard":
                if status == "creator":
                    continue
                if status != "administrator":
                    raise EntitlementError("ربات گارد باید مدیر گروه باشد.")
                missing = [
                    permission for permission in ("can_delete_messages", "can_restrict_members")
                    if getattr(member, permission, False) is not True
                ]
                if missing:
                    raise EntitlementError(
                        "مجوزهای لازم گارد در گروه کامل نیست: {}.".format(", ".join(missing))
                    )
            elif status not in ("member", "administrator", "creator"):
                raise EntitlementError("ربات پلیر باید عضو فعال گروه باشد.")
        except EntitlementError:
            raise
        except Exception as exc:
            logger.warning("Could not verify %s bot access in chat %s: %s", service, message.chat.id, exc)
            raise EntitlementError(
                "عضویت یا دسترسی ربات {} در این گروه قابل تأیید نیست.".format(_service_label(service))
            ) from exc
        finally:
            if created:
                try:
                    await client.session.close()
                except Exception:
                    logger.exception("Could not close temporary %s bot session", service)


async def handle_owner_activation_message(message):
    """Execute one parsed owner command scoped to the current group."""
    chat_id, actor_id = message.chat.id, message.from_user.id
    if not is_owner(actor_id):
        return
    try:
        parsed = parse_owner_activation_command(message.text)
        if parsed is None:
            return
        action, service, value = parsed
        message_id = getattr(message, "message_id", None)
        if isinstance(message_id, int) and not isinstance(message_id, bool):
            if not claim_owner_command(chat_id, message_id, actor_id, message.text):
                return
        if action == "set_test_duration":
            set_test_duration(chat_id, actor_id, value)
            await message.answer("مدت تست این گروه روی {} تنظیم شد. اکنون فرمان تست سرویس را بفرست.".format(_format_duration(value)))
            return
        if action in ("activate", "activate_both"):
            services = ("guard", "player") if action == "activate_both" else (service,)
            await _verify_service_bot_access(message, services)
            duration = get_test_duration(chat_id) if value == "test" else None
            if action == "activate_both":
                activate_group_services(chat_id, services, actor_id, mode=value, test_duration_seconds=duration)
            else:
                activate_group_service(chat_id, service, actor_id, mode=value, test_duration_seconds=duration)
            labels = " و ".join(_service_label(item) for item in services)
            if value == "test":
                await message.answer("دسترسی آزمایشی {} برای {} فعال شد.".format(labels, _format_duration(duration)))
            else:
                await message.answer("دسترسی {} برای این گروه فعال شد.".format(labels))
            return
        if action in ("deactivate", "deactivate_both"):
            services = ("guard", "player") if action == "deactivate_both" else (service,)
            if action == "deactivate_both":
                deactivate_group_services(chat_id, services, actor_id)
            else:
                deactivate_group_service(chat_id, service, actor_id)
            await message.answer("دسترسی {} در این گروه خاموش شد؛ تنظیمات و اطلاعات ذخیره‌شده باقی ماند.".format(" و ".join(_service_label(item) for item in services)))
    except EntitlementError as exc:
        await message.answer("فعال‌سازی انجام نشد: {}".format(str(exc)))
    except OwnerAuthorizationError:
        logger.warning("Rejected non-owner activation attempt in chat %s", chat_id)
        await message.answer("این فرمان فقط برای مالک اصلی سامانه مجاز است.")
    except ValueError as exc:
        await message.answer("مدت تست معتبر نیست: {}".format(str(exc)))
    except Exception:
        logger.exception("Owner activation command failed in chat %s", chat_id)
        await message.answer("انجام عملیات ممکن نشد؛ خطای داخلی ثبت شد.")

def _service_label(service):
    return "گارد" if service == "guard" else "پلیر"

def _format_duration(seconds):
    if seconds % 86400 == 0:
        return "{} روز".format(seconds // 86400)
    if seconds % 3600 == 0:
        return "{} ساعت".format(seconds // 3600)
    if seconds % 60 == 0:
        return "{} دقیقه".format(seconds // 60)
    return "{} ثانیه".format(seconds)

