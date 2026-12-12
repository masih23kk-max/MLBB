"""Tests for customer order submission and owner-reviewed payment approval."""
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from app import database, order_management as orders


class OrderManagementTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.old_path = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp_dir.name) / "orders.sqlite3"
        database.initialize_database()
        self.owner = 987654321
        self.customer = 123456789
        self.chat = -1001234567890
        self.owner_patch = patch.object(orders, "OWNER_TELEGRAM_ID", self.owner)
        self.owner_patch.start()

    def tearDown(self):
        self.owner_patch.stop()
        database.DATABASE_PATH = self.old_path
        self.temp_dir.cleanup()

    def future_expiry(self):
        return datetime.now(timezone.utc) + timedelta(days=30)

    def make_submitted_order(self, services=("guard", "player")):
        order_id = orders.create_order(
            self.customer, self.chat, services, "monthly", 2500000, "IRT"
        )
        orders.submit_payment(order_id, self.customer, "telegram-file-id-123", "رسید پرداخت")
        return order_id

    def test_owner_managed_catalog_creates_orders_at_server_price(self):
        code = orders.create_plan(
            self.owner, "guard-month", "GUARD ماهانه", 30, 750000, "IRT", ("guard",)
        )
        self.assertEqual(code, "guard-month")
        self.assertEqual(
            orders.list_active_plans(),
            [{
                "plan_code": "guard-month",
                "title": "GUARD ماهانه",
                "duration_days": 30,
                "amount_minor": 750000,
                "currency": "IRT",
                "services": ["guard"],
            }],
        )
        order_id = orders.create_order_from_plan(
            self.customer, self.chat, "GUARD-MONTH"
        )
        with database.get_connection() as db:
            row = db.execute(
                "SELECT amount_minor, currency, plan_code, duration_days FROM purchase_orders WHERE id=?",
                (order_id,),
            ).fetchone()
            services = db.execute(
                "SELECT service FROM purchase_order_services WHERE order_id=?",
                (order_id,),
            ).fetchall()
        self.assertEqual(
            (row["amount_minor"], row["currency"], row["plan_code"], row["duration_days"]),
            (750000, "IRT", "guard-month", 30),
        )
        self.assertEqual([r["service"] for r in services], ["guard"])

    def test_duplicate_or_invalid_plan_codes_are_rejected(self):
        orders.create_plan(
            self.owner, "valid-plan", "پلن معتبر", 30, 5000, "IRT", ("guard",)
        )
        with self.assertRaises(orders.OrderError):
            orders.create_plan(
                self.owner, "valid-plan", "تکراری", 30, 6000, "IRT", ("guard",)
            )
        with self.assertRaises(ValueError):
            orders.create_plan(
                self.owner, "../invalid", "نامعتبر", 30, 6000, "IRT", ("guard",)
            )

    def test_only_owner_can_manage_catalog_and_inactive_plan_cannot_be_bought(self):
        with self.assertRaises(orders.OrderAuthorizationError):
            orders.create_plan(
                self.owner + 1, "test", "Test", 7, 1000, "IRT", ("player",)
            )
        orders.create_plan(
            self.owner, "player-week", "PLAYER هفتگی", 7, 100000, "IRT", ("player",)
        )
        orders.set_plan_active(self.owner, "player-week", False)
        self.assertEqual(orders.list_active_plans(), [])
        with self.assertRaises(orders.OrderError):
            orders.create_order_from_plan(self.customer, self.chat, "player-week")

    def test_customer_can_list_only_their_own_orders(self):
        first = orders.create_order(
            self.customer, self.chat, ("guard",), "guard30", 100000, "IRT"
        )
        orders.create_order(
            self.customer + 1, self.chat - 1, ("player",), "player30", 200000, "IRT"
        )
        listed = orders.list_customer_orders(self.customer)
        self.assertEqual([item["order_id"] for item in listed], [first])
        self.assertEqual(listed[0]["services"], ["guard"])
        self.assertEqual(listed[0]["status"], "pending_payment")

    def test_customer_can_cancel_only_their_unpaid_order(self):
        order_id = orders.create_order(
            self.customer, self.chat, ("guard",), "guard30", 100000, "IRT"
        )
        self.assertEqual(orders.cancel_order(order_id, self.customer), order_id)
        self.assertEqual(
            orders.list_customer_orders(self.customer)[0]["status"], "cancelled"
        )
        with self.assertRaises(orders.OrderAuthorizationError):
            orders.cancel_order(order_id, self.customer + 1)

    def test_customer_cannot_cancel_submitted_or_approved_orders(self):
        order_id = self.make_submitted_order(("guard",))
        with self.assertRaises(orders.OrderError):
            orders.cancel_order(order_id, self.customer)
        orders.review_payment(order_id, self.owner, True, self.future_expiry())
        with self.assertRaises(orders.OrderError):
            orders.cancel_order(order_id, self.customer)

    def test_order_creation_does_not_grant_entitlement(self):
        order_id = orders.create_order(
            self.customer, self.chat, ("guard",), "monthly", 100000, "IRT"
        )
        with database.get_connection() as db:
            order = db.execute("SELECT status FROM purchase_orders WHERE id=?", (order_id,)).fetchone()
            access = db.execute(
                "SELECT 1 FROM group_service_access WHERE chat_id=?", (self.chat,)
            ).fetchone()
        self.assertEqual(order["status"], "pending_payment")
        self.assertIsNone(access)

    def test_only_order_customer_can_submit_receipt(self):
        order_id = orders.create_order(
            self.customer, self.chat, ("guard",), "monthly", 100000, "IRT"
        )
        with self.assertRaises(orders.OrderAuthorizationError):
            orders.submit_payment(order_id, self.customer + 1, "file-id")

    def test_receipt_moves_order_to_submitted(self):
        order_id = self.make_submitted_order(("guard",))
        self.assertEqual(orders.list_pending_payments(self.owner)[0]["order_id"], order_id)
        with database.get_connection() as db:
            row = db.execute("SELECT status, receipt_file_id FROM payment_submissions").fetchone()
        self.assertEqual((row["status"], row["receipt_file_id"]), ("submitted", "telegram-file-id-123"))

    def test_order_accepts_only_one_payment_receipt(self):
        order_id = self.make_submitted_order(("guard",))
        with self.assertRaises(orders.OrderError):
            orders.submit_payment(order_id, self.customer, "second-receipt")
        with database.get_connection() as db:
            count = db.execute(
                "SELECT COUNT(*) AS total FROM payment_submissions WHERE order_id=?",
                (order_id,),
            ).fetchone()["total"]
        self.assertEqual(count, 1)

    def test_paid_approval_requires_explicit_expiry(self):
        order_id = self.make_submitted_order(("guard",))
        with self.assertRaises(ValueError):
            orders.review_payment(order_id, self.owner, True)

    def test_non_owner_cannot_review_or_list_payments(self):
        order_id = self.make_submitted_order(("guard",))
        with self.assertRaises(orders.OrderAuthorizationError):
            orders.review_payment(order_id, self.owner + 1, True)
        with self.assertRaises(orders.OrderAuthorizationError):
            orders.list_pending_payments(self.owner + 1)

    def test_approval_grants_only_ordered_services_and_does_not_activate(self):
        order_id = self.make_submitted_order(("guard",))
        result = orders.review_payment(order_id, self.owner, True, self.future_expiry())
        self.assertEqual(result["status"], "approved")
        with database.get_connection() as db:
            row = db.execute(
                "SELECT service, entitlement_status, activation_mode "
                "FROM group_service_access WHERE chat_id=?", (self.chat,)
            ).fetchall()
        self.assertEqual([tuple(r) for r in row], [("guard", "approved", "inactive")])

    def test_renewal_preserves_active_state_and_other_service(self):
        first_order = self.make_submitted_order(("guard",))
        first_expiry = self.future_expiry()
        orders.review_payment(first_order, self.owner, True, first_expiry)
        with database.get_connection() as db:
            db.execute(
                "UPDATE group_service_access SET activation_mode='active' "
                "WHERE chat_id=? AND service='guard'", (self.chat,)
            )
            db.execute(
                "INSERT INTO group_service_access "
                "(chat_id, service, entitlement_status, subscription_expires_at, "
                "activation_mode, test_expires_at, approved_by, updated_by) "
                "VALUES (?, 'player', 'approved', ?, 'active', NULL, ?, ?)",
                (self.chat, self.future_expiry().isoformat(), self.owner, self.owner),
            )
        renewal = self.make_submitted_order(("guard",))
        orders.review_payment(renewal, self.owner, True, self.future_expiry())
        with database.get_connection() as db:
            rows = db.execute(
                "SELECT service, activation_mode FROM group_service_access "
                "WHERE chat_id=? ORDER BY service", (self.chat,)
            ).fetchall()
        self.assertEqual(
            [tuple(row) for row in rows],
            [("guard", "active"), ("player", "active")],
        )
        with database.get_connection() as db:
            renewed = db.execute(
                "SELECT subscription_expires_at FROM group_service_access "
                "WHERE chat_id=? AND service='guard'", (self.chat,)
            ).fetchone()["subscription_expires_at"]
        self.assertGreater(
            datetime.fromisoformat(renewed), first_expiry + timedelta(days=29)
        )

    def test_expired_subscription_approval_does_not_auto_reactivate(self):
        first = self.make_submitted_order(("guard",))
        orders.review_payment(first, self.owner, True, self.future_expiry())
        with database.get_connection() as db:
            db.execute(
                "UPDATE group_service_access SET activation_mode='active', "
                "subscription_expires_at=? WHERE chat_id=? AND service='guard'",
                ((datetime.now(timezone.utc) - timedelta(days=1)).isoformat(), self.chat),
            )
        renewal = self.make_submitted_order(("guard",))
        orders.review_payment(renewal, self.owner, True, self.future_expiry())
        with database.get_connection() as db:
            row = db.execute(
                "SELECT activation_mode, subscription_expires_at FROM group_service_access "
                "WHERE chat_id=? AND service='guard'", (self.chat,)
            ).fetchone()
        self.assertEqual(row["activation_mode"], "inactive")
        self.assertGreater(
            datetime.fromisoformat(row["subscription_expires_at"]),
            datetime.now(timezone.utc) + timedelta(days=29),
        )

    def test_catalog_duration_can_approve_without_manual_expiry(self):
        orders.create_plan(
            self.owner, "short-test", "پلن آزمایشی", 14, 12345, "IRT", ("player",)
        )
        order_id = orders.create_order_from_plan(
            self.customer, self.chat, "short-test"
        )
        orders.submit_payment(order_id, self.customer, "receipt-file")
        result = orders.review_payment(order_id, self.owner, True)
        self.assertEqual(result["duration_days"], 14)
        with database.get_connection() as db:
            row = db.execute(
                "SELECT subscription_expires_at, activation_mode "
                "FROM group_service_access WHERE chat_id=? AND service='player'",
                (self.chat,),
            ).fetchone()
        self.assertEqual(row["activation_mode"], "inactive")
        self.assertGreater(
            datetime.fromisoformat(row["subscription_expires_at"]),
            datetime.now(timezone.utc) + timedelta(days=13),
        )

    def test_rejection_does_not_grant_entitlement(self):
        order_id = self.make_submitted_order(("player",))
        orders.review_payment(order_id, self.owner, False)
        with database.get_connection() as db:
            access = db.execute(
                "SELECT 1 FROM group_service_access WHERE chat_id=?", (self.chat,)
            ).fetchone()
            status = db.execute("SELECT status FROM purchase_orders WHERE id=?", (order_id,)).fetchone()
        self.assertIsNone(access)
        self.assertEqual(status["status"], "rejected")
        with database.get_connection() as db:
            audit = db.execute(
                "SELECT service, action, actor_id, details FROM group_service_audit "
                "WHERE chat_id=? ORDER BY id", (self.chat,)
            ).fetchall()
        self.assertEqual(
            [tuple(row) for row in audit],
            [("player", "payment_rejected", self.owner, "order_id=%s" % order_id)],
        )

    def test_approval_audits_each_ordered_service(self):
        order_id = self.make_submitted_order(("guard", "player"))
        orders.review_payment(order_id, self.owner, True, self.future_expiry())
        with database.get_connection() as db:
            audit = db.execute(
                "SELECT service, action, actor_id, details FROM group_service_audit "
                "WHERE chat_id=? ORDER BY service", (self.chat,)
            ).fetchall()
        self.assertEqual(
            [tuple(row) for row in audit],
            [
                ("guard", "payment_approved", self.owner, "order_id=%s" % order_id),
                ("player", "payment_approved", self.owner, "order_id=%s" % order_id),
            ],
        )

    def test_payment_cannot_be_reviewed_twice(self):
        order_id = self.make_submitted_order(("guard",))
        orders.review_payment(order_id, self.owner, True, self.future_expiry())
        with self.assertRaises(orders.OrderError):
            orders.review_payment(order_id, self.owner, False)

    def test_subscription_expiry_is_validated(self):
        order_id = self.make_submitted_order(("guard",))
        with self.assertRaises(ValueError):
            orders.review_payment(
                order_id, self.owner, True,
                subscription_expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
            )

    def test_invalid_order_values_are_rejected(self):
        with self.assertRaises(ValueError):
            orders.create_order(self.customer, self.chat, ("guard", "guard"), "monthly", 10, "IRT")
        with self.assertRaises(ValueError):
            orders.create_order(self.customer, self.chat, ("store",), "monthly", 10, "IRT")
        with self.assertRaises(ValueError):
            orders.create_order(self.customer, self.chat, ("guard",), "monthly", 0, "IRT")


if __name__ == "__main__":
    unittest.main()
