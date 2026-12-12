"""Customer purchase orders and owner-reviewed payment receipts.

The module stores Telegram file IDs rather than downloading customer receipts.
Payment approval and entitlement creation happen in one SQLite transaction.
"""
from datetime import datetime, timedelta, timezone
import re
import sqlite3

from app.config import OWNER_TELEGRAM_ID
from app.database import get_connection


_SERVICES = frozenset(("guard", "player"))
_CURRENCIES = frozenset(("IRR", "IRT", "USD"))


class OrderError(ValueError):
    """Raised for invalid order or payment state transitions."""


class OrderAuthorizationError(PermissionError):
    """Raised when a customer or owner attempts an unauthorized operation."""


def _require_owner(actor_id):
    if OWNER_TELEGRAM_ID is None or type(actor_id) is not int or actor_id != OWNER_TELEGRAM_ID:
        raise OrderAuthorizationError("Only the configured platform owner may review payments.")


def _validate_chat_id(chat_id):
    if type(chat_id) is not int or chat_id >= 0:
        raise ValueError("chat_id must be a negative Telegram group ID")


def _validate_services(services):
    services = tuple(services)
    result = tuple(sorted(set(services)))
    if not result or len(result) != len(services) or any(s not in _SERVICES for s in result):
        raise ValueError("services must contain unique guard/player values")
    return result


def create_order(customer_id, chat_id, services, plan_code, amount_minor, currency):
    """Create a pending order; this does not grant access or activate bots."""
    if type(customer_id) is not int or customer_id <= 0:
        raise ValueError("customer_id must be a positive Telegram user ID")
    _validate_chat_id(chat_id)
    services = _validate_services(services)
    if not isinstance(plan_code, str):
        raise ValueError("plan_code must contain 1-64 lowercase letters, digits, hyphens, or underscores")
    plan_code = plan_code.strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", plan_code):
        raise ValueError("plan_code must contain 1-64 lowercase letters, digits, hyphens, or underscores")
    if type(amount_minor) is not int or amount_minor <= 0:
        raise ValueError("amount_minor must be a positive integer")
    currency = str(currency).upper()
    if currency not in _CURRENCIES:
        raise ValueError("currency must be IRR, IRT, or USD")
    with get_connection() as connection:
        connection.execute(
            "INSERT OR IGNORE INTO groups (chat_id, title) VALUES (?, '')", (chat_id,)
        )
        cursor = connection.execute(
            "INSERT INTO purchase_orders "
            "(customer_id, chat_id, plan_code, amount_minor, currency) "
            "VALUES (?, ?, ?, ?, ?)",
            (customer_id, chat_id, plan_code.strip(), amount_minor, currency),
        )
        order_id = cursor.lastrowid
        connection.executemany(
            "INSERT INTO purchase_order_services (order_id, service) VALUES (?, ?)",
            [(order_id, service) for service in services],
        )
    return order_id


def submit_payment(order_id, customer_id, receipt_file_id, customer_note=None):
    """Attach a Telegram receipt file ID to the customer's own pending order."""
    if type(order_id) is not int or order_id <= 0:
        raise ValueError("order_id must be a positive integer")
    if type(customer_id) is not int or customer_id <= 0:
        raise ValueError("customer_id must be a positive Telegram user ID")
    if not isinstance(receipt_file_id, str) or not receipt_file_id.strip() or len(receipt_file_id) > 512:
        raise ValueError("receipt_file_id must contain 1-512 characters")
    if customer_note is not None and (not isinstance(customer_note, str) or len(customer_note) > 1000):
        raise ValueError("customer_note must be at most 1000 characters")
    with get_connection() as connection:
        order = connection.execute(
            "SELECT customer_id FROM purchase_orders WHERE id=?", (order_id,)
        ).fetchone()
        if order is None or order["customer_id"] != customer_id:
            raise OrderAuthorizationError("Order not found for this customer.")
        claimed = connection.execute(
            "UPDATE purchase_orders SET status='submitted', updated_at=CURRENT_TIMESTAMP "
            "WHERE id=? AND customer_id=? AND status='pending_payment'",
            (order_id, customer_id),
        )
        if claimed.rowcount != 1:
            raise OrderError("This order is not waiting for a payment receipt.")
        cursor = connection.execute(
            "INSERT INTO payment_submissions "
            "(order_id, customer_id, receipt_file_id, customer_note) VALUES (?, ?, ?, ?)",
            (order_id, customer_id, receipt_file_id.strip(), customer_note),
        )
    return cursor.lastrowid


def list_pending_payments(actor_id):
    """Return submitted orders for the owner review queue."""
    _require_owner(actor_id)
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT o.id AS order_id, o.customer_id, o.chat_id, o.plan_code, "
            "o.duration_days, o.amount_minor, o.currency, o.created_at, p.id AS payment_id, "
            "p.receipt_file_id, p.customer_note, p.created_at AS submitted_at "
            "FROM purchase_orders o JOIN payment_submissions p ON p.order_id=o.id "
            "WHERE o.status='submitted' AND p.status='submitted' "
            "ORDER BY p.id"
        ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["services"] = [
                r["service"] for r in connection.execute(
                    "SELECT service FROM purchase_order_services WHERE order_id=? ORDER BY service",
                    (item["order_id"],),
                ).fetchall()
            ]
            result.append(item)
    return result


def review_payment(order_id, actor_id, approve, subscription_expires_at=None):
    """Owner approves/rejects a submitted receipt; approval grants entitlement only."""
    _require_owner(actor_id)
    if type(order_id) is not int or order_id <= 0:
        raise ValueError("order_id must be a positive integer")
    if type(approve) is not bool:
        raise ValueError("approve must be a boolean")
    with get_connection() as connection:
        order = connection.execute(
            "SELECT customer_id, chat_id, status, duration_days FROM purchase_orders WHERE id=?",
            (order_id,),
        ).fetchone()
        if order is None:
            raise OrderError("Order does not exist.")
        duration_delta = None
        if approve:
            if subscription_expires_at is None:
                if order["duration_days"] is None:
                    raise ValueError("A subscription duration or explicit expiry is required for paid approval.")
                duration_delta = timedelta(days=order["duration_days"])
            else:
                if not isinstance(subscription_expires_at, datetime) or subscription_expires_at.tzinfo is None:
                    raise ValueError("subscription_expires_at must be a timezone-aware datetime")
                requested_expiry = subscription_expires_at.astimezone(timezone.utc)
                now = datetime.now(timezone.utc)
                if requested_expiry <= now:
                    raise ValueError("subscription expiry must be in the future")
                duration_delta = requested_expiry - now
        if order["status"] != "submitted":
            raise OrderError("Only submitted payments can be reviewed.")
        payment = connection.execute(
            "SELECT id FROM payment_submissions WHERE order_id=? AND status='submitted' "
            "ORDER BY id DESC LIMIT 1", (order_id,)
        ).fetchone()
        if payment is None:
            raise OrderError("No pending receipt exists for this order.")
        services = [
            row["service"] for row in connection.execute(
                "SELECT service FROM purchase_order_services WHERE order_id=? ORDER BY service",
                (order_id,),
            ).fetchall()
        ]
        if not services:
            raise OrderError("Order has no services.")
        status = "approved" if approve else "rejected"
        claimed = connection.execute(
            "UPDATE purchase_orders SET status=?, reviewed_by=?, reviewed_at=CURRENT_TIMESTAMP, "
            "updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='submitted'",
            (status, actor_id, order_id),
        )
        if claimed.rowcount != 1:
            raise OrderError("This payment has already been reviewed.")
        reviewed = connection.execute(
            "UPDATE payment_submissions SET status=?, reviewed_by=?, reviewed_at=CURRENT_TIMESTAMP "
            "WHERE id=? AND status='submitted'",
            (status, actor_id, payment["id"]),
        )
        if reviewed.rowcount != 1:
            raise OrderError("The pending receipt has already been reviewed.")
        if approve:
            connection.execute(
                "INSERT OR IGNORE INTO groups (chat_id, title) VALUES (?, '')",
                (order["chat_id"],),
            )
            for service in services:
                current = connection.execute(
                    "SELECT entitlement_status, activation_mode, subscription_expires_at, test_expires_at "
                    "FROM group_service_access WHERE chat_id=? AND service=?",
                    (order["chat_id"], service),
                ).fetchone()
                now = datetime.now(timezone.utc)
                base_expiry = now
                activation_mode = "inactive"
                test_expires_at = None
                if current is not None:
                    if current["subscription_expires_at"]:
                        previous_expiry = datetime.fromisoformat(
                            current["subscription_expires_at"]
                        )
                        if previous_expiry.tzinfo is None:
                            previous_expiry = previous_expiry.replace(tzinfo=timezone.utc)
                        previous_expiry = previous_expiry.astimezone(timezone.utc)
                        if previous_expiry > base_expiry:
                            base_expiry = previous_expiry
                    if (
                        current["entitlement_status"] == "approved"
                        and current["activation_mode"] == "active"
                        and current["subscription_expires_at"]
                        and previous_expiry > now
                    ):
                        activation_mode = "active"
                    elif (
                        current["entitlement_status"] == "approved"
                        and current["activation_mode"] == "test"
                        and current["test_expires_at"]
                    ):
                        test_expiry = datetime.fromisoformat(current["test_expires_at"])
                        if test_expiry.tzinfo is None:
                            test_expiry = test_expiry.replace(tzinfo=timezone.utc)
                        if test_expiry.astimezone(timezone.utc) > now:
                            activation_mode = "test"
                            test_expires_at = current["test_expires_at"]
                service_expiry_text = (base_expiry + duration_delta).isoformat(timespec="seconds")
                connection.execute(
                    "INSERT INTO group_service_access "
                    "(chat_id, service, entitlement_status, subscription_expires_at, "
                    "activation_mode, test_expires_at, approved_by, updated_by, updated_at) "
                    "VALUES (?, ?, 'approved', ?, ?, ?, ?, ?, CURRENT_TIMESTAMP) "
                    "ON CONFLICT(chat_id, service) DO UPDATE SET "
                    "entitlement_status='approved', subscription_expires_at=excluded.subscription_expires_at, "
                    "activation_mode=excluded.activation_mode, test_expires_at=excluded.test_expires_at, "
                    "approved_by=excluded.approved_by, updated_by=excluded.updated_by, "
                    "updated_at=CURRENT_TIMESTAMP",
                    (
                        order["chat_id"], service, service_expiry_text,
                        activation_mode, test_expires_at, actor_id, actor_id,
                    ),
                )
                connection.execute(
                    "INSERT INTO group_service_audit "
                    "(chat_id, service, actor_id, action, details) "
                    "VALUES (?, ?, ?, 'payment_approved', ?)",
                    (order["chat_id"], service, actor_id, "order_id=%s" % order_id),
                )
        else:
            for service in services:
                connection.execute(
                    "INSERT INTO group_service_audit "
                    "(chat_id, service, actor_id, action, details) "
                    "VALUES (?, ?, ?, 'payment_rejected', ?)",
                    (order["chat_id"], service, actor_id, "order_id=%s" % order_id),
                )
    return {
        "order_id": order_id, "status": status, "chat_id": order["chat_id"],
        "services": services,
        "duration_days": order["duration_days"] or (
            int(duration_delta.total_seconds() / 86400 + 0.5) if duration_delta else None
        ),
    }


def create_plan(actor_id, plan_code, title, duration_days, amount_minor, currency, services):
    """Create a priced catalog plan; only the configured owner can manage plans."""
    _require_owner(actor_id)
    if not isinstance(plan_code, str):
        raise ValueError("plan_code must contain 1-64 lowercase letters, digits, hyphens, or underscores")
    plan_code = plan_code.strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", plan_code):
        raise ValueError("plan_code must contain 1-64 lowercase letters, digits, hyphens, or underscores")
    if not isinstance(title, str) or not title.strip() or len(title.strip()) > 100:
        raise ValueError("title must contain 1-100 characters")
    if type(duration_days) is not int or not 1 <= duration_days <= 3650:
        raise ValueError("duration_days must be between 1 and 3650")
    if type(amount_minor) is not int or amount_minor <= 0:
        raise ValueError("amount_minor must be a positive integer")
    currency = str(currency).upper()
    if currency not in _CURRENCIES:
        raise ValueError("currency must be IRR, IRT, or USD")
    services = _validate_services(services)
    try:
        with get_connection() as connection:
            connection.execute(
                "INSERT INTO plan_catalog (plan_code, title, duration_days, amount_minor, currency) "
                "VALUES (?, ?, ?, ?, ?)",
                (plan_code, title.strip(), duration_days, amount_minor, currency),
            )
            connection.executemany(
                "INSERT INTO plan_catalog_services (plan_code, service) VALUES (?, ?)",
                [(plan_code, service) for service in services],
            )
    except sqlite3.IntegrityError as exc:
        raise OrderError("Plan code already exists or violates catalog constraints.") from exc
    return plan_code


def set_plan_active(actor_id, plan_code, active):
    """Enable or disable a catalog plan without changing existing orders."""
    _require_owner(actor_id)
    if type(active) is not bool:
        raise ValueError("active must be a boolean")
    if not isinstance(plan_code, str) or not plan_code.strip():
        raise ValueError("plan_code is required")
    with get_connection() as connection:
        cursor = connection.execute(
            "UPDATE plan_catalog SET is_active=? WHERE plan_code=?",
            (1 if active else 0, plan_code.strip().lower()),
        )
        if cursor.rowcount != 1:
            raise OrderError("Plan does not exist.")
    return active


def list_active_plans():
    """Return public catalog entries with their configured prices and services."""
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT plan_code, title, duration_days, amount_minor, currency "
            "FROM plan_catalog WHERE is_active=1 ORDER BY amount_minor, plan_code"
        ).fetchall()
        plans = []
        for row in rows:
            item = dict(row)
            item["services"] = [
                entry["service"] for entry in connection.execute(
                    "SELECT service FROM plan_catalog_services WHERE plan_code=? ORDER BY service",
                    (item["plan_code"],),
                ).fetchall()
            ]
            plans.append(item)
    return plans


def create_order_from_plan(customer_id, chat_id, plan_code):
    """Create an order from the current active catalog price, never client input."""
    if type(customer_id) is not int or customer_id <= 0:
        raise ValueError("customer_id must be a positive Telegram user ID")
    _validate_chat_id(chat_id)
    if not isinstance(plan_code, str) or not plan_code.strip():
        raise ValueError("plan_code is required")
    normalized_code = plan_code.strip().lower()
    with get_connection() as connection:
        plan = connection.execute(
            "SELECT plan_code, duration_days, amount_minor, currency FROM plan_catalog "
            "WHERE plan_code=? AND is_active=1",
            (normalized_code,),
        ).fetchone()
        if plan is None:
            raise OrderError("Plan does not exist or is not currently available.")
        services = [
            row["service"] for row in connection.execute(
                "SELECT service FROM plan_catalog_services WHERE plan_code=? ORDER BY service",
                (normalized_code,),
            ).fetchall()
        ]
        if not services:
            raise OrderError("Plan has no services configured.")
        connection.execute(
            "INSERT OR IGNORE INTO groups (chat_id, title) VALUES (?, '')", (chat_id,)
        )
        cursor = connection.execute(
            "INSERT INTO purchase_orders "
            "(customer_id, chat_id, plan_code, duration_days, amount_minor, currency) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (customer_id, chat_id, plan["plan_code"], plan["duration_days"], plan["amount_minor"], plan["currency"]),
        )
        order_id = cursor.lastrowid
        connection.executemany(
            "INSERT INTO purchase_order_services (order_id, service) VALUES (?, ?)",
            [(order_id, service) for service in services],
        )
    return order_id


def list_customer_orders(customer_id, limit=10):
    """List the most recent orders belonging to one Telegram customer."""
    if type(customer_id) is not int or customer_id <= 0:
        raise ValueError("customer_id must be a positive Telegram user ID")
    if type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError("limit must be between 1 and 50")
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT id AS order_id, chat_id, plan_code, duration_days, amount_minor, "
            "currency, status, created_at FROM purchase_orders "
            "WHERE customer_id=? ORDER BY id DESC LIMIT ?",
            (customer_id, limit),
        ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["services"] = [
                entry["service"] for entry in connection.execute(
                    "SELECT service FROM purchase_order_services "
                    "WHERE order_id=? ORDER BY service",
                    (item["order_id"],),
                ).fetchall()
            ]
            result.append(item)
    return result


def cancel_order(order_id, customer_id):
    """Cancel only an unpaid order owned by the requesting customer."""
    if type(order_id) is not int or order_id <= 0:
        raise ValueError("order_id must be a positive integer")
    if type(customer_id) is not int or customer_id <= 0:
        raise ValueError("customer_id must be a positive Telegram user ID")
    with get_connection() as connection:
        cursor = connection.execute(
            "UPDATE purchase_orders SET status='cancelled', updated_at=CURRENT_TIMESTAMP "
            "WHERE id=? AND customer_id=? AND status='pending_payment'",
            (order_id, customer_id),
        )
        if cursor.rowcount != 1:
            row = connection.execute(
                "SELECT customer_id, status FROM purchase_orders WHERE id=?",
                (order_id,),
            ).fetchone()
            if row is None or row["customer_id"] != customer_id:
                raise OrderAuthorizationError("Order not found for this customer.")
            raise OrderError("Only an unpaid order can be cancelled.")
    return order_id
