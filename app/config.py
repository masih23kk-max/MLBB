"""Environment-backed configuration for MLBB."""
import ipaddress
import os
from pathlib import Path
from urllib.parse import urlsplit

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


def _read_player_media_http_proxy():
    """Read a loopback-only HTTP proxy endpoint for FFmpeg media requests."""
    raw_value = os.getenv("PLAYER_MEDIA_HTTP_PROXY", "").strip()
    if not raw_value:
        return None
    try:
        parsed = urlsplit(raw_value)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        raise RuntimeError("PLAYER_MEDIA_HTTP_PROXY must be a valid loopback HTTP proxy URL")
    if (
        parsed.scheme.lower() != "http"
        or not hostname
        or parsed.username is not None
        or parsed.password is not None
        or port is None
        or not 1 <= port <= 65535
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
    ):
        raise RuntimeError(
            "PLAYER_MEDIA_HTTP_PROXY must be http://127.0.0.1:PORT or http://[::1]:PORT"
        )
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        raise RuntimeError("PLAYER_MEDIA_HTTP_PROXY host must be a loopback IP address")
    if not address.is_loopback:
        raise RuntimeError("PLAYER_MEDIA_HTTP_PROXY host must be a loopback IP address")
    host = (
        "[{}]".format(address.compressed)
        if address.version == 6
        else address.compressed
    )
    return "http://{}:{}".format(host, port)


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
# Optional loopback policy proxy for FFmpeg media fetches; not an egress boundary by itself.
PLAYER_MEDIA_HTTP_PROXY = _read_player_media_http_proxy()
