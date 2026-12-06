"""Tests for the private single-group access boundary."""
import unittest
from unittest.mock import patch

from app import group_access


class AllowedGroupTests(unittest.TestCase):
    def test_only_the_configured_group_is_allowed(self):
        with patch.object(group_access, "ALLOWED_GROUP_ID", -1001234567890):
            self.assertTrue(group_access.is_allowed_group(-1001234567890))
            self.assertFalse(group_access.is_allowed_group(-1009876543210))
            self.assertFalse(group_access.is_allowed_group(1234567890))

    def test_missing_group_id_denies_every_group(self):
        with patch.object(group_access, "ALLOWED_GROUP_ID", None):
            self.assertFalse(group_access.is_allowed_group(-1001234567890))
            self.assertFalse(group_access.is_allowed_group(-1009876543210))


if __name__ == "__main__":
    unittest.main()
