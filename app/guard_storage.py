"""Persistence helpers for MLBB GUARD group settings and moderation."""
import hashlib
import json
import time

from app.database import get_connection
from app.guard_filters import normalize_text

DEFAULT_SETTINGS = {
    "guard_enabled": "1",
    "antilink_enabled": "0",
    "welcome_enabled": "1",
    "antispam_enabled": "0",
    "medialock_enabled": "0",
    "warning_limit": "3",
    "wordfilter_enabled": "0",
    "adfilter_enabled": "0",
    "forwardlock_enabled": "0",
}

_MUTE_BASE_PERMISSION_KEYS = frozenset((
    "can_send_messages",
    "can_send_polls",
    "can_send_other_messages",
    "can_add_web_page_previews",
))
_MUTE_GRANULAR_PERMISSION_KEYS = frozenset((
    "can_send_audios",
    "can_send_documents",
    "can_send_photos",
    "can_send_videos",
    "can_send_video_notes",
    "can_send_voice_notes",
))


def _valid_mute_permissions(value):
    """Accept only complete legacy or modern Telegram permission snapshots."""
    if not isinstance(value, dict):
        return False
    keys = set(value)
    valid_shapes = (
        _MUTE_BASE_PERMISSION_KEYS | _MUTE_GRANULAR_PERMISSION_KEYS,
        _MUTE_BASE_PERMISSION_KEYS | {"can_send_media_messages"},
    )
    return (
        keys in valid_shapes
        and all(type(permission) is bool for permission in value.values())
    )


def ensure_group(chat_id, title):
    with get_connection() as connection:
        normalized_title = title or ""
        existing = connection.execute(
            "SELECT title FROM groups WHERE chat_id = ?", (chat_id,)
        ).fetchone()
        if existing is None:
            # Another process may register the same group between SELECT and
            # INSERT, so keep the insert conflict-safe.
            connection.execute(
                "INSERT OR IGNORE INTO groups (chat_id, title) VALUES (?, ?)",
                (chat_id, normalized_title),
            )
            existing = connection.execute(
                "SELECT title FROM groups WHERE chat_id = ?", (chat_id,)
            ).fetchone()
        # The hot path for an already-known group is read-only. Only acquire a
        # SQLite write transaction when its title actually changed.
        if existing is not None and existing["title"] != normalized_title:
            connection.execute(
                "UPDATE groups SET title = ? WHERE chat_id = ?",
                (normalized_title, chat_id),
            )
        existing_settings = {
            row["setting_key"]
            for row in connection.execute(
                "SELECT setting_key FROM group_settings WHERE chat_id = ?",
                (chat_id,),
            ).fetchall()
        }
        for key, value in DEFAULT_SETTINGS.items():
            if key not in existing_settings:
                connection.execute(
                    "INSERT OR IGNORE INTO group_settings "
                    "(chat_id, setting_key, setting_value) VALUES (?, ?, ?)",
                    (chat_id, key, value),
                )


def get_setting(chat_id, key, default=None):
    with get_connection() as connection:
        row = connection.execute(
            "SELECT setting_value FROM group_settings "
            "WHERE chat_id = ? AND setting_key = ?", (chat_id, key)
        ).fetchone()
    return row["setting_value"] if row else default


def set_setting(chat_id, key, value):
    """Persist only known settings with values valid for their setting type."""
    if key not in DEFAULT_SETTINGS:
        raise ValueError("Unknown group setting: {}".format(key))

    normalized_value = str(value)
    if key == "warning_limit":
        try:
            numeric_value = int(normalized_value)
        except (TypeError, ValueError):
            raise ValueError("warning_limit must be an integer from 2 to 10")
        if numeric_value < 2 or numeric_value > 10:
            raise ValueError("warning_limit must be an integer from 2 to 10")
        normalized_value = str(numeric_value)
    elif normalized_value not in ("0", "1"):
        raise ValueError("{} must be '0' or '1'".format(key))

    with get_connection() as connection:
        connection.execute(
            "INSERT INTO group_settings "
            "(chat_id, setting_key, setting_value) VALUES (?, ?, ?) "
            "ON CONFLICT(chat_id, setting_key) DO UPDATE SET "
            "setting_value = excluded.setting_value, "
            "updated_at = CURRENT_TIMESTAMP",
            (chat_id, key, normalized_value),
        )


def add_warning(chat_id, user_id, issued_by, reason):
    with get_connection() as connection:
        cursor = connection.execute(
            "INSERT INTO user_warnings (chat_id, user_id, reason, issued_by) "
            "VALUES (?, ?, ?, ?)", (chat_id, user_id, reason, issued_by)
        )
        return cursor.lastrowid


def count_warnings(chat_id, user_id):
    with get_connection() as connection:
        row = connection.execute(
            "SELECT COUNT(*) AS total FROM user_warnings "
            "WHERE chat_id = ? AND user_id = ?", (chat_id, user_id)
        ).fetchone()
    return row["total"]


def clear_warnings(chat_id, user_id):
    with get_connection() as connection:
        cursor = connection.execute(
            "DELETE FROM user_warnings WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
        )
        return cursor.rowcount


def get_warning_history(chat_id, user_id, limit=5):
    # Keep caller-controlled limits bounded; SQLite treats LIMIT -1 as unlimited.
    limit = max(1, min(int(limit), 20))
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT reason, issued_by, created_at FROM user_warnings "
            "WHERE chat_id = ? AND user_id = ? ORDER BY id DESC LIMIT ?",
            (chat_id, user_id, int(limit)),
        ).fetchall()
    return [dict(row) for row in rows]


def log_action(chat_id, actor_id, target_user_id, action, details=""):
    with get_connection() as connection:
        connection.execute(
            "INSERT INTO moderation_logs "
            "(chat_id, actor_id, target_user_id, action, details) "
            "VALUES (?, ?, ?, ?, ?)",
            (chat_id, actor_id, target_user_id, action, details),
        )


def record_message(chat_id, user_id, content, now=None):
    """Return 'duplicate', 'flood', or None for a normal message."""
    now = time.time() if now is None else float(now)
    normalized = normalize_text(content)
    if not normalized:
        normalized = "[media]"
    fingerprint = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    with get_connection() as connection:
        # Acquire SQLite's write reservation before reading the recent-message
        # window, so concurrent updates cannot evaluate the same stale count.
        connection.execute("BEGIN IMMEDIATE")
        # Discard stale rows and future timestamps after a system-clock correction.
        connection.execute(
            "DELETE FROM recent_messages WHERE created_at < ? OR created_at > ?",
            (now - 60, now),
        )
        duplicate = connection.execute(
            "SELECT 1 FROM recent_messages WHERE chat_id = ? AND user_id = ? "
            "AND fingerprint = ? AND created_at BETWEEN ? AND ? LIMIT 1",
            (chat_id, user_id, fingerprint, now - 30, now),
        ).fetchone()
        count = connection.execute(
            "SELECT COUNT(*) AS total FROM recent_messages "
            "WHERE chat_id = ? AND user_id = ? AND created_at BETWEEN ? AND ?",
            (chat_id, user_id, now - 10, now),
        ).fetchone()["total"]
        connection.execute(
            "INSERT INTO recent_messages "
            "(chat_id, user_id, fingerprint, created_at) VALUES (?, ?, ?, ?)",
            (chat_id, user_id, fingerprint, now),
        )
    if duplicate:
        return "duplicate"
    if count >= 6:
        return "flood"
    return None



def add_blocked_word(chat_id, word, added_by=None):
    from app.guard_filters import normalize_text
    normalized = normalize_text(word)
    if not normalized:
        return False
    with get_connection() as connection:
        cursor = connection.execute(
            "INSERT OR IGNORE INTO blocked_words "
            "(chat_id, word, normalized_word, added_by) VALUES (?, ?, ?, ?)",
            (chat_id, word.strip(), normalized, added_by),
        )
        return cursor.rowcount > 0


def remove_blocked_word(chat_id, word):
    from app.guard_filters import normalize_text
    normalized = normalize_text(word)
    with get_connection() as connection:
        cursor = connection.execute(
            "DELETE FROM blocked_words WHERE chat_id = ? AND normalized_word = ?",
            (chat_id, normalized),
        )
        return cursor.rowcount > 0


def list_blocked_words(chat_id, limit=100):
    # Prevent negative LIMIT values from returning the entire table.
    limit = max(1, min(int(limit), 1000))
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT word FROM blocked_words WHERE chat_id = ? "
            "ORDER BY word COLLATE NOCASE LIMIT ?",
            (chat_id, limit),
        ).fetchall()
    return [row["word"] for row in rows]


def get_blocked_words(chat_id):
    return list_blocked_words(chat_id, limit=1000)



def get_moderation_log(chat_id, limit=10):
    """Return recent moderation events for one group."""
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT actor_id, target_user_id, action, details, created_at "
            "FROM moderation_logs WHERE chat_id = ? ORDER BY id DESC LIMIT ?",
            (chat_id, max(1, min(int(limit), 20))),
        ).fetchall()
    return [dict(row) for row in rows]


def get_group_stats(chat_id):
    """Return counts from MLBB's own records, not live Telegram membership."""
    with get_connection() as connection:
        warnings = connection.execute(
            "SELECT COUNT(*) AS total FROM user_warnings WHERE chat_id = ?",
            (chat_id,),
        ).fetchone()["total"]
        actions = connection.execute(
            "SELECT COUNT(*) AS total FROM moderation_logs WHERE chat_id = ?",
            (chat_id,),
        ).fetchone()["total"]
        blocked = connection.execute(
            "SELECT COUNT(*) AS total FROM blocked_words WHERE chat_id = ?",
            (chat_id,),
        ).fetchone()["total"]
    return {"warnings": warnings, "actions": actions, "blocked_words": blocked}



def save_mute_permissions(chat_id, user_id, permissions):
    """Persist the exact pre-mute permission snapshot for one group member."""
    if not _valid_mute_permissions(permissions):
        raise ValueError("permissions snapshot must contain known boolean Telegram permissions")
    payload = json.dumps(permissions, sort_keys=True, separators=(",", ":"))
    with get_connection() as connection:
        connection.execute(
            "INSERT INTO user_mute_permissions (chat_id, user_id, permissions_json) "
            "VALUES (?, ?, ?) ON CONFLICT(chat_id, user_id) DO UPDATE SET "
            "permissions_json = excluded.permissions_json, created_at = CURRENT_TIMESTAMP",
            (chat_id, user_id, payload),
        )


def get_mute_permissions(chat_id, user_id):
    """Return a saved pre-mute permission snapshot, or None when unavailable."""
    with get_connection() as connection:
        row = connection.execute(
            "SELECT permissions_json FROM user_mute_permissions "
            "WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
        ).fetchone()
    if row is None:
        return None
    try:
        value = json.loads(row["permissions_json"])
    except (TypeError, ValueError):
        return None
    return value if _valid_mute_permissions(value) else None


def delete_mute_permissions(chat_id, user_id):
    """Remove a saved snapshot only after the mute is safely rolled back/restored."""
    with get_connection() as connection:
        cursor = connection.execute(
            "DELETE FROM user_mute_permissions WHERE chat_id = ? AND user_id = ?",
            (chat_id, user_id),
        )
        return cursor.rowcount
