from pathlib import Path
import tempfile
import unittest

import yaml

from network_health_monitor.configuration import load_configuration
from network_health_monitor.diagnosis import diagnose_target
from network_health_monitor.platform_tools import PingResult
from network_health_monitor.verdicts import evaluate_run_verdicts


ROOT = Path(__file__).resolve().parents[1]
SCENARIO = ROOT / "tests/reference_scenario"


def load_example_config(root: Path):
    (root / "profiles").mkdir()
    (root / "profiles/default.yaml").write_text((ROOT / "profiles/default.yaml").read_text(), encoding="utf-8")
    (root / "targets.yaml").write_text("targets: []\n", encoding="utf-8")
    settings = (ROOT / "settings.example.yaml").read_text()
    settings = settings.replace("operator_name: REQUIRED", "operator_name: test-operator").replace("probe_name: REQUIRED", "probe_name: test-probe")
    settings = settings.replace("targets/starter.yaml", "targets.yaml")
    (root / "settings.yaml").write_text(settings, encoding="utf-8")
    return load_configuration(root / "settings.yaml", kind="diagnose")


class ReferenceScenarioTests(unittest.TestCase):
    def test_sustained_route_delay_reference_scenario_returns_v7(self):
        scenario = yaml.safe_load((SCENARIO / "scenario.yaml").read_text(encoding="utf-8"))
        target = dict(scenario["target"])
        target["url"] = "https://www.youtube.com/"
        dns_data = {"A": [{"address": scenario["target"]["diagnosis"]["destination_ip"], "ttl": 60}], "AAAA": []}
        target_result = {
            "host": target["host"], "rating": "Bad", "reference": False,
            "category": target["category"], "region": target["region"],
            "region_source": "configured", "rating_reason": [
                {"metric": "connect_ratio", "rating": "Bad", "evidence": 75.56},
                {"metric": "ttfb_ms", "rating": "Bad", "evidence": 8000},
            ],
            "metrics": {"connect_ratio_median": 75.56, "tls_ratio_median": None,
                        "ttfb_ms_median": 8000, "total_ms_median": 8000},
            "dns": {"ours": [{"usable": True, "answers": dns_data, "query_ms": 25}]},
            "http": {"statuses": [200]},
            "per_ip_results": [],
        }
        trace_counter = {"value": 0}

        def fake_ping(address, *, count, timeout_s, **kwargs):
            return PingResult(True, count, count, 0, 45.0, 3.0, (44.0, 45.0, 46.0), "synthetic")

        def fake_curl(url, *, timeout_s, connect_timeout_s, resolve=None):
            return {"ok": True, "exit_code": 0, "error": None, "http_status": 200,
                    "remote_ip": scenario["target"]["diagnosis"]["destination_ip"],
                    "time_namelookup_ms": 0.0, "time_connect_ms": 3400.0,
                    "time_appconnect_ms": 3500.0, "time_starttransfer_ms": 5000.0,
                    "time_total_ms": 8000.0, "size_download": 1000, "raw_json": {}}

        def fake_trace(address, *, max_hops, timeout_s, family, **kwargs):
            trace_counter["value"] += 1
            trace_path = SCENARIO / f"trace_{trace_counter['value']}.txt"
            return trace_path.read_text(encoding="utf-8"), 0, None

        with tempfile.TemporaryDirectory() as temp:
            config = load_example_config(Path(temp))
            diagnosis, per_ip, _ = diagnose_target(config, target, target_result,
                                                    ping_fn=fake_ping, curl_fn=fake_curl,
                                                    trace_fn=fake_trace)
        target_result["diagnosis"] = diagnosis
        target_result["per_ip_results"] = per_ip
        references = [
            {"host": "dns.google", "rating": "Healthy", "reference": True, "region": "india_near"},
            {"host": "www.cloudflare.com", "rating": "Healthy", "reference": True, "region": "india_near"},
        ]
        run = {"valid": True, "targets": [*references, target_result]}
        wide, _ = evaluate_run_verdicts(run, profile=config.profile, probe_region="india_near")
        self.assertFalse(wide["detected"])
        self.assertEqual(diagnosis["first_delay_hop"]["hop_no"], scenario["expected"]["first_delay_hop_no"])
        self.assertTrue(diagnosis["traces_agree"])
        self.assertEqual(diagnosis["hop_class"], scenario["expected"]["hop_class"])
        self.assertEqual(target_result["verdict"]["id"], scenario["expected"]["verdict_id"])


if __name__ == "__main__":
    unittest.main()
