""""Environment-backed configuration for MLBB."""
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


# Both bots are locked to this one private group. None means deny all groups.
ALLOWED_GROUP_ID = _read_allowed_group_id()

GUARD_BOT_TOKEN = os.getenv("GUARD_BOT_TOKEN", "").strip()
PLAYER_BOT_TOKEN = os.getenv("PLAYER_BOT_TOKEN", "").strip()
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
