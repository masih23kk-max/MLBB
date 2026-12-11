"""Aiogram 3 update middleware adapter for the shared group allowlist.

This module is intentionally isolated from the aiogram 2 adapter so the
migration can be validated before either bot entry point is switched over.
Register AllowedGroupMiddleware as dispatcher.update.outer_middleware(...).
"""
import logging

from app.config import ALLOWED_GROUP_ID, ALLOWED_GROUP_IDS

logger = logging.getLogger(__name__)


def is_allowed_group(chat_id):
    """Return True only for an explicitly allowlisted Telegram group."""
    if isinstance(chat_id, bool) or not isinstance(chat_id, int):
        return False
    return chat_id in ALLOWED_GROUP_IDS or (
        ALLOWED_GROUP_ID is not None and chat_id == ALLOWED_GROUP_ID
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

    async def __call__(self, handler, event, data):
        source = _get_group_source(event)
        chat = getattr(source, "chat", None) if source is not None else None
        chat_id = getattr(chat, "id", None) if chat is not None else None

        if (
            chat is None
            or getattr(chat, "type", None) not in ("group", "supergroup")
            or not is_allowed_group(chat_id)
        ):
            logger.warning(
                "Ignored aiogram 3 update without an authorized group context: %s",
                chat_id,
            )
            return None

        return await handler(event, data)
