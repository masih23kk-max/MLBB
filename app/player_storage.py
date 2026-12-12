"""Persistent, isolated playback queue operations for MLBB PLAYER."""
from app.database import get_connection
from app.config import ALLOWED_GROUP_IDS
from app.media_source import validate_media_source


MAX_QUEUE_ITEMS_PER_GROUP = 100
MAX_QUEUE_ITEMS_PER_REQUESTER = 10


def _is_owner_controlled_group(chat_id):
    """Use live per-group PLAYER entitlements when owner mode is configured."""
    from app import config
    if config.OWNER_TELEGRAM_ID is None:
        return None
    from app.group_access_common import is_configured_group
    return is_configured_group(chat_id, "player")


def _validate_chat_id(chat_id):
    """Reject chats without an effective PLAYER entitlement."""
    if isinstance(chat_id, bool) or not isinstance(chat_id, int):
        raise ValueError("chat_id must be an integer")
    owner_mode_access = _is_owner_controlled_group(chat_id)
    if owner_mode_access is False:
        raise ValueError("PLAYER is not active for this Telegram group")
    if owner_mode_access is None and chat_id not in ALLOWED_GROUP_IDS:
        raise ValueError("chat_id is not in the configured MLBB group allowlist")


def _validate_item(chat_id, requested_by, media_type, source, title):
    _validate_chat_id(chat_id)
    if isinstance(requested_by, bool) or not isinstance(requested_by, int):
        raise ValueError("requested_by must be an integer")
    if media_type not in ("audio", "video"):
        raise ValueError("media_type must be audio or video")
    validate_media_source(source)
    if not isinstance(title, str) or not title.strip() or len(title) > 256:
        raise ValueError("title must contain 1 to 256 characters")


def enqueue(chat_id, requested_by, media_type, source, title):
    """Append one item if group and requester queue limits remain available."""
    _validate_item(chat_id, requested_by, media_type, source, title)
    with get_connection() as connection:
        # Serialize count-and-insert so simultaneous requests cannot exceed limits.
        connection.execute("BEGIN IMMEDIATE")
        group = connection.execute(
            "SELECT chat_id FROM groups WHERE chat_id = ?", (chat_id,)
        ).fetchone()
        if group is None:
            raise ValueError("group is not registered")
        group_count = connection.execute(
            "SELECT COUNT(*) AS total FROM playback_queue WHERE chat_id = ?",
            (chat_id,),
        ).fetchone()["total"]
        if group_count >= MAX_QUEUE_ITEMS_PER_GROUP:
            raise ValueError(
                "صف گروه پر است؛ حداکثر {} درخواست در صف مجاز است.".format(
                    MAX_QUEUE_ITEMS_PER_GROUP
                )
            )
        requester_count = connection.execute(
            """SELECT COUNT(*) AS total FROM playback_queue
               WHERE chat_id = ? AND requested_by = ?""",
            (chat_id, requested_by),
        ).fetchone()["total"]
        if requester_count >= MAX_QUEUE_ITEMS_PER_REQUESTER:
            raise ValueError(
                "هر عضو حداکثر {} درخواست هم‌زمان در صف این گروه می‌تواند داشته باشد.".format(
                    MAX_QUEUE_ITEMS_PER_REQUESTER
                )
            )
        cursor = connection.execute(
            """INSERT INTO playback_queue
               (chat_id, requested_by, media_type, source, title)
               VALUES (?, ?, ?, ?, ?)""",
            (chat_id, requested_by, media_type, source.strip(), title.strip()),
        )
        return cursor.lastrowid


def get_queue(chat_id, limit=50):
    """Return a group's next queue items without exposing other groups."""
    _validate_chat_id(chat_id)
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
    _validate_chat_id(chat_id)
    with get_connection() as connection:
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
    _validate_chat_id(chat_id)
    with get_connection() as connection:
        cursor = connection.execute(
            "DELETE FROM playback_queue WHERE chat_id = ?", (chat_id,)
        )
        return cursor.rowcount


def get_playback_state(chat_id):
    """Return the current group's playback state, or an idle state."""
    _validate_chat_id(chat_id)
    with get_connection() as connection:
        row = connection.execute(
            """SELECT chat_id, status, item_id, requested_by, media_type,
                      source, title, updated_at
               FROM playback_state WHERE chat_id = ?""",
            (chat_id,),
        ).fetchone()
        if row is None:
            return {
                "chat_id": chat_id, "status": "idle", "item_id": None,
                "requested_by": None, "media_type": None, "source": None,
                "title": None, "updated_at": None,
            }
        return dict(row)


def start_next(chat_id):
    """Promote the next queued item to current playback, atomically.

    This updates metadata only; no audio/video stream is started.
    """
    _validate_chat_id(chat_id)
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        state = connection.execute(
            "SELECT status FROM playback_state WHERE chat_id = ?", (chat_id,)
        ).fetchone()
        if state and state["status"] in ("playing", "paused"):
            return None
        row = connection.execute(
            """SELECT id, chat_id, requested_by, media_type, source, title, created_at
               FROM playback_queue WHERE chat_id = ? ORDER BY id LIMIT 1""",
            (chat_id,),
        ).fetchone()
        if row is None:
            return None
        connection.execute("DELETE FROM playback_queue WHERE id = ?", (row["id"],))
        connection.execute(
            """INSERT INTO playback_state
               (chat_id, status, item_id, requested_by, media_type, source, title,
                updated_at)
               VALUES (?, 'playing', ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
               ON CONFLICT(chat_id) DO UPDATE SET
                 status = 'playing', item_id = excluded.item_id,
                 requested_by = excluded.requested_by,
                 media_type = excluded.media_type, source = excluded.source,
                 title = excluded.title, updated_at = CURRENT_TIMESTAMP""",
            (chat_id, row["id"], row["requested_by"], row["media_type"],
             row["source"], row["title"]),
        )
        return dict(row)


def pause_playback(chat_id):
    """Mark current playback as paused; return False if nothing is playing."""
    _validate_chat_id(chat_id)
    with get_connection() as connection:
        cursor = connection.execute(
            """UPDATE playback_state SET status = 'paused',
                      updated_at = CURRENT_TIMESTAMP
               WHERE chat_id = ? AND status = 'playing'""",
            (chat_id,),
        )
        return cursor.rowcount == 1


def resume_playback(chat_id):
    """Mark a paused item as playing; return False if none is paused."""
    _validate_chat_id(chat_id)
    with get_connection() as connection:
        cursor = connection.execute(
            """UPDATE playback_state SET status = 'playing',
                      updated_at = CURRENT_TIMESTAMP
               WHERE chat_id = ? AND status = 'paused'""",
            (chat_id,),
        )
        return cursor.rowcount == 1


def stop_playback(chat_id):
    """Clear the current item and return to idle without touching the queue."""
    _validate_chat_id(chat_id)
    with get_connection() as connection:
        cursor = connection.execute(
            """UPDATE playback_state SET status = 'idle', item_id = NULL,
                      requested_by = NULL, media_type = NULL, source = NULL,
                      title = NULL, updated_at = CURRENT_TIMESTAMP
               WHERE chat_id = ? AND status != 'idle'""",
            (chat_id,),
        )
        return cursor.rowcount == 1


def skip_current(chat_id):
    """Atomically replace the current item with the next queued item.

    If no current item exists, the next queued item becomes current. Metadata
    only is changed; this function does not control an actual media stream.
    """
    _validate_chat_id(chat_id)
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            """SELECT id, chat_id, requested_by, media_type, source, title, created_at
               FROM playback_queue WHERE chat_id = ? ORDER BY id LIMIT 1""",
            (chat_id,),
        ).fetchone()
        if row is None:
            connection.execute(
                """UPDATE playback_state SET status = 'idle', item_id = NULL,
                          requested_by = NULL, media_type = NULL, source = NULL,
                          title = NULL, updated_at = CURRENT_TIMESTAMP
                   WHERE chat_id = ?""",
                (chat_id,),
            )
            return None
        connection.execute("DELETE FROM playback_queue WHERE id = ?", (row["id"],))
        connection.execute(
            """INSERT INTO playback_state
               (chat_id, status, item_id, requested_by, media_type, source, title,
                updated_at)
               VALUES (?, 'playing', ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
               ON CONFLICT(chat_id) DO UPDATE SET
                 status = 'playing', item_id = excluded.item_id,
                 requested_by = excluded.requested_by,
                 media_type = excluded.media_type, source = excluded.source,
                 title = excluded.title, updated_at = CURRENT_TIMESTAMP""",
            (chat_id, row["id"], row["requested_by"], row["media_type"],
             row["source"], row["title"]),
        )
        return dict(row)


def get_all_playback_states():
    """Return states only for groups with effective PLAYER access."""
    from app import config
    with get_connection() as connection:
        query = """SELECT s.chat_id, s.status, s.item_id, s.requested_by,
                          s.media_type, s.source, s.title, s.updated_at,
                          COALESCE(v.volume, 100) AS volume
                   FROM playback_state AS s
                   LEFT JOIN playback_volume AS v ON v.chat_id = s.chat_id
                   ORDER BY s.chat_id"""
        if config.OWNER_TELEGRAM_ID is None:
            allowed_ids = set(ALLOWED_GROUP_IDS)
            if not allowed_ids:
                return []
            placeholders = ",".join("?" for _ in allowed_ids)
            rows = connection.execute(
                query.replace("ORDER BY s.chat_id", 
                              "WHERE s.chat_id IN ({}) ORDER BY s.chat_id".format(placeholders)),
                tuple(sorted(allowed_ids)),
            ).fetchall()
            return [dict(row) for row in rows]

        # Owner mode is database-entitlement driven. Do not use the legacy
        # ALLOWED_GROUP_IDS list here: it is intentionally empty in this mode.
        from app.group_access_common import is_configured_group
        rows = connection.execute(query).fetchall()
        return [
            dict(row) for row in rows
            if is_configured_group(row["chat_id"], "player")
        ]


def advance_after_end(chat_id, expected_item_id):
    """Advance only if the ended item is still the group's current item.

    Returns False when the event is stale, None when the queue is empty, or
    the newly promoted item. The compare-and-update is atomic across processes.
    """
    _validate_chat_id(chat_id)
    if isinstance(expected_item_id, bool) or not isinstance(expected_item_id, int):
        raise ValueError("expected_item_id must be an integer")
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        state = connection.execute(
            "SELECT status, item_id FROM playback_state WHERE chat_id = ?",
            (chat_id,),
        ).fetchone()
        if (state is None or state["status"] != "playing"
                or state["item_id"] != expected_item_id):
            return False
        row = connection.execute(
            """SELECT id, chat_id, requested_by, media_type, source, title, created_at
               FROM playback_queue WHERE chat_id = ? ORDER BY id LIMIT 1""",
            (chat_id,),
        ).fetchone()
        if row is None:
            connection.execute(
                """UPDATE playback_state SET status = 'idle', item_id = NULL,
                          requested_by = NULL, media_type = NULL, source = NULL,
                          title = NULL, updated_at = CURRENT_TIMESTAMP
                   WHERE chat_id = ?""",
                (chat_id,),
            )
            return None
        connection.execute("DELETE FROM playback_queue WHERE id = ?", (row["id"],))
        connection.execute(
            """UPDATE playback_state SET status = 'playing', item_id = ?,
                      requested_by = ?, media_type = ?, source = ?, title = ?,
                      updated_at = CURRENT_TIMESTAMP
               WHERE chat_id = ?""",
            (row["id"], row["requested_by"], row["media_type"], row["source"],
             row["title"], chat_id),
        )
        return dict(row)


def get_volume(chat_id):
    """Return a group volume level, defaulting to 100 percent."""
    _validate_chat_id(chat_id)
    with get_connection() as connection:
        row = connection.execute(
            "SELECT volume FROM playback_volume WHERE chat_id = ?", (chat_id,)
        ).fetchone()
        return row["volume"] if row else 100


def set_volume(chat_id, volume):
    """Save a group's volume percentage from 0 through 200."""
    _validate_chat_id(chat_id)
    if isinstance(volume, bool) or not isinstance(volume, int) or not 0 <= volume <= 200:
        raise ValueError("volume must be an integer between 0 and 200")
    with get_connection() as connection:
        group = connection.execute(
            "SELECT chat_id FROM groups WHERE chat_id = ?", (chat_id,)
        ).fetchone()
        if group is None:
            raise ValueError("group is not registered")
        connection.execute(
            """INSERT INTO playback_volume (chat_id, volume, updated_at)
               VALUES (?, ?, CURRENT_TIMESTAMP)
               ON CONFLICT(chat_id) DO UPDATE SET
                 volume = excluded.volume, updated_at = CURRENT_TIMESTAMP""",
            (chat_id, volume),
        )
        return volume


def remove_queue_item(chat_id, item_id, requested_by, allow_any=False):
    """Remove a pending queue item owned by the requester or by an admin."""
    _validate_chat_id(chat_id)
    if isinstance(item_id, bool) or not isinstance(item_id, int) or item_id <= 0:
        raise ValueError("item_id must be a positive integer")
    if isinstance(requested_by, bool) or not isinstance(requested_by, int):
        raise ValueError("requested_by must be an integer")
    if not isinstance(allow_any, bool):
        raise ValueError("allow_any must be a boolean")
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            """SELECT id, requested_by, title FROM playback_queue
               WHERE chat_id = ? AND id = ?""",
            (chat_id, item_id),
        ).fetchone()
        if row is None or (not allow_any and row["requested_by"] != requested_by):
            return None
        connection.execute(
            "DELETE FROM playback_queue WHERE chat_id = ? AND id = ?",
            (chat_id, item_id),
        )
        return dict(row)
