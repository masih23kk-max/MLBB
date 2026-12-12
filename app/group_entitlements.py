"""Owner-controlled, per-group GUARD/PLAYER entitlements and activation.

This module is deliberately independent of aiogram so its authorization and
expiry rules can be tested without Telegram network access.
"""
import re
from datetime import datetime, timedelta, timezone

from app.config import OWNER_TELEGRAM_ID
from app.database import get_connection

_SERVICES = frozenset(("guard", "player"))
_MAX_TEST_SECONDS = 365 * 24 * 60 * 60
_PERSIAN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


class OwnerAuthorizationError(PermissionError):
    """Raised when a sensitive operation is not issued by the configured owner."""


class EntitlementError(ValueError):
    """Raised when a group does not have a valid service entitlement."""


def is_owner(actor_id):
    """Return True only for an exact numeric match with configured owner ID."""
    return (
        OWNER_TELEGRAM_ID is not None
        and type(actor_id) is int
        and actor_id == OWNER_TELEGRAM_ID
    )


def _require_owner(actor_id):
    if not is_owner(actor_id):
        raise OwnerAuthorizationError("Only the configured platform owner may do this.")


def _validate_chat_id(chat_id):
    if type(chat_id) is not int or chat_id >= 0:
        raise ValueError("chat_id must be a negative Telegram group ID")


def _validate_service(service):
    if service not in _SERVICES:
        raise ValueError("service must be 'guard' or 'player'")


def _utc_now(now=None):
    value = now or datetime.now(timezone.utc)
    if value.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    return value.astimezone(timezone.utc)


def _iso(value):
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


def _parse_iso(value):
    if not value:
        return None
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _audit(connection, chat_id, service, actor_id, action, mode=None,
           duration_seconds=None, details=None):
    connection.execute(
        "INSERT INTO group_service_audit "
        "(chat_id, service, actor_id, action, mode, duration_seconds, details) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (chat_id, service, actor_id, action, mode, duration_seconds, details),
    )


def approve_group_service(chat_id, service, actor_id, expires_at=None, now=None):
    """Approve a paid service for one group; approval never activates it."""
    _require_owner(actor_id)
    _validate_chat_id(chat_id)
    _validate_service(service)
    current = _utc_now(now)
    if expires_at is not None:
        expires_at = _utc_now(expires_at)
        if expires_at <= current:
            raise ValueError("subscription expiry must be in the future")
    expiry_text = _iso(expires_at) if expires_at else None
    with get_connection() as connection:
        connection.execute(
            "INSERT OR IGNORE INTO groups (chat_id, title) VALUES (?, '')",
            (chat_id,),
        )
        connection.execute(
            "INSERT INTO group_service_access "
            "(chat_id, service, entitlement_status, subscription_expires_at, "
            "activation_mode, test_expires_at, approved_by, updated_by, updated_at) "
            "VALUES (?, ?, 'approved', ?, 'inactive', NULL, ?, ?, CURRENT_TIMESTAMP) "
            "ON CONFLICT(chat_id, service) DO UPDATE SET "
            "entitlement_status='approved', subscription_expires_at=excluded.subscription_expires_at, "
            "activation_mode='inactive', test_expires_at=NULL, approved_by=excluded.approved_by, "
            "updated_by=excluded.updated_by, updated_at=CURRENT_TIMESTAMP",
            (chat_id, service, expiry_text, actor_id, actor_id),
        )
        _audit(connection, chat_id, service, actor_id, "entitlement_approved",
               details=expiry_text)
    return True


def revoke_group_service(chat_id, service, actor_id):
    """Revoke an entitlement and immediately deactivate that service."""
    _require_owner(actor_id)
    _validate_chat_id(chat_id)
    _validate_service(service)
    with get_connection() as connection:
        row = connection.execute(
            "SELECT entitlement_status FROM group_service_access "
            "WHERE chat_id=? AND service=?", (chat_id, service)
        ).fetchone()
        if row is None:
            raise EntitlementError("No entitlement exists for this group/service.")
        connection.execute(
            "UPDATE group_service_access SET entitlement_status='revoked', "
            "activation_mode='inactive', test_expires_at=NULL, updated_by=?, "
            "updated_at=CURRENT_TIMESTAMP WHERE chat_id=? AND service=?",
            (actor_id, chat_id, service),
        )
        _audit(connection, chat_id, service, actor_id, "entitlement_revoked")
    return True


def activate_group_service(chat_id, service, actor_id, mode="active",
                           test_duration_seconds=None, now=None):
    """Activate an approved service normally or for a bounded test window."""
    _require_owner(actor_id)
    _validate_chat_id(chat_id)
    _validate_service(service)
    if mode not in ("active", "test"):
        raise ValueError("mode must be 'active' or 'test'")
    current = _utc_now(now)
    if mode == "test":
        if test_duration_seconds is None:
            test_duration_seconds = get_test_duration(chat_id)
        if type(test_duration_seconds) is not int or not (
            1 <= test_duration_seconds <= _MAX_TEST_SECONDS
        ):
            raise ValueError("Set a test duration first (1 second to 365 days).")
        test_expiry = _iso(current + timedelta(seconds=test_duration_seconds))
    else:
        if test_duration_seconds is not None:
            raise ValueError("normal activation cannot include a test duration")
        test_expiry = None

    with get_connection() as connection:
        row = connection.execute(
            "SELECT entitlement_status, subscription_expires_at "
            "FROM group_service_access WHERE chat_id=? AND service=?",
            (chat_id, service),
        ).fetchone()
        if row is None or row["entitlement_status"] != "approved":
            raise EntitlementError("This service has not been approved for this group.")
        subscription_expiry = _parse_iso(row["subscription_expires_at"])
        if subscription_expiry is not None and subscription_expiry <= current:
            raise EntitlementError("The approved subscription has expired.")
        connection.execute(
            "UPDATE group_service_access SET activation_mode=?, test_expires_at=?, "
            "updated_by=?, updated_at=CURRENT_TIMESTAMP WHERE chat_id=? AND service=?",
            (mode, test_expiry, actor_id, chat_id, service),
        )
        _audit(connection, chat_id, service, actor_id,
               "service_activated" if mode == "active" else "test_activated",
               mode=mode, duration_seconds=test_duration_seconds)
    return {"mode": mode, "test_expires_at": test_expiry}


def deactivate_group_services(chat_id, services, actor_id):
    """Atomically turn off selected services without deleting group settings."""
    _require_owner(actor_id)
    _validate_chat_id(chat_id)
    services = tuple(services)
    if not services or len(set(services)) != len(services):
        raise ValueError("at least one unique service is required")
    for service in services:
        _validate_service(service)
    with get_connection() as connection:
        # Validate the complete set before changing any row. A combined off
        # command must never leave one service active if the other is missing.
        for service in services:
            row = connection.execute(
                "SELECT 1 FROM group_service_access WHERE chat_id=? AND service=?",
                (chat_id, service),
            ).fetchone()
            if row is None:
                raise EntitlementError("No entitlement exists for this group/service.")
        for service in services:
            connection.execute(
                "UPDATE group_service_access SET activation_mode='inactive', "
                "test_expires_at=NULL, updated_by=?, updated_at=CURRENT_TIMESTAMP "
                "WHERE chat_id=? AND service=?",
                (actor_id, chat_id, service),
            )
            _audit(connection, chat_id, service, actor_id, "service_deactivated")
    return True


def deactivate_group_service(chat_id, service, actor_id):
    """Turn off one service without deleting its entitlement or group settings."""
    return deactivate_group_services(chat_id, (service,), actor_id)


def is_group_service_active(chat_id, service, now=None):
    """Check effective access; expired tests/subscriptions stop automatically."""
    _validate_chat_id(chat_id)
    _validate_service(service)
    current = _utc_now(now)
    with get_connection() as connection:
        row = connection.execute(
            "SELECT entitlement_status, subscription_expires_at, "
            "activation_mode, test_expires_at FROM group_service_access "
            "WHERE chat_id=? AND service=?", (chat_id, service)
        ).fetchone()
    if row is None or row["entitlement_status"] != "approved":
        return False
    subscription_expiry = _parse_iso(row["subscription_expires_at"])
    if subscription_expiry is not None and subscription_expiry <= current:
        return False
    if row["activation_mode"] == "active":
        return True
    if row["activation_mode"] == "test":
        test_expiry = _parse_iso(row["test_expires_at"])
        return test_expiry is not None and test_expiry > current
    return False


def parse_owner_activation_command(text):
    """Parse the supported Persian owner commands without executing them."""
    normalized = " ".join((text or "").translate(_PERSIAN_DIGITS).split())
    commands = {
        "گارد فعال": ("activate", "guard", "active"),
        "پلیر فعال": ("activate", "player", "active"),
        "جفت فعال": ("activate_both", None, "active"),
        "تست گارد فعال": ("activate", "guard", "test"),
        "تست پلیر فعال": ("activate", "player", "test"),
        "تست جفت فعال": ("activate_both", None, "test"),
        "گارد خاموش": ("deactivate", "guard", None),
        "پلیر خاموش": ("deactivate", "player", None),
        "جفت خاموش": ("deactivate_both", None, None),
    }
    if normalized in commands:
        return commands[normalized]
    match = re.fullmatch(r"مدت تست\s+(\d+)\s*(ثانیه|دقیقه|ساعت|روز)", normalized)
    if match:
        amount = int(match.group(1))
        unit_seconds = {
            "ثانیه": 1, "دقیقه": 60, "ساعت": 3600, "روز": 86400,
        }[match.group(2)]
        duration = amount * unit_seconds
        if not 1 <= duration <= _MAX_TEST_SECONDS:
            raise ValueError("test duration must be between 1 second and 365 days")
        return ("set_test_duration", None, duration)
    return None



def set_test_duration(chat_id, actor_id, duration_seconds):
    """Persist the owner's next test duration for this group."""
    _require_owner(actor_id)
    _validate_chat_id(chat_id)
    if type(duration_seconds) is not int or not (1 <= duration_seconds <= _MAX_TEST_SECONDS):
        raise ValueError("test duration must be between 1 second and 365 days")
    with get_connection() as connection:
        connection.execute(
            "INSERT OR IGNORE INTO groups (chat_id, title) VALUES (?, '')",
            (chat_id,),
        )
        connection.execute(
            "INSERT INTO group_test_settings (chat_id, duration_seconds, updated_by, updated_at) "
            "VALUES (?, ?, ?, CURRENT_TIMESTAMP) ON CONFLICT(chat_id) DO UPDATE SET "
            "duration_seconds=excluded.duration_seconds, updated_by=excluded.updated_by, "
            "updated_at=CURRENT_TIMESTAMP",
            (chat_id, duration_seconds, actor_id),
        )
        for service in ("guard", "player"):
            _audit(connection, chat_id, service, actor_id, "test_duration_set",
                   duration_seconds=duration_seconds)
    return duration_seconds



def claim_owner_command(chat_id, message_id, actor_id, command_text):
    """Atomically claim a Telegram message so two bot pollers execute it once."""
    _require_owner(actor_id)
    _validate_chat_id(chat_id)
    if type(message_id) is not int or message_id <= 0:
        raise ValueError("message_id must be a positive integer")
    if not isinstance(command_text, str) or not command_text or len(command_text) > 200:
        raise ValueError("command_text must be a non-empty string up to 200 characters")
    with get_connection() as connection:
        connection.execute(
            "INSERT OR IGNORE INTO groups (chat_id, title) VALUES (?, '')",
            (chat_id,),
        )
        cursor = connection.execute(
            "INSERT OR IGNORE INTO owner_command_receipts "
            "(chat_id, message_id, actor_id, command_text) VALUES (?, ?, ?, ?)",
            (chat_id, message_id, actor_id, command_text),
        )
        return cursor.rowcount == 1


def get_test_duration(chat_id):
    """Return the configured test duration for a group, or None."""
    _validate_chat_id(chat_id)
    with get_connection() as connection:
        row = connection.execute(
            "SELECT duration_seconds FROM group_test_settings WHERE chat_id=?",
            (chat_id,),
        ).fetchone()
    return row["duration_seconds"] if row else None


def activate_group_services(chat_id, services, actor_id, mode="active",
                            test_duration_seconds=None, now=None):
    """Atomically activate multiple approved services or change none."""
    _require_owner(actor_id)
    _validate_chat_id(chat_id)
    services = tuple(services)
    if not services or len(set(services)) != len(services):
        raise ValueError("at least one unique service is required")
    for service in services:
        _validate_service(service)
    if mode not in ("active", "test"):
        raise ValueError("mode must be 'active' or 'test'")
    current = _utc_now(now)
    if mode == "test":
        if test_duration_seconds is None:
            test_duration_seconds = get_test_duration(chat_id)
        if type(test_duration_seconds) is not int or not (
            1 <= test_duration_seconds <= _MAX_TEST_SECONDS
        ):
            raise ValueError("Set a test duration first (1 second to 365 days).")
        test_expiry = _iso(current + timedelta(seconds=test_duration_seconds))
    else:
        if test_duration_seconds is not None:
            raise ValueError("normal activation cannot include a test duration")
        test_expiry = None

    with get_connection() as connection:
        rows = {}
        for service in services:
            row = connection.execute(
                "SELECT entitlement_status, subscription_expires_at "
                "FROM group_service_access WHERE chat_id=? AND service=?",
                (chat_id, service),
            ).fetchone()
            if row is None or row["entitlement_status"] != "approved":
                raise EntitlementError(
                    "Both selected services must be approved for this group."
                )
            subscription_expiry = _parse_iso(row["subscription_expires_at"])
            if subscription_expiry is not None and subscription_expiry <= current:
                raise EntitlementError("An approved subscription has expired.")
            rows[service] = row
        for service in services:
            connection.execute(
                "UPDATE group_service_access SET activation_mode=?, test_expires_at=?, "
                "updated_by=?, updated_at=CURRENT_TIMESTAMP WHERE chat_id=? AND service=?",
                (mode, test_expiry, actor_id, chat_id, service),
            )
            _audit(
                connection, chat_id, service, actor_id,
                "service_activated" if mode == "active" else "test_activated",
                mode=mode, duration_seconds=test_duration_seconds,
            )
    return {"mode": mode, "test_expires_at": test_expiry}
