"""Persistent, isolated playback queue operations for MLBB PLAYER."""
from app.database import get_connection


def _validate_item(chat_id, requested_by, media_type, source, title):
    if isinstance(chat_id, bool) or not isinstance(chat_id, int):
        raise ValueError("chat_id must be an integer")
    if isinstance(requested_by, bool) or not isinstance(requested_by, int):
        raise ValueError("requested_by must be an integer")
    if media_type not in ("audio", "video"):
        raise ValueError("media_type must be audio or video")
    if not isinstance(source, str) or not source.strip() or len(source) > 2048:
        raise ValueError("source must contain 1 to 2048 characters")
    if not isinstance(title, str) or not title.strip() or len(title) > 256:
        raise ValueError("title must contain 1 to 256 characters")


def enqueue(chat_id, requested_by, media_type, source, title):
    """Append one item to a group's queue and return its database ID."""
    _validate_item(chat_id, requested_by, media_type, source, title)
    with get_connection() as connection:
        group = connection.execute(
            "SELECT chat_id FROM groups WHERE chat_id = ?", (chat_id,)
        ).fetchone()
        if group is None:
            raise ValueError("group is not registered")
        cursor = connection.execute(
            """INSERT INTO playback_queue
               (chat_id, requested_by, media_type, source, title)
               VALUES (?, ?, ?, ?, ?)""",
            (chat_id, requested_by, media_type, source.strip(), title.strip()),
        )
        return cursor.lastrowid


def get_queue(chat_id, limit=50):
    """Return a group's next queue items without exposing other groups."""
    if isinstance(chat_id, bool) or not isinstance(chat_id, int):
        raise ValueError("chat_id must be an integer")
    if isinstance(limit, bool) or not isinstance(limit, int):
        raise ValueError("limit must be an integer")
    limit = max(1, min(limit, 100))
    with get_connection() as connection:
        rows = connection.execute(
            """SELECT id, chat_id, requested_by, media_type, source, title, created_at
               FROM playback_queue WHERE chat_id = ? ORDER BY id LIMIT ?""",
            (chat_id, limit),
        ).fetchall()
        return [dict(row) for row in rows]


def pop_next(chat_id):
    """Atomically remove and return the next item for one group."""
    if isinstance(chat_id, bool) or not isinstance(chat_id, int):
        raise ValueError("chat_id must be an integer")
    with get_connection() as connection:
        # Serialize consumers so two workers cannot return the same queue item.
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            """SELECT id, chat_id, requested_by, media_type, source, title, created_at
               FROM playback_queue WHERE chat_id = ? ORDER BY id LIMIT 1""",
            (chat_id,),
        ).fetchone()
        if row is None:
            return None
        connection.execute("DELETE FROM playback_queue WHERE id = ?", (row["id"],))
        return dict(row)


def clear_queue(chat_id):
    """Delete only the selected group's pending queue items."""
    if isinstance(chat_id, bool) or not isinstance(chat_id, int):
        raise ValueError("chat_id must be an integer")
    with get_connection() as connection:
        cursor = connection.execute(
            "DELETE FROM playback_queue WHERE chat_id = ?", (chat_id,)
        )
        return cursor.rowcount
