"""Regression checks for the Linux systemd deployment templates."""
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SYSTEMD = ROOT / "deploy" / "systemd"


def read_unit(name):
    return (SYSTEMD / name).read_text(encoding="utf-8")


class DeploymentTemplateTests(unittest.TestCase):
    def test_guard_unit_targets_isolated_aiogram3_entrypoint(self):
        unit = read_unit("mlbb-guard.service")
        self.assertIn("ExecStart=/opt/mlbb/.venv/bin/python -m app.guard_bot_v3", unit)
        self.assertIn("EnvironmentFile=/etc/mlbb/mlbb.env", unit)

    def test_player_bot_unit_targets_isolated_aiogram3_entrypoint(self):
        unit = read_unit("mlbb-player-bot.service")
        self.assertIn("ExecStart=/opt/mlbb/.venv/bin/python -m app.player_bot_v3", unit)

    def test_live_call_engine_remains_a_separate_process(self):
        unit = read_unit("mlbb-player.service")
        self.assertIn("ExecStart=/opt/mlbb/.venv/bin/python -m app.player_service", unit)
        self.assertNotIn("app.player_bot_v3", unit)

    def test_all_services_share_hardened_state_and_runtime_policy(self):
        for name in (
            "mlbb-guard.service",
            "mlbb-player-bot.service",
            "mlbb-player.service",
        ):
            with self.subTest(service=name):
                unit = read_unit(name)
                for setting in (
                    "User=mlbb",
                    "Group=mlbb",
                    "WorkingDirectory=/opt/mlbb",
                    "EnvironmentFile=/etc/mlbb/mlbb.env",
                    "UMask=0077",
                    "StateDirectory=mlbb",
                    "StateDirectoryMode=0700",
                    "NoNewPrivileges=true",
                    "PrivateTmp=true",
                    "ProtectSystem=strict",
                    "ProtectHome=true",
                    "ReadWritePaths=/var/lib/mlbb",
                    "RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6",
                ):
                    self.assertIn(setting, unit)

    def test_deployment_uses_aiogram3_runtime_and_keeps_legacy_test_pin_separate(self):
        guide = (ROOT / "docs" / "DEPLOYMENT_LINUX.md").read_text(encoding="utf-8")
        aiogram3 = (ROOT / "requirements-aiogram3.txt").read_text(encoding="utf-8")
        legacy = (ROOT / "requirements.txt").read_text(encoding="utf-8")
        self.assertIn("requirements-aiogram3.txt", guide)
        self.assertIn("Python >=3.11", guide)
        self.assertIn("aiogram==3.34.0", aiogram3)
        self.assertIn("aiogram==2.25.1", legacy)

    def test_deployment_gate_and_network_backup_caveats_are_explicit(self):
        guide = (ROOT / "docs" / "DEPLOYMENT_LINUX.md").read_text(encoding="utf-8")
        self.assertIn("Do not enable or start these units yet", guide)
        self.assertIn("cloud metadata", guide)
        self.assertIn("DNS-rebinding", guide)
        self.assertIn("direct outbound bypass is denied", guide)
        self.assertIn("PLAYER media egress is a hard deployment blocker", guide)
        self.assertIn("backup", guide.lower())
        self.assertIn("VPS acceptance", guide)


if __name__ == "__main__":
    unittest.main()
