"""Persistence helpers for MLBB GUARD group settings and moderation."""
from app.database import get_connection

DEFAULT_SETTINGS = {
    "guard_enabled": "1",
    "antilink_enabled": "0",
    "welcome_enabled": "1",
}


def ensure_group(chat_id, title):
    with get_connection() as connection:
        connection.execute(
            "INSERT INTO groups (chat_id, title) VALUES (?, ?) "
            "ON CONFLICT(chat_id) DO UPDATE SET title = excluded.title",
            (chat_id, title or ""),
        )
        for key, value in DEFAULT_SETTINGS.items():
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
    with get_connection() as connection:
        connection.execute(
            "INSERT INTO group_settings "
            "(chat_id, setting_key, setting_value) VALUES (?, ?, ?) "
            "ON CONFLICT(chat_id, setting_key) DO UPDATE SET "
            "setting_value = excluded.setting_value, "
            "updated_at = CURRENT_TIMESTAMP",
            (chat_id, key, str(value)),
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


def log_action(chat_id, actor_id, target_user_id, action, details=""):
    with get_connection() as connection:
        connection.execute(
            "INSERT INTO moderation_logs "
            "(chat_id, actor_id, target_user_id, action, details) "
            "VALUES (?, ?, ?, ?, ?)",
            (chat_id, actor_id, target_user_id, action, details),
        )
