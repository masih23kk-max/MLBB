"""Aiogram 3 update middleware adapter for the shared group allowlist.

This module is intentionally isolated from the aiogram 2 adapter so the
migration can be validated before either bot entry point is switched over.
Register AllowedGroupMiddleware as dispatcher.update.outer_middleware(...).
"""
import logging
import sqlite3

from app.config import ALLOWED_GROUP_ID, ALLOWED_GROUP_IDS, OWNER_TELEGRAM_ID
from app.group_access_common import is_allowed_group as _is_allowed_group
from app.group_entitlements import is_group_service_active, is_owner, parse_owner_activation_command

logger = logging.getLogger(__name__)


def _is_activation_candidate(text):
    try:
        return parse_owner_activation_command(text) is not None
    except ValueError:
        return str(text or '').strip().startswith('مدت تست')


def is_allowed_group(chat_id, service=None):
    """Use per-group entitlements when owner mode is configured.

    The static allowlist remains as a rollback path until OWNER_TELEGRAM_ID is
    configured on deployment.
    """
    if isinstance(chat_id, bool) or not isinstance(chat_id, int) or chat_id >= 0:
        return False
    if OWNER_TELEGRAM_ID is None:
        return _is_allowed_group(chat_id, ALLOWED_GROUP_IDS, ALLOWED_GROUP_ID)
    if service in ("guard", "player"):
        return is_group_service_active(chat_id, service)
    return (
        is_group_service_active(chat_id, "guard")
        or is_group_service_active(chat_id, "player")
    )


def _get_group_source(event):
    """Resolve the message/chat context from an aiogram 3 Update or event."""
    if getattr(event, "chat", None) is not None:
        return event

    for name in (
        "message",
        "edited_message",
        "channel_post",
        "edited_channel_post",
        "my_chat_member",
        "chat_member",
    ):
        source = getattr(event, name, None)
        if source is not None:
            return source

    callback = getattr(event, "callback_query", None)
    if callback is not None:
        return getattr(callback, "message", None)

    return None


class AllowedGroupMiddleware:
    """Fail-closed aiogram 3 middleware for group-scoped bot updates.

    Attach at the Update observer's outer middleware boundary. Returning
    without calling the next handler drops an unauthorized update before
    router handlers and filters can observe it.
    """

    def __init__(self, service=None):
        if service not in (None, "guard", "player"):
            raise ValueError("service must be guard, player, or None")
        self.service = service

    async def __call__(self, handler, event, data):
        source = _get_group_source(event)
        chat = getattr(source, "chat", None) if source is not None else None
        chat_id = getattr(chat, "id", None) if chat is not None else None
        sender = getattr(source, "from_user", None) if source is not None else None
        text = (getattr(source, "text", None) or getattr(source, "caption", None)) if source is not None else None
        owner_identity = (
            OWNER_TELEGRAM_ID is not None
            and is_owner(getattr(sender, "id", None))
            and getattr(source, "sender_chat", None) is None
        )
        owner_command = owner_identity and _is_activation_candidate(text)
        owner_payment_command = (
            owner_identity
            and getattr(chat, "type", None) == "private"
            and str(text or "").split(maxsplit=1)[0].split("@", 1)[0].lower()
            in ("/payments", "/approve", "/reject", "/catalog", "/catalog_add", "/catalog_on", "/catalog_off")
        )
        customer_private_command = (
            getattr(chat, "type", None) == "private"
            and sender is not None
            and getattr(sender, "is_bot", False) is False
            and str(text or "").split(maxsplit=1)[0].split("@", 1)[0].lower()
            in ("/plans", "/buy", "/receipt", "/orders", "/cancel")
        )
        try:
            group_authorized = is_allowed_group(chat_id, self.service)
        except sqlite3.Error:
            logger.exception("Database unavailable while checking group entitlement")
            group_authorized = False
        authorized = (
            owner_command or owner_payment_command or customer_private_command
            or group_authorized
        )

        if (
            chat is None
            or not (
                getattr(chat, "type", None) in ("group", "supergroup")
                or owner_payment_command
                or customer_private_command
            )
            or not authorized
        ):
            logger.warning(
                "Ignored aiogram 3 update without an authorized group context: %s",
                chat_id,
            )
            return None

        return await handler(event, data)
