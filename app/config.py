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


GUARD_BOT_TOKEN = os.getenv("GUARD_BOT_TOKEN", "").strip()
PLAYER_BOT_TOKEN = os.getenv("PLAYER_BOT_TOKEN", "").strip()
DATABASE_PATH = _resolve_database_path(
    os.getenv("DATABASE_PATH", "data/mlbb.sqlite3")
)
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()
