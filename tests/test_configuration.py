from pathlib import Path
import tempfile
import unittest

from network_health_monitor.configuration import ConfigurationError, load_configuration


ROOT = Path(__file__).resolve().parents[1]


class ConfigurationTests(unittest.TestCase):
    def test_approved_examples_load(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "profiles").mkdir()
            (root / "profiles/default.yaml").write_text((ROOT / "profiles/default.yaml").read_text(), encoding="utf-8")
            (root / "targets.yaml").write_text((ROOT / "targets/starter.yaml").read_text(), encoding="utf-8")
            settings = (ROOT / "settings.example.yaml").read_text().replace("operator_name: REQUIRED", "operator_name: test-operator").replace("probe_name: REQUIRED", "probe_name: test-probe").replace("targets/starter.yaml", "targets.yaml")
            (root / "settings.yaml").write_text(settings, encoding="utf-8")
            loaded = load_configuration(root / "settings.yaml")
            self.assertEqual(loaded.settings["probe_region"], "india_near")
            self.assertGreaterEqual(len(loaded.targets), 1)

    def test_empty_targets_allowed_for_diagnose_but_not_check_all(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "settings.yaml").write_text((ROOT / "settings.example.yaml").read_text().replace("operator_name: REQUIRED", "operator_name: test-operator").replace("probe_name: REQUIRED", "probe_name: test-probe").replace("targets/starter.yaml", "targets.yaml"), encoding="utf-8")
            (root / "profiles").mkdir()
            (root / "profiles/default.yaml").write_text((ROOT / "profiles/default.yaml").read_text(), encoding="utf-8")
            (root / "targets.yaml").write_text("targets: []\n", encoding="utf-8")
            self.assertEqual(load_configuration(root / "settings.yaml", kind="diagnose").targets, ())
            with self.assertRaisesRegex(ConfigurationError, "check_all has no targets"):
                load_configuration(root / "settings.yaml", kind="check_all")

    def test_rejects_unknown_target_region(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            settings = (ROOT / "settings.example.yaml").read_text().replace("operator_name: REQUIRED", "operator_name: test-operator").replace("probe_name: REQUIRED", "probe_name: test-probe").replace("targets/starter.yaml", "targets.yaml").replace("profile: profiles/default.yaml", "profile: default.yaml")
            (root / "settings.yaml").write_text(settings, encoding="utf-8")
            (root / "default.yaml").write_text((ROOT / "profiles/default.yaml").read_text(), encoding="utf-8")
            (root / "targets.yaml").write_text("targets:\n  - host: sample.invalid\n    category: test\n    region: nowhere\n", encoding="utf-8")
            with self.assertRaisesRegex(ConfigurationError, "not defined"):
                load_configuration(root / "settings.yaml")

    def test_rejects_duplicate_hosts_across_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "profiles").mkdir()
            (root / "profiles/default.yaml").write_text((ROOT / "profiles/default.yaml").read_text(), encoding="utf-8")
            settings = (ROOT / "settings.example.yaml").read_text().replace("operator_name: REQUIRED", "operator_name: test-operator").replace("probe_name: REQUIRED", "probe_name: test-probe").replace("targets/starter.yaml", "one.yaml\n  - two.yaml")
            (root / "settings.yaml").write_text(settings, encoding="utf-8")
            target = "targets:\n  - host: same.example\n    category: test\n    region: india_near\n"
            (root / "one.yaml").write_text(target, encoding="utf-8")
            (root / "two.yaml").write_text(target.replace("same.example", "SAME.EXAMPLE."), encoding="utf-8")
            with self.assertRaisesRegex(ConfigurationError, "duplicate target host"):
                load_configuration(root / "settings.yaml")

    def test_ip_literal_ping_only_reference_is_valid_without_dns_or_url(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "profiles").mkdir()
            (root / "profiles/default.yaml").write_text((ROOT / "profiles/default.yaml").read_text(), encoding="utf-8")
            settings = (ROOT / "settings.example.yaml").read_text().replace("operator_name: REQUIRED", "operator_name: test-operator").replace("probe_name: REQUIRED", "probe_name: test-probe").replace("targets/starter.yaml", "targets.yaml")
            (root / "settings.yaml").write_text(settings, encoding="utf-8")
            (root / "targets.yaml").write_text(
                "targets:\n  - host: 8.8.8.8\n    category: reference\n    region: india_near\n"
                "    ping: true\n    https: false\n    reference: true\n", encoding="utf-8")
            loaded = load_configuration(root / "settings.yaml")
            self.assertEqual(loaded.targets[0]["host"], "8.8.8.8")

    def test_rejects_https_or_url_on_ip_literal_target(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "profiles").mkdir()
            (root / "profiles/default.yaml").write_text((ROOT / "profiles/default.yaml").read_text(), encoding="utf-8")
            settings = (ROOT / "settings.example.yaml").read_text().replace("operator_name: REQUIRED", "operator_name: test-operator").replace("probe_name: REQUIRED", "probe_name: test-probe").replace("targets/starter.yaml", "targets.yaml")
            (root / "settings.yaml").write_text(settings, encoding="utf-8")
            (root / "targets.yaml").write_text(
                "targets:\n  - host: 8.8.8.8\n    category: reference\n    region: india_near\n"
                "    ping: true\n    https: true\n", encoding="utf-8")
            with self.assertRaisesRegex(ConfigurationError, "IP-literal targets must set https: false"):
                load_configuration(root / "settings.yaml")


if __name__ == "__main__":
    unittest.main()
