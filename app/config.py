"""Environment-backed configuration for MLBB."""
import os
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")


def _resolve_database_path(value):
    path = Path(value)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path


def _read_allowed_group_id():
    """Read the legacy single-group setting for backward compatibility."""
    raw_value = os.getenv("ALLOWED_GROUP_ID", "").strip()
    if not raw_value:
        return None
    try:
        value = int(raw_value)
    except ValueError:
        raise RuntimeError("ALLOWED_GROUP_ID must be a numeric Telegram group ID")
    if value >= 0:
        raise RuntimeError("ALLOWED_GROUP_ID must be a negative Telegram group ID")
    return value


def _read_allowed_group_ids():
    """Read a comma-separated allowlist; fall back to the legacy singular key."""
    raw_value = (
        os.getenv("ALLOWED_GROUP_IDS", "").strip()
        or os.getenv("ALLOWED_GROUP_ID", "").strip()
    )
    if not raw_value:
        return frozenset()

    values = set()
    for raw_id in raw_value.split(","):
        raw_id = raw_id.strip()
        if not raw_id:
            raise RuntimeError("ALLOWED_GROUP_IDS contains an empty group ID")
        try:
            chat_id = int(raw_id)
        except ValueError:
            raise RuntimeError("ALLOWED_GROUP_IDS must contain numeric Telegram group IDs")
        if chat_id >= 0:
            raise RuntimeError("ALLOWED_GROUP_IDS must contain negative Telegram group IDs")
        values.add(chat_id)
    return frozenset(values)


# Only explicitly allowlisted Telegram groups can use either bot.
ALLOWED_GROUP_IDS = _read_allowed_group_ids()
# Retain the old name for integrations/tests that still expect one group.
ALLOWED_GROUP_ID = (
    next(iter(ALLOWED_GROUP_IDS)) if len(ALLOWED_GROUP_IDS) == 1 else None
)

GUARD_BOT_TOKEN = os.getenv("GUARD_BOT_TOKEN", "").strip()
PLAYER_BOT_TOKEN = os.getenv("PLAYER_BOT_TOKEN", "").strip()

def _read_owner_telegram_id():
    raw_value = os.getenv("OWNER_TELEGRAM_ID", "").strip()
    if not raw_value:
        return None
    try:
        value = int(raw_value)
    except ValueError:
        raise RuntimeError("OWNER_TELEGRAM_ID must be a numeric Telegram user ID")
    if value <= 0:
        raise RuntimeError("OWNER_TELEGRAM_ID must be a positive Telegram user ID")
    return value


# Missing owner identity disables all owner-only management actions.
OWNER_TELEGRAM_ID = _read_owner_telegram_id()
DATABASE_PATH = _resolve_database_path(
    os.getenv("DATABASE_PATH", "data/mlbb.sqlite3")
)
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()

# Optional MTProto credentials for the separate live-call service.
# Keep these values in the local .env file only.
PLAYER_API_ID = os.getenv("PLAYER_API_ID", "").strip()
PLAYER_API_HASH = os.getenv("PLAYER_API_HASH", "").strip()
PLAYER_SESSION_PATH = _resolve_database_path(
    os.getenv("PLAYER_SESSION_PATH", "data/mlbb_player")
)
