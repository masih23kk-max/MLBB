"""Static parity checks for command inventories during the aiogram 3 migration."""
import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _command_inventory(path, version):
    source = (ROOT / path).read_text(encoding="utf-8")
    if version == 2:
        pattern = r"@dispatcher\.message_handler\(commands=\[(.*?)\]\)"
    else:
        pattern = r"@router\.message\(Command\((.*?)\)\)"
    blocks = re.findall(pattern, source, flags=re.DOTALL)
    return {
        command
        for block in blocks
        for command in re.findall(r"""["']([a-z_]+)["']""", block)
    }


class Aiogram3CommandInventoryTests(unittest.TestCase):
    def test_guard_command_inventory_is_preserved(self):
        legacy = _command_inventory("app/guard_bot.py", 2)
        migrated = _command_inventory("app/guard_router_v3.py", 3)
        self.assertEqual(legacy - migrated, set(), "GUARD commands missing from v3")
        self.assertEqual(migrated - legacy, set(), "Unexpected GUARD v3 commands")

    def test_player_command_inventory_is_preserved(self):
        legacy = _command_inventory("app/player_bot.py", 2)
        migrated = _command_inventory("app/player_router_v3.py", 3)
        self.assertEqual(legacy - migrated, set(), "PLAYER commands missing from v3")
        self.assertEqual(migrated - legacy, set(), "Unexpected PLAYER v3 commands")

    def test_guard_membership_and_automatic_moderation_routes_exist(self):
        source = (ROOT / "app/guard_router_v3.py").read_text(encoding="utf-8")
        self.assertIn("@router.message(F.new_chat_members)", source)
        self.assertIn("@router.my_chat_member()", source)
        self.assertIn("@router.message(F.text)", source)
        self.assertIn("F.content_type.in_(", source)


if __name__ == "__main__":
    unittest.main()
