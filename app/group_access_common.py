"""Dependency-free shared Telegram group allowlist logic.

Kept separate from either aiogram adapter so the PyTgCalls/Telethon service
can import group authorization without importing legacy aiogram 2 modules.
"""
from app.config import ALLOWED_GROUP_ID, ALLOWED_GROUP_IDS


def is_allowed_group(chat_id, allowed_group_ids, legacy_group_id):
    """Return True only for an explicitly allowlisted Telegram group."""
    if isinstance(chat_id, bool) or not isinstance(chat_id, int):
        return False
    return chat_id in allowed_group_ids or (
        legacy_group_id is not None and chat_id == legacy_group_id
    )


def is_configured_group(chat_id, service="player"):
    """Check a group's effective service entitlement without aiogram imports."""
    from app.config import OWNER_TELEGRAM_ID
    if OWNER_TELEGRAM_ID is not None:
        from app.group_entitlements import is_group_service_active
        return is_group_service_active(chat_id, service)
    return is_allowed_group(chat_id, ALLOWED_GROUP_IDS, ALLOWED_GROUP_ID)
