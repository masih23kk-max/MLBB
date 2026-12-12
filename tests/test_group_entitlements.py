"""Tests for owner-only per-group GUARD/PLAYER entitlements."""
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from app import database, group_entitlements as access


class GroupEntitlementTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_path = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp_dir.name) / "test.sqlite3"
        database.initialize_database()
        self.owner = 987654321
        self.chat = -1001234567890
        self.now = datetime(2026, 12, 12, 9, 0, tzinfo=timezone.utc)
        self.owner_patch = patch.object(access, "OWNER_TELEGRAM_ID", self.owner)
        self.owner_patch.start()

    def tearDown(self):
        self.owner_patch.stop()
        database.DATABASE_PATH = self.original_path
        self.temp_dir.cleanup()

    def test_approval_does_not_activate_service(self):
        access.approve_group_service(self.chat, "guard", self.owner, now=self.now)
        self.assertFalse(access.is_group_service_active(self.chat, "guard", self.now))
        with database.get_connection() as connection:
            row = connection.execute(
                "SELECT entitlement_status, activation_mode FROM group_service_access"
            ).fetchone()
        self.assertEqual(tuple(row), ("approved", "inactive"))

    def test_non_owner_cannot_approve_or_activate(self):
        with self.assertRaises(access.OwnerAuthorizationError):
            access.approve_group_service(self.chat, "guard", self.owner + 1)
        with self.assertRaises(access.OwnerAuthorizationError):
            access.activate_group_service(self.chat, "guard", self.owner + 1)

    def test_boolean_and_username_are_not_owner_ids(self):
        self.assertFalse(access.is_owner(True))
        self.assertFalse(access.is_owner("987654321"))
        self.assertFalse(access.is_owner(None))

    def test_normal_activation_requires_approved_entitlement(self):
        with self.assertRaises(access.EntitlementError):
            access.activate_group_service(self.chat, "player", self.owner, now=self.now)

    def test_guard_and_player_entitlements_are_independent(self):
        access.approve_group_service(self.chat, "guard", self.owner, now=self.now)
        access.approve_group_service(self.chat, "player", self.owner, now=self.now)
        access.activate_group_service(self.chat, "guard", self.owner, now=self.now)
        self.assertTrue(access.is_group_service_active(self.chat, "guard", self.now))
        self.assertFalse(access.is_group_service_active(self.chat, "player", self.now))

    def test_test_activation_expires_automatically(self):
        access.approve_group_service(self.chat, "player", self.owner, now=self.now)
        access.activate_group_service(
            self.chat, "player", self.owner, mode="test",
            test_duration_seconds=3600, now=self.now,
        )
        self.assertTrue(access.is_group_service_active(
            self.chat, "player", self.now + timedelta(minutes=59)
        ))
        self.assertFalse(access.is_group_service_active(
            self.chat, "player", self.now + timedelta(hours=1)
        ))

    def test_test_activation_does_not_change_subscription_expiry(self):
        subscription_expiry = self.now + timedelta(days=30)
        access.approve_group_service(
            self.chat, "guard", self.owner,
            expires_at=subscription_expiry, now=self.now,
        )
        access.activate_group_service(
            self.chat, "guard", self.owner, mode="test",
            test_duration_seconds=3600, now=self.now,
        )
        with database.get_connection() as connection:
            row = connection.execute(
                "SELECT subscription_expires_at FROM group_service_access"
            ).fetchone()
        self.assertEqual(row["subscription_expires_at"], subscription_expiry.isoformat(timespec="seconds"))

    def test_expired_subscription_cannot_be_activated(self):
        access.approve_group_service(
            self.chat, "guard", self.owner,
            expires_at=self.now - timedelta(seconds=1), now=self.now - timedelta(days=1),
        )
        with self.assertRaises(access.EntitlementError):
            access.activate_group_service(self.chat, "guard", self.owner, now=self.now)

    def test_deactivation_preserves_entitlement_and_group_settings(self):
        access.approve_group_service(self.chat, "guard", self.owner, now=self.now)
        with database.get_connection() as connection:
            connection.execute(
                "INSERT INTO group_settings (chat_id, setting_key, setting_value) "
                "VALUES (?, 'antilink_enabled', '1')", (self.chat,)
            )
        access.activate_group_service(self.chat, "guard", self.owner, now=self.now)
        access.deactivate_group_service(self.chat, "guard", self.owner)
        self.assertFalse(access.is_group_service_active(self.chat, "guard", self.now))
        with database.get_connection() as connection:
            setting = connection.execute(
                "SELECT setting_value FROM group_settings WHERE chat_id=? AND setting_key=?",
                (self.chat, "antilink_enabled"),
            ).fetchone()
            entitlement = connection.execute(
                "SELECT entitlement_status FROM group_service_access"
            ).fetchone()
        self.assertEqual(setting["setting_value"], "1")
        self.assertEqual(entitlement["entitlement_status"], "approved")

    def test_revocation_immediately_disables_service(self):
        access.approve_group_service(self.chat, "guard", self.owner, now=self.now)
        access.activate_group_service(self.chat, "guard", self.owner, now=self.now)
        access.revoke_group_service(self.chat, "guard", self.owner)
        self.assertFalse(access.is_group_service_active(self.chat, "guard", self.now))

    def test_owner_command_receipt_is_claimed_only_once(self):
        self.assertTrue(access.claim_owner_command(
            self.chat, 100, self.owner, "جفت فعال"
        ))
        self.assertFalse(access.claim_owner_command(
            self.chat, 100, self.owner, "جفت فعال"
        ))
        self.assertTrue(access.claim_owner_command(
            self.chat, 101, self.owner, "جفت فعال"
        ))


    def test_both_services_deactivate_together(self):
        access.approve_group_service(self.chat, "guard", self.owner, now=self.now)
        access.approve_group_service(self.chat, "player", self.owner, now=self.now)
        access.activate_group_services(
            self.chat, ("guard", "player"), self.owner, now=self.now
        )
        access.deactivate_group_services(
            self.chat, ("guard", "player"), self.owner
        )
        self.assertFalse(access.is_group_service_active(self.chat, "guard", self.now))
        self.assertFalse(access.is_group_service_active(self.chat, "player", self.now))
        with database.get_connection() as connection:
            rows = connection.execute(
                "SELECT service, action FROM group_service_audit "
                "WHERE action='service_deactivated' ORDER BY service"
            ).fetchall()
        self.assertEqual(
            [tuple(row) for row in rows],
            [("guard", "service_deactivated"), ("player", "service_deactivated")],
        )

    def test_both_services_deactivation_is_atomic_when_one_entitlement_is_missing(self):
        access.approve_group_service(self.chat, "guard", self.owner, now=self.now)
        access.activate_group_service(self.chat, "guard", self.owner, now=self.now)
        with self.assertRaises(access.EntitlementError):
            access.deactivate_group_services(
                self.chat, ("guard", "player"), self.owner
            )
        self.assertTrue(access.is_group_service_active(self.chat, "guard", self.now))

    def test_activation_audit_records_actor_and_service(self):
        access.approve_group_service(self.chat, "player", self.owner, now=self.now)
        access.activate_group_service(
            self.chat, "player", self.owner, mode="test",
            test_duration_seconds=7200, now=self.now,
        )
        with database.get_connection() as connection:
            rows = connection.execute(
                "SELECT actor_id, service, action, duration_seconds "
                "FROM group_service_audit ORDER BY id"
            ).fetchall()
        self.assertEqual(rows[-1]["actor_id"], self.owner)
        self.assertEqual(rows[-1]["service"], "player")
        self.assertEqual(rows[-1]["action"], "test_activated")
        self.assertEqual(rows[-1]["duration_seconds"], 7200)

    def test_activation_parser_supports_persian_and_ascii_digits(self):
        self.assertEqual(
            access.parse_owner_activation_command("مدت تست ۳ روز"),
            ("set_test_duration", None, 259200),
        )
        self.assertEqual(
            access.parse_owner_activation_command("مدت تست 2 ساعت"),
            ("set_test_duration", None, 7200),
        )
        self.assertEqual(
            access.parse_owner_activation_command("تست جفت فعال"),
            ("activate_both", None, "test"),
        )
        self.assertEqual(
            access.parse_owner_activation_command("جفت خاموش"),
            ("deactivate_both", None, None),
        )
        self.assertIsNone(access.parse_owner_activation_command("/add audio url title"))

    def test_test_duration_is_persisted_and_used_by_activation(self):
        access.approve_group_service(self.chat, 'guard', self.owner, now=self.now)
        access.set_test_duration(self.chat, self.owner, 3 * 86400)
        result = access.activate_group_service(self.chat, 'guard', self.owner, mode='test', now=self.now)
        self.assertEqual(result['test_expires_at'], (self.now + timedelta(days=3)).isoformat(timespec='seconds'))
        self.assertEqual(access.get_test_duration(self.chat), 3 * 86400)

    def test_both_services_activation_is_atomic(self):
        access.approve_group_service(self.chat, 'guard', self.owner, now=self.now)
        with self.assertRaises(access.EntitlementError):
            access.activate_group_services(self.chat, ('guard', 'player'), self.owner, now=self.now)
        self.assertFalse(access.is_group_service_active(self.chat, 'guard', self.now))
        self.assertFalse(access.is_group_service_active(self.chat, 'player', self.now))

    def test_both_services_activate_together_when_both_approved(self):
        access.approve_group_service(self.chat, 'guard', self.owner, now=self.now)
        access.approve_group_service(self.chat, 'player', self.owner, now=self.now)
        access.activate_group_services(self.chat, ('guard', 'player'), self.owner, now=self.now)
        self.assertTrue(access.is_group_service_active(self.chat, 'guard', self.now))
        self.assertTrue(access.is_group_service_active(self.chat, 'player', self.now))

    def test_test_duration_is_bounded(self):
        with self.assertRaises(ValueError):
            access.parse_owner_activation_command("مدت تست 0 روز")
        with self.assertRaises(ValueError):
            access.parse_owner_activation_command("مدت تست 366 روز")
        with self.assertRaises(ValueError):
            access.activate_group_service(
                self.chat, "guard", self.owner, mode="test",
                test_duration_seconds=366 * 86400, now=self.now,
            )


if __name__ == "__main__":
    unittest.main()
