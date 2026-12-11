"""Static command parity checks between legacy and isolated aiogram 3 Routers."""
import ast
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _string_values(node):
    if isinstance(node, (ast.List, ast.Tuple)):
        return {
            item.value
            for item in node.elts
            if isinstance(item, ast.Constant) and isinstance(item.value, str)
        }
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    return set()


def _legacy_commands(path):
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    commands = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorator in node.decorator_list:
            if not isinstance(decorator, ast.Call):
                continue
            func = decorator.func
            if not (
                isinstance(func, ast.Attribute)
                and func.attr == "message_handler"
            ):
                continue
            for keyword in decorator.keywords:
                if keyword.arg == "commands":
                    commands.update(_string_values(keyword.value))
    return commands


def _router_v3_commands(path):
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    commands = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorator in node.decorator_list:
            if not isinstance(decorator, ast.Call):
                continue
            func = decorator.func
            if not (
                isinstance(func, ast.Attribute)
                and func.attr == "message"
            ):
                continue
            for argument in decorator.args:
                if (
                    isinstance(argument, ast.Call)
                    and isinstance(argument.func, ast.Name)
                    and argument.func.id == "Command"
                ):
                    for value in argument.args:
                        commands.update(_string_values(value))
                    for keyword in argument.keywords:
                        if keyword.arg == "commands":
                            commands.update(_string_values(keyword.value))
    return commands


class Aiogram3CommandParityTests(unittest.TestCase):
    def assert_command_parity(self, legacy_path, router_path):
        legacy = _legacy_commands(legacy_path)
        migrated = _router_v3_commands(router_path)
        self.assertTrue(legacy, "legacy command inventory unexpectedly empty")
        self.assertEqual(
            migrated,
            legacy,
            "aiogram 3 command inventory differs; missing={}, extra={}".format(
                sorted(legacy - migrated), sorted(migrated - legacy)
            ),
        )

    def test_guard_command_inventory_matches_legacy(self):
        self.assert_command_parity("app/guard_bot.py", "app/guard_router_v3.py")

    def test_player_command_inventory_matches_legacy(self):
        self.assert_command_parity("app/player_bot.py", "app/player_router_v3.py")

    def test_guard_membership_and_automatic_moderation_routes_exist(self):
        source = (ROOT / "app/guard_router_v3.py").read_text(encoding="utf-8")
        self.assertIn("@router.message(F.new_chat_members)", source)
        self.assertIn("@router.my_chat_member()", source)
        self.assertIn("@router.message(F.text)", source)
        self.assertIn("F.content_type.in_(", source)

if __name__ == "__main__":
    unittest.main()
