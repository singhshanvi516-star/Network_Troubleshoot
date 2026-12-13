from pathlib import Path
import tempfile
import unittest

from network_health_monitor.configuration import load_configuration
from network_health_monitor.measurements import DnsResult
from network_health_monitor.platform_tools import PingResult
from network_health_monitor.process_control import RunInterrupted
from network_health_monitor.routine import run_routine


ROOT = Path(__file__).resolve().parents[1]


def make_config(root: Path):
    (root / "profiles").mkdir()
    (root / "profiles/default.yaml").write_text((ROOT / "profiles/default.yaml").read_text(), encoding="utf-8")
    (root / "targets.yaml").write_text("targets:\n  - host: example.test\n    category: test\n    region: india_near\n", encoding="utf-8")
    settings = (ROOT / "settings.example.yaml").read_text()
    settings = settings.replace("operator_name: REQUIRED", "operator_name: test-operator").replace("probe_name: REQUIRED", "probe_name: test-probe")
    settings = settings.replace("targets/starter.yaml", "targets.yaml")
    settings = settings.replace("samples_per_target: 5", "samples_per_target: 1")
    settings = settings.replace("sample_gap_s: 3", "sample_gap_s: 1")
    settings = settings.replace("retest_delay_s: 90", "retest_delay_s: 1")
    (root / "settings.yaml").write_text(settings, encoding="utf-8")
    return load_configuration(root / "settings.yaml")


class RoutineTests(unittest.TestCase):
    def test_healthy_mocked_routine_writes_self_contained_result(self):
        with tempfile.TemporaryDirectory() as temp:
            config = make_config(Path(temp))
            dns_calls = []

            def fake_dns(host, *, resolver_address):
                dns_calls.append((host, resolver_address))
                return DnsResult(resolver_address, {"A": [{"address": "203.0.113.4", "ttl": 60}], "AAAA": []}, True, 20.0, ())

            def fake_ping(host, *, count, timeout_s):
                return PingResult(True, count, count, 0, 2.0, 1.0, (1.0, 2.0), "mock")

            def fake_curl(url, *, timeout_s, connect_timeout_s, resolve=None):
                return {"ok": True, "exit_code": 0, "error": None, "raw_json": {},
                        "http_status": 200, "remote_ip": "203.0.113.4",
                        "time_namelookup_ms": 10, "time_connect_ms": 20,
                        "time_appconnect_ms": 40, "time_starttransfer_ms": 60,
                        "time_total_ms": 100, "size_download": 1000}

            saved = []
            run, path, code = run_routine(
                config, dns_fn=fake_dns, ping_fn=fake_ping, curl_fn=fake_curl,
                sleep_fn=lambda _: None, cpu_fn=lambda interval: 5,
                capability_fn=lambda **_: ([{"name": "mock", "status": "verified", "detail": "offline"}], []),
                gateway_fn=lambda: "192.0.2.1",
                save_fn=lambda data, *args, **kwargs: saved.append(data) or Path("mock.json"),
            )
            self.assertEqual(code, 0)
            self.assertEqual(path, Path("mock.json"))
            self.assertTrue(run["valid"])
            self.assertEqual(run["targets"][0]["rating"], "Healthy")
            self.assertEqual(run["targets"][0]["metrics"]["connect_ms_median"], 10)
            self.assertEqual(run["targets"][0]["metrics"]["connect_ratio_status"], "skipped")
            self.assertEqual(run["targets"][0]["raw_samples"][0]["derived_metrics"]["tls_ratio"], "skipped")
            self.assertGreaterEqual(len(dns_calls), 3)
            self.assertEqual(len(saved), 1)

    def test_invalid_probe_skips_service_measurements(self):
        with tempfile.TemporaryDirectory() as temp:
            config = make_config(Path(temp))
            calls = {"dns": 0}

            def fake_dns(*args, **kwargs):
                calls["dns"] += 1
                raise AssertionError("service measurements must be skipped")

            def failed_gateway(*args, **kwargs):
                return PingResult(True, 10, 8, 20, 2, 1, (1, 2), "mock")

            run, path, code = run_routine(
                config, dns_fn=fake_dns, ping_fn=failed_gateway,
                sleep_fn=lambda _: None, cpu_fn=lambda interval: 5,
                capability_fn=lambda **_: ([], []), gateway_fn=lambda: "192.0.2.1",
                save_fn=lambda data, *args, **kwargs: Path("invalid.json"),
            )
            self.assertEqual(code, 3)
            self.assertEqual(path, Path("invalid.json"))
            self.assertFalse(run["valid"])
            self.assertEqual(run["targets"], [])
            self.assertEqual(calls["dns"], 0)

    def test_bad_target_is_diagnosed_then_gets_verdict(self):
        with tempfile.TemporaryDirectory() as temp:
            config = make_config(Path(temp))
            config.profile["calibration"] = "calibrated"

            def fake_dns(host, *, resolver_address):
                return DnsResult(resolver_address, {"A": [{"address": "203.0.113.4", "ttl": 60}], "AAAA": []}, True, 20.0, ())

            def fake_ping(host, *, count, timeout_s):
                if host == "192.0.2.1":
                    return PingResult(True, count, count, 0, 2.0, 0.5, (1.5, 2.0, 2.5), "mock")
                return PingResult(True, count, count, 0, 45.0, 3.0, (44.0, 45.0, 46.0), "mock")

            def fake_curl(url, *, timeout_s, connect_timeout_s, resolve=None):
                return {"ok": True, "exit_code": 0, "error": None, "raw_json": {},
                        "http_status": 200, "remote_ip": "203.0.113.4",
                        "time_namelookup_ms": 10, "time_connect_ms": 500,
                        "time_appconnect_ms": 600, "time_starttransfer_ms": 7000,
                        "time_total_ms": 8000, "size_download": 1000}

            def fake_diagnosis(config, target, result):
                return ({"available": True, "traces_agree": True,
                         "first_delay_hop": {"hop_no": 7, "ip": "198.51.100.7"},
                         "hop_class": "ownership_not_configured", "traces": []},
                        [{"ip": "203.0.113.4", "family": 4, "rating": "Bad", "traces_agree": True}],
                        [])

            saved = []
            run, path, code = run_routine(
                config, dns_fn=fake_dns, ping_fn=fake_ping, curl_fn=fake_curl,
                sleep_fn=lambda _: None, cpu_fn=lambda interval: 5,
                capability_fn=lambda **_: ([{"name": "mock", "status": "verified", "detail": "offline"}], []),
                gateway_fn=lambda: "192.0.2.1", diagnosis_fn=fake_diagnosis,
                save_fn=lambda data, *args, **kwargs: saved.append(data) or Path("bad.json"),
            )
            self.assertEqual(code, 2)
            self.assertEqual(path, Path("bad.json"))
            self.assertEqual(run["targets"][0]["verdict"]["id"], "V7")
            self.assertEqual(len(run["targets"][0]["raw_samples"]), 3)
            self.assertEqual(len(saved), 1)

    def test_interrupt_before_collection_writes_no_file(self):
        with tempfile.TemporaryDirectory() as temp:
            config = make_config(Path(temp))
            saved = []
            run, path, code = run_routine(
                config, capability_fn=lambda **_: (_ for _ in ()).throw(RunInterrupted()),
                save_fn=lambda *args, **kwargs: saved.append(True) or Path("should-not-exist.json"),
            )
            self.assertEqual(code, 5)
            self.assertIsNone(path)
            self.assertEqual(saved, [])
            self.assertEqual(run["interrupted_reason"], "user_interrupt")

    def test_interrupt_after_collection_saves_partial_json(self):
        with tempfile.TemporaryDirectory() as temp:
            config = make_config(Path(temp))

            def fake_ping(host, *, count, timeout_s):
                return PingResult(True, count, count, 0, 2, 0, (2,), "mock")

            def interrupted_dns(*args, **kwargs):
                raise RunInterrupted("user_interrupt")

            saved = []
            run, path, code = run_routine(
                config, dns_fn=interrupted_dns, ping_fn=fake_ping,
                capability_fn=lambda **_: ([], []), gateway_fn=lambda: "192.0.2.1",
                cpu_fn=lambda interval: 5,
                save_fn=lambda data, *args, **kwargs: saved.append(data) or Path("partial.json"),
            )
            self.assertEqual(code, 5)
            self.assertEqual(path, Path("partial.json"))
            self.assertFalse(run["complete"])
            self.assertEqual(run["interrupted_reason"], "user_interrupt")
            self.assertEqual(run["targets"][0]["rating"], None)
            self.assertEqual(len(saved), 1)

    def test_interrupt_during_write_retries_as_incomplete(self):
        with tempfile.TemporaryDirectory() as temp:
            config = make_config(Path(temp))
            writes = []

            def save(data, *args, **kwargs):
                writes.append(dict(data))
                if len(writes) == 1:
                    raise RunInterrupted("user_interrupt")
                return Path("saved-after-interrupt.json")

            def fake_ping(host, *, count, timeout_s):
                return PingResult(True, count, count, 0, 2, 0, (2,), "mock")

            def fake_dns(host, *, resolver_address):
                from network_health_monitor.measurements import DnsResult
                return DnsResult(resolver_address, {"A": [{"address": "203.0.113.4", "ttl": 30}], "AAAA": []}, True, 5, ())

            def fake_curl(url, *, timeout_s, connect_timeout_s, resolve=None):
                return {"ok": True, "exit_code": 0, "http_status": 200, "remote_ip": "203.0.113.4",
                        "time_namelookup_ms": 1, "time_connect_ms": 2, "time_appconnect_ms": 3,
                        "time_starttransfer_ms": 4, "time_total_ms": 5}

            run, path, code = run_routine(
                config, dns_fn=fake_dns, ping_fn=fake_ping, curl_fn=fake_curl,
                sleep_fn=lambda _: None, capability_fn=lambda **_: ([], []),
                gateway_fn=lambda: "192.0.2.1", cpu_fn=lambda interval: 5,
                save_fn=save,
            )
            self.assertEqual(code, 5)
            self.assertEqual(path, Path("saved-after-interrupt.json"))
            self.assertFalse(run["complete"])
            self.assertEqual(len(writes), 2)


if __name__ == "__main__":
    unittest.main()
