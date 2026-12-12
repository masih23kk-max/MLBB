"""Shared SQLite schema and connection helpers for MLBB."""
import os
import sqlite3
import stat
from contextlib import contextmanager

from app.config import DATABASE_PATH


def _prepare_database_file():
    """Create/open the SQLite file without following symlinks; keep it private."""
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    if os.name != "posix":
        return

    nofollow = getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(
            str(DATABASE_PATH),
            os.O_CREAT | os.O_EXCL | os.O_RDWR | nofollow,
            0o600,
        )
    except FileExistsError:
        # Opening with O_NOFOLLOW and checking the descriptor avoids chmod'ing
        # an attacker-controlled symlink target if the configured path changed.
        descriptor = os.open(str(DATABASE_PATH), os.O_RDWR | nofollow)

    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise RuntimeError("DATABASE_PATH must refer to a regular file")
        os.fchmod(descriptor, 0o600)
    finally:
        os.close(descriptor)


@contextmanager
def get_connection():
    """Yield a configured SQLite connection and always close it afterwards."""
    _prepare_database_file()
    connection = sqlite3.connect(str(DATABASE_PATH), timeout=15)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        with connection:
            yield connection
    finally:
        connection.close()


def _execute_schema(connection, schema):
    """Run schema DDL inside the caller's transaction.

    sqlite3.Connection.executescript() otherwise commits a pending transaction
    before running the script. Starting the transaction in the script makes
    schema initialization all-or-nothing; get_connection() commits on success
    and rolls back if any statement raises.
    """
    connection.executescript("BEGIN IMMEDIATE;\n" + schema)


def initialize_database():
    """Create the shared schema, including tables added by later MVP versions."""
    schema = """
    CREATE TABLE IF NOT EXISTS groups (
        chat_id INTEGER PRIMARY KEY,
        title TEXT,
        added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS group_settings (
        chat_id INTEGER NOT NULL,
        setting_key TEXT NOT NULL,
        setting_value TEXT NOT NULL,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (chat_id, setting_key),
        FOREIGN KEY (chat_id) REFERENCES groups(chat_id) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS user_mute_permissions (
        chat_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        permissions_json TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (chat_id, user_id),
        FOREIGN KEY (chat_id) REFERENCES groups(chat_id) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS user_warnings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        reason TEXT,
        issued_by INTEGER,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS moderation_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id INTEGER NOT NULL,
        actor_id INTEGER,
        target_user_id INTEGER,
        action TEXT NOT NULL,
        details TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS blocked_words (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id INTEGER NOT NULL,
        word TEXT NOT NULL,
        normalized_word TEXT NOT NULL,
        added_by INTEGER,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(chat_id, normalized_word),
        FOREIGN KEY (chat_id) REFERENCES groups(chat_id) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS recent_messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        fingerprint TEXT NOT NULL,
        created_at REAL NOT NULL
    );

    CREATE INDEX IF NOT EXISTS idx_recent_messages_lookup
        ON recent_messages(chat_id, user_id, created_at);
    CREATE INDEX IF NOT EXISTS idx_recent_messages_duplicate
        ON recent_messages(chat_id, user_id, fingerprint, created_at);
    CREATE INDEX IF NOT EXISTS idx_recent_messages_expiry
        ON recent_messages(created_at);

    CREATE INDEX IF NOT EXISTS idx_warnings_group_user
        ON user_warnings(chat_id, user_id, id);
    CREATE INDEX IF NOT EXISTS idx_moderation_logs_group
        ON moderation_logs(chat_id, id);
    CREATE INDEX IF NOT EXISTS idx_blocked_words_group
        ON blocked_words(chat_id, normalized_word);

    CREATE TABLE IF NOT EXISTS playback_sessions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'idle',
        current_item TEXT,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS subscriptions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        owner_id INTEGER NOT NULL,
        plan_code TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'inactive',
        starts_at TEXT,
        expires_at TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS plan_catalog (
        plan_code TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        duration_days INTEGER NOT NULL CHECK (duration_days BETWEEN 1 AND 3650),
        amount_minor INTEGER NOT NULL CHECK (amount_minor > 0),
        currency TEXT NOT NULL CHECK (currency IN ('IRR', 'IRT', 'USD')),
        is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS plan_catalog_services (
        plan_code TEXT NOT NULL,
        service TEXT NOT NULL CHECK (service IN ('guard', 'player')),
        PRIMARY KEY (plan_code, service),
        FOREIGN KEY (plan_code) REFERENCES plan_catalog(plan_code) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS purchase_orders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        customer_id INTEGER NOT NULL,
        chat_id INTEGER NOT NULL,
        plan_code TEXT NOT NULL,
        duration_days INTEGER CHECK (duration_days BETWEEN 1 AND 3650),
        amount_minor INTEGER NOT NULL CHECK (amount_minor > 0),
        currency TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending_payment'
            CHECK (status IN ('pending_payment', 'submitted', 'approved', 'rejected', 'cancelled')),
        reviewed_by INTEGER,
        reviewed_at TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (chat_id) REFERENCES groups(chat_id) ON DELETE RESTRICT
    );

    CREATE TABLE IF NOT EXISTS purchase_order_services (
        order_id INTEGER NOT NULL,
        service TEXT NOT NULL CHECK (service IN ('guard', 'player')),
        PRIMARY KEY (order_id, service),
        FOREIGN KEY (order_id) REFERENCES purchase_orders(id) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS payment_submissions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        order_id INTEGER NOT NULL,
        customer_id INTEGER NOT NULL,
        receipt_file_id TEXT NOT NULL,
        customer_note TEXT,
        status TEXT NOT NULL DEFAULT 'submitted'
            CHECK (status IN ('submitted', 'approved', 'rejected')),
        reviewed_by INTEGER,
        reviewed_at TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (order_id) REFERENCES purchase_orders(id) ON DELETE CASCADE
    );

    CREATE INDEX IF NOT EXISTS idx_purchase_orders_customer_status
        ON purchase_orders(customer_id, status, id);
    CREATE INDEX IF NOT EXISTS idx_purchase_orders_status_created
        ON purchase_orders(status, created_at);
    CREATE INDEX IF NOT EXISTS idx_payment_submissions_order
        ON payment_submissions(order_id, id);

    CREATE TABLE IF NOT EXISTS group_service_access (
        chat_id INTEGER NOT NULL,
        service TEXT NOT NULL CHECK (service IN ('guard', 'player')),
        entitlement_status TEXT NOT NULL DEFAULT 'pending'
            CHECK (entitlement_status IN ('pending', 'approved', 'revoked')),
        subscription_expires_at TEXT,
        activation_mode TEXT NOT NULL DEFAULT 'inactive'
            CHECK (activation_mode IN ('inactive', 'active', 'test')),
        test_expires_at TEXT,
        approved_by INTEGER,
        updated_by INTEGER,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (chat_id, service),
        FOREIGN KEY (chat_id) REFERENCES groups(chat_id) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS group_test_settings (
        chat_id INTEGER PRIMARY KEY,
        duration_seconds INTEGER NOT NULL CHECK (duration_seconds BETWEEN 1 AND 31536000),
        updated_by INTEGER NOT NULL,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (chat_id) REFERENCES groups(chat_id) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS owner_command_receipts (
        chat_id INTEGER NOT NULL,
        message_id INTEGER NOT NULL,
        actor_id INTEGER NOT NULL,
        command_text TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (chat_id, message_id),
        FOREIGN KEY (chat_id) REFERENCES groups(chat_id) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS group_service_audit (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id INTEGER NOT NULL,
        service TEXT NOT NULL CHECK (service IN ('guard', 'player')),
        actor_id INTEGER NOT NULL,
        action TEXT NOT NULL,
        mode TEXT,
        duration_seconds INTEGER,
        details TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (chat_id) REFERENCES groups(chat_id) ON DELETE CASCADE
    );

    CREATE INDEX IF NOT EXISTS idx_group_service_access_expiry
        ON group_service_access(activation_mode, subscription_expires_at, test_expires_at);
    CREATE INDEX IF NOT EXISTS idx_group_service_audit_group
        ON group_service_audit(chat_id, id);

    CREATE TABLE IF NOT EXISTS playback_queue (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id INTEGER NOT NULL,
        requested_by INTEGER NOT NULL,
        media_type TEXT NOT NULL CHECK (media_type IN ('audio', 'video')),
        source TEXT NOT NULL,
        title TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (chat_id) REFERENCES groups(chat_id) ON DELETE CASCADE
    );

    CREATE INDEX IF NOT EXISTS idx_playback_queue_chat_order
        ON playback_queue(chat_id, id);

    CREATE TABLE IF NOT EXISTS playback_state (
        chat_id INTEGER PRIMARY KEY,
        status TEXT NOT NULL DEFAULT 'idle'
            CHECK (status IN ('idle', 'playing', 'paused')),
        item_id INTEGER,
        requested_by INTEGER,
        media_type TEXT CHECK (media_type IN ('audio', 'video') OR media_type IS NULL),
        source TEXT,
        title TEXT,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (chat_id) REFERENCES groups(chat_id) ON DELETE CASCADE
    );


    CREATE TABLE IF NOT EXISTS playback_volume (
        chat_id INTEGER PRIMARY KEY,
        volume INTEGER NOT NULL DEFAULT 100 CHECK (volume BETWEEN 0 AND 200),
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (chat_id) REFERENCES groups(chat_id) ON DELETE CASCADE
    );

    CREATE INDEX IF NOT EXISTS idx_playback_sessions_chat_updated
        ON playback_sessions(chat_id, updated_at);
    CREATE INDEX IF NOT EXISTS idx_subscriptions_owner_status_expiry
        ON subscriptions(owner_id, status, expires_at);
    """
    with get_connection() as connection:
        _execute_schema(connection, schema)
        # Additive migration for databases created before catalog-backed orders.
        order_columns = {
            row["name"] for row in connection.execute(
                "PRAGMA table_info(purchase_orders)"
            ).fetchall()
        }
        if "duration_days" not in order_columns:
            connection.execute(
                "ALTER TABLE purchase_orders ADD COLUMN duration_days "
                "INTEGER CHECK (duration_days BETWEEN 1 AND 3650)"
            )
