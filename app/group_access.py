"""Single-group access control shared by MLBB GUARD and PLAYER."""
import logging

from aiogram.dispatcher.handler import CancelHandler
from aiogram.dispatcher.middlewares import BaseMiddleware

from app.config import ALLOWED_GROUP_ID

logger = logging.getLogger(__name__)


def is_allowed_group(chat_id):
    """Return True only for the one explicitly configured Telegram group."""
    return ALLOWED_GROUP_ID is not None and chat_id == ALLOWED_GROUP_ID


class AllowedGroupMiddleware(BaseMiddleware):
    """Silently ignore updates originating outside the private MLBB group."""

    async def on_pre_process_update(self, update, data):
        """Filter raw Telegram updates before aiogram dispatches handlers."""
        message = (
            getattr(update, "message", None)
            or getattr(update, "edited_message", None)
            or getattr(update, "channel_post", None)
            or getattr(update, "edited_channel_post", None)
        )
        membership = getattr(update, "my_chat_member", None)
        callback = getattr(update, "callback_query", None)
        callback_message = getattr(callback, "message", None) if callback else None
        source = message or membership or callback_message
        if source is None:
            # Inline queries, inline callbacks and other chat-less updates
            # cannot be proven to originate from the one authorized group.
            logger.warning(
                "Ignored Telegram update without an authorized group context"
            )
            raise CancelHandler()

        chat = getattr(source, "chat", None)
        if (
            not chat
            or getattr(chat, "type", None) not in ("group", "supergroup")
            or not is_allowed_group(chat.id)
        ):
            chat_id = chat.id if chat else None
            logger.warning(
                "Ignored Telegram update from non-authorized chat %s",
                chat_id,
            )
            raise CancelHandler()

    async def on_process_message(self, message, data):
        if (
            not message.chat
            or getattr(message.chat, "type", None) not in ("group", "supergroup")
            or not is_allowed_group(message.chat.id)
        ):
            chat_id = message.chat.id if message.chat else None
            logger.warning("Ignored message from non-authorized chat %s", chat_id)
            raise CancelHandler()

    async def on_process_my_chat_member(self, update, data):
        chat = getattr(update, "chat", None)
        if (
            not chat
            or getattr(chat, "type", None) not in ("group", "supergroup")
            or not is_allowed_group(chat.id)
        ):
            chat_id = chat.id if chat else None
            logger.warning("Ignored bot-membership update from non-authorized chat %s", chat_id)
            raise CancelHandler()
