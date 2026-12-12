"""Tests for MLBB GUARD persistent settings, warnings, and spam detection."""
import tempfile
from contextlib import contextmanager
import unittest
from unittest import mock
from pathlib import Path

from app import database
from app import guard_storage


class GuardStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_path = database.DATABASE_PATH
        database.DATABASE_PATH = Path(self.temp_dir.name) / "guard.sqlite3"
        database.initialize_database()

    def tearDown(self):
        database.DATABASE_PATH = self.original_path
        self.temp_dir.cleanup()

    def test_ensuring_unchanged_group_uses_read_only_sql(self):
        guard_storage.ensure_group(100, "Stable title")
        statements = []
        original_get_connection = guard_storage.get_connection

        @contextmanager
        def tracking_connection():
            with original_get_connection() as connection:
                class ConnectionProxy:
                    def execute(self, sql, parameters=()):
                        statements.append(sql.lstrip().split(None, 1)[0].upper())
                        return connection.execute(sql, parameters)
                yield ConnectionProxy()

        with mock.patch.object(
            guard_storage, "get_connection", side_effect=tracking_connection
        ):
            guard_storage.ensure_group(100, "Stable title")

        self.assertEqual(statements, ["SELECT", "SELECT"])

    def test_group_settings_are_independent(self):
        guard_storage.ensure_group(100, "Group A")
        guard_storage.ensure_group(200, "Group B")
        guard_storage.set_setting(100, "antilink_enabled", "1")
        self.assertEqual(guard_storage.get_setting(100, "antilink_enabled"), "1")
        self.assertEqual(guard_storage.get_setting(200, "antilink_enabled"), "0")
        self.assertEqual(guard_storage.get_setting(100, "welcome_enabled"), "1")
        guard_storage.set_setting(100, "welcome_enabled", "0")
        self.assertEqual(guard_storage.get_setting(100, "welcome_enabled"), "0")
        self.assertEqual(guard_storage.get_setting(200, "welcome_enabled"), "1")

    def test_warning_count_is_scoped_to_group_and_user(self):
        guard_storage.ensure_group(100, "Group A")
        guard_storage.add_warning(100, 55, 9, "test reason")
        guard_storage.add_warning(100, 55, 9, "another reason")
        self.assertEqual(guard_storage.count_warnings(100, 55), 2)
        self.assertEqual(guard_storage.count_warnings(200, 55), 0)

    def test_warning_history_and_clear_are_scoped_to_group_and_user(self):
        guard_storage.ensure_group(100, "Group A")
        guard_storage.add_warning(100, 55, 9, "first")
        guard_storage.add_warning(100, 55, 9, "second")
        history = guard_storage.get_warning_history(100, 55, limit=1)
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["reason"], "second")
        self.assertEqual(guard_storage.clear_warnings(100, 55), 2)
        self.assertEqual(guard_storage.count_warnings(100, 55), 0)

    def test_warning_history_limit_is_bounded(self):
        guard_storage.ensure_group(100, "Group A")
        for index in range(25):
            guard_storage.add_warning(100, 55, 9, "reason {}".format(index))
        self.assertEqual(len(guard_storage.get_warning_history(100, 55, limit=-1)), 1)
        self.assertEqual(len(guard_storage.get_warning_history(100, 55, limit=999)), 20)

    def test_blocked_word_list_limit_is_bounded(self):
        guard_storage.ensure_group(100, "Group A")
        for index in range(3):
            guard_storage.add_blocked_word(100, "blocked{}".format(index), 9)
        self.assertEqual(len(guard_storage.list_blocked_words(100, limit=-1)), 1)
        self.assertEqual(len(guard_storage.list_blocked_words(100, limit=9999)), 3)

    def test_warning_limit_default_and_per_group_override(self):
        guard_storage.ensure_group(100, "Group A")
        guard_storage.ensure_group(200, "Group B")
        self.assertEqual(guard_storage.get_setting(100, "warning_limit"), "3")
        guard_storage.set_setting(100, "warning_limit", "5")
        self.assertEqual(guard_storage.get_setting(100, "warning_limit"), "5")
        self.assertEqual(guard_storage.get_setting(200, "warning_limit"), "3")

    def test_set_setting_rejects_unknown_setting_keys(self):
        guard_storage.ensure_group(100, "Group A")
        with self.assertRaises(ValueError):
            guard_storage.set_setting(100, "unexpected_setting", "1")
        self.assertIsNone(guard_storage.get_setting(100, "unexpected_setting"))

    def test_set_setting_rejects_invalid_boolean_values(self):
        guard_storage.ensure_group(100, "Group A")
        with self.assertRaises(ValueError):
            guard_storage.set_setting(100, "antilink_enabled", "yes")
        self.assertEqual(guard_storage.get_setting(100, "antilink_enabled"), "0")

    def test_set_setting_rejects_invalid_warning_limits(self):
        guard_storage.ensure_group(100, "Group A")
        for value in ("1", "11", "three", ""):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    guard_storage.set_setting(100, "warning_limit", value)
        self.assertEqual(guard_storage.get_setting(100, "warning_limit"), "3")

    def test_blocked_words_are_scoped_to_group_and_normalized(self):
        guard_storage.ensure_group(100, "Group A")
        guard_storage.ensure_group(200, "Group B")
        self.assertTrue(guard_storage.add_blocked_word(100, "کلمه ممنوع", 9))
        self.assertFalse(guard_storage.add_blocked_word(100, "کلمه ممنوع", 9))
        self.assertEqual(guard_storage.list_blocked_words(100), ["کلمه ممنوع"])
        self.assertEqual(guard_storage.list_blocked_words(200), [])
        self.assertTrue(guard_storage.remove_blocked_word(100, "کلمه ممنوع"))
        self.assertEqual(guard_storage.list_blocked_words(100), [])

    def test_moderation_log_and_stats_are_scoped_to_group(self):
        guard_storage.ensure_group(100, "Group A")
        guard_storage.ensure_group(200, "Group B")
        guard_storage.log_action(100, 9, 55, "mute", "10m")
        guard_storage.log_action(100, 9, 56, "ban", "permanent")
        guard_storage.log_action(200, 8, 77, "warn", "reason")
        self.assertEqual(len(guard_storage.get_moderation_log(100, limit=1)), 1)
        self.assertEqual(guard_storage.get_moderation_log(100, limit=1)[0]["action"], "ban")
        stats = guard_storage.get_group_stats(100)
        self.assertEqual(stats["actions"], 2)
        self.assertEqual(stats["warnings"], 0)
        self.assertEqual(stats["blocked_words"], 0)

    def test_antispam_detects_repeated_message_for_same_user_and_group(self):
        guard_storage.ensure_group(100, "Group A")
        self.assertIsNone(guard_storage.record_message(100, 55, "hello", now=1000))
        self.assertEqual(guard_storage.record_message(100, 55, " hello ", now=1005),
                         "duplicate")
        self.assertIsNone(guard_storage.record_message(200, 55, "hello", now=1005))

    def test_antispam_normalizes_arabic_persian_letter_variants(self):
        guard_storage.ensure_group(100, "Group A")
        self.assertIsNone(guard_storage.record_message(100, 55, "علي", now=1500))
        self.assertEqual(
            guard_storage.record_message(100, 55, "علی", now=1505),
            "duplicate",
        )

    def test_antispam_detects_message_flood(self):
        guard_storage.ensure_group(100, "Group A")
        for index in range(6):
            result = guard_storage.record_message(100, 55, "message {}".format(index),
                                                  now=2000 + index)
            self.assertIsNone(result)
        self.assertEqual(guard_storage.record_message(100, 55, "seventh",
                                                       now=2006), "flood")

    def test_message_history_expires(self):
        guard_storage.ensure_group(100, "Group A")
        guard_storage.record_message(100, 55, "hello", now=1000)
        self.assertIsNone(guard_storage.record_message(100, 55, "hello", now=1040))


    def test_antispam_history_is_isolated_by_user(self):
        guard_storage.ensure_group(100, "Group A")
        self.assertIsNone(guard_storage.record_message(100, 55, "same", now=3000))
        self.assertIsNone(guard_storage.record_message(100, 56, "same", now=3001))

    def test_antispam_cleanup_removes_records_older_than_sixty_seconds(self):
        guard_storage.ensure_group(100, "Group A")
        guard_storage.record_message(100, 55, "old", now=4000)
        guard_storage.record_message(100, 56, "recent", now=4050)
        guard_storage.record_message(100, 57, "trigger cleanup", now=4061)
        with database.get_connection() as connection:
            rows = connection.execute(
                "SELECT user_id FROM recent_messages ORDER BY user_id"
            ).fetchall()
        self.assertEqual([row["user_id"] for row in rows], [56, 57])

    def test_antispam_ignores_and_cleans_future_timestamps(self):
        guard_storage.ensure_group(100, "Group A")
        guard_storage.record_message(100, 55, "future", now=5000)
        # Simulate the system clock moving backwards.
        self.assertIsNone(
            guard_storage.record_message(100, 55, "future", now=4900)
        )
        with database.get_connection() as connection:
            rows = connection.execute(
                "SELECT created_at FROM recent_messages WHERE chat_id = ?",
                (100,),
            ).fetchall()
        self.assertEqual([row["created_at"] for row in rows], [4900.0])

    def test_antispam_future_messages_do_not_trigger_flood(self):
        guard_storage.ensure_group(100, "Group A")
        for index in range(6):
            guard_storage.record_message(
                100, 55, "future {}".format(index), now=6000 + index
            )
        self.assertIsNone(
            guard_storage.record_message(100, 55, "current", now=5900)
        )


    def test_ensuring_existing_group_preserves_settings_and_updates_title(self):
        guard_storage.ensure_group(100, "Old title")
        guard_storage.set_setting(100, "antilink_enabled", "1")
        guard_storage.ensure_group(100, "Updated title")
        self.assertEqual(guard_storage.get_setting(100, "antilink_enabled"), "1")
        with database.get_connection() as connection:
            row = connection.execute(
                "SELECT title FROM groups WHERE chat_id = ?", (100,)
            ).fetchone()
        self.assertEqual(row["title"], "Updated title")

    def test_readding_group_preserves_settings_warnings_and_moderation_history(self):
        chat_id = -1001234567890
        guard_storage.ensure_group(chat_id, "Private group")
        guard_storage.set_setting(chat_id, "antilink_enabled", "1")
        guard_storage.add_warning(chat_id, 501, 900, "first warning")
        guard_storage.log_action(chat_id, 900, 501, "warn", "first warning")
        guard_storage.add_blocked_word(chat_id, "عبارت ممنوع", 900)

        # A later my_chat_member update after the bot is re-added calls
        # ensure_group again. It must not reset the existing group data.
        guard_storage.ensure_group(chat_id, "Private group renamed")

        self.assertEqual(
            guard_storage.get_setting(chat_id, "antilink_enabled"), "1"
        )
        self.assertEqual(guard_storage.count_warnings(chat_id, 501), 1)
        self.assertEqual(
            guard_storage.get_warning_history(chat_id, 501)[0]["reason"],
            "first warning",
        )
        self.assertEqual(
            guard_storage.list_blocked_words(chat_id), ["عبارت ممنوع"]
        )
        self.assertEqual(
            guard_storage.get_moderation_log(chat_id)[0]["action"], "warn"
        )
        with database.get_connection() as connection:
            group = connection.execute(
                "SELECT title FROM groups WHERE chat_id = ?", (chat_id,)
            ).fetchone()
        self.assertEqual(group["title"], "Private group renamed")

    def test_blocked_word_uniqueness_is_case_and_normalization_safe(self):
        guard_storage.ensure_group(100, "Group A")
        self.assertTrue(guard_storage.add_blocked_word(100, "TestWord", 9))
        self.assertFalse(guard_storage.add_blocked_word(100, "testword", 9))
        self.assertEqual(guard_storage.list_blocked_words(100), ["TestWord"])

if __name__ == "__main__":
    unittest.main()
