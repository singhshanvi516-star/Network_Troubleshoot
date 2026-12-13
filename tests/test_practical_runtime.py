from pathlib import Path
import tempfile
import time
import unittest
from urllib.parse import urlsplit

from network_health_monitor.configuration import load_configuration
from network_health_monitor.measurements import DnsResult
from network_health_monitor.platform_tools import PingResult
from network_health_monitor.__main__ import _target_summary
from network_health_monitor.routine import _collect_samples, _metric_rating, _rate_target, run_routine


ROOT = Path(__file__).resolve().parents[1]


def make_config(root: Path):
    (root / "profiles").mkdir()
    (root / "profiles/default.yaml").write_text((ROOT / "profiles/default.yaml").read_text(), encoding="utf-8")
    (root / "targets.yaml").write_text("targets: []\n", encoding="utf-8")
    settings = (ROOT / "settings.example.yaml").read_text(encoding="utf-8")
    settings = settings.replace("operator_name: REQUIRED", "operator_name: test-operator").replace("probe_name: REQUIRED", "probe_name: test-probe")
    settings = settings.replace("targets/starter.yaml", "targets.yaml")
    (root / "settings.yaml").write_text(settings, encoding="utf-8")
    config = load_configuration(root / "settings.yaml", kind="diagnose")
    config.settings["selfcheck"]["use_gateway_ping"] = False
    return config


def fake_dns(host, *, resolver_address):
    return DnsResult(resolver_address, {"A": [{"address": "203.0.113.4", "ttl": 30}], "AAAA": []}, True, 5, ())


def fake_curl(url, *, timeout_s, connect_timeout_s, resolve=None):
    hostname = urlsplit(url).hostname
    return {"ok": True, "exit_code": 0, "error": None, "http_status": 200,
            "remote_ip": resolve[1] if resolve else {"complaint.test": "203.0.113.1",
                                                       "local-ref.test": "203.0.113.2",
                                                       "far-ref.test": "203.0.113.3"}.get(hostname, "203.0.113.4"),
            "time_namelookup_ms": 1, "time_connect_ms": 10, "time_appconnect_ms": 20,
            "time_starttransfer_ms": 30, "time_total_ms": 50, "size_download": 100}


class PracticalRuntimeTests(unittest.TestCase):
    def test_warning_boundary_and_starter_latency_clues(self):
        self.assertEqual(_metric_rating(6600, {"healthy": 3000, "warning": 6000}), "Warning")
        self.assertEqual(_metric_rating(6601, {"healthy": 3000, "warning": 6000}), "Bad")
        with tempfile.TemporaryDirectory() as temp:
            config = make_config(Path(temp))
            target = {"host": "example.test", "url": "https://example.test/", "category": "test",
                      "region": "india_near", "ping": True, "https": True}
            def slow_web(url, *, timeout_s, connect_timeout_s, resolve=None):
                return {"ok": True, "http_status": 200, "remote_ip": "203.0.113.4",
                        "time_namelookup_ms": 10, "time_connect_ms": 20,
                        "time_appconnect_ms": 30, "time_starttransfer_ms": 7000,
                        "time_total_ms": 8000}
            def slow_ping(host, *, count, timeout_s):
                return PingResult(True, count, count, 0, 110, 40, tuple([110] * count), "mock")
            samples = _collect_samples(config, target, dns_fn=fake_dns, ping_fn=slow_ping,
                curl_fn=slow_web, sleep_fn=lambda _seconds: None, sample_count=1)
            rated = _rate_target(config, target, samples)
            self.assertEqual(rated["rating"], "Warning")
            self.assertEqual(rated["metrics"]["ttfb_ms_median"], 7000)
            self.assertEqual(rated["metrics"]["total_ms_median"], 8000)
            self.assertEqual(rated["metrics"]["jitter_role"], "informational_clue")
            self.assertNotIn("jitter", [item["metric"] for item in rated["rating_reason"]])

    def test_live_progress_reports_dns_web_stages_and_ping_summary(self):
        with tempfile.TemporaryDirectory() as temp:
            config = make_config(Path(temp))
            target = {"host": "example.test", "url": "https://example.test/", "category": "test",
                      "region": "india_near", "ping": True, "https": True}
            messages = []

            def ping(host, *, count, timeout_s):
                return PingResult(True, count, count, 0, 12, 2, (10, 14), "mock")

            _collect_samples(config, target, dns_fn=fake_dns, ping_fn=ping, curl_fn=fake_curl,
                             sleep_fn=lambda _seconds: None, sample_count=1,
                             progress_fn=messages.append)
            joined = "\n".join(messages)
            self.assertIn("DNS ours: 203.0.113.4; 5.0 ms", joined)
            self.assertIn("HTTPS result: HTTP 200", joined)
            self.assertIn("TCP connect 9.0 ms", joined)
            self.assertIn("TLS setup 10.0 ms", joined)
            self.assertIn("server wait 10.0 ms", joined)
            self.assertIn("Ping: 203.0.113.4, 10 packets", joined)
            self.assertIn("ping 10/10 replies, loss 0%, average 12 ms", joined)

    def test_operator_summary_shows_rating_limit_and_provisional_state(self):
        with tempfile.TemporaryDirectory() as temp:
            config = make_config(Path(temp))
            target = {"host": "www.youtube.com", "region": "india_near", "region_source": "configured",
                      "rating": "Bad", "rating_reason": [{"metric": "ping_rtt", "rating": "Bad", "evidence": 105}],
                      "ping_supported": True,
                      "metrics": {"ping_avg_ms_median": 105, "loss_pct_median": 0, "jitter_ms_median": 28.5,
                                  "dns_samples": 3, "dns_ms_median": 20, "connect_ms_median": 120,
                                  "tls_ms_median": 118, "server_wait_ms_median": 210,
                                  "download_ms_median": 900, "total_ms_median": 1600},
                      "raw_samples": [{"web": {"remote_ip": "2001:db8::1", "enabled": True,
                                                   "time_namelookup_ms": 20}}],
                      "http": {"statuses": [200], "samples": [{"time_namelookup_ms": 20}]},
                      "verdict": {"text": "Provisional only — run incomplete"}}
            lines = _target_summary(target, config.profile, complete=False)
            joined = "\n".join(lines)
            self.assertIn("Provisional rating Bad", joined)
            self.assertIn("Ping RTT median: 105.0 ms", joined)
            self.assertIn("Warning ≤ 90; Bad above Warning", joined)
            self.assertIn("Ping RTT: 105.0 ms", joined)
            self.assertIn("no final diagnosis", joined)

    def test_ping_only_ip_reference_skips_dns_and_https_but_pings_ip(self):
        with tempfile.TemporaryDirectory() as temp:
            config = make_config(Path(temp))
            target = {"host": "8.8.8.8", "category": "reference", "region": "india_near",
                      "ping": True, "https": False, "reference": True}
            calls = {"dns": 0, "curl": 0, "ping": []}

            def dns(*args, **kwargs):
                calls["dns"] += 1
                return fake_dns(*args, **kwargs)

            def curl(*args, **kwargs):
                calls["curl"] += 1
                return fake_curl(*args, **kwargs)

            def ping(host, *, count, timeout_s):
                calls["ping"].append(host)
                return PingResult(True, count, count, 0, 2, 0, (2,), "mock")

            samples = _collect_samples(config, target, dns_fn=dns, ping_fn=ping, curl_fn=curl,
                                       sleep_fn=lambda _seconds: None, sample_count=1)
            self.assertEqual(calls, {"dns": 0, "curl": 0, "ping": ["8.8.8.8"]})
            self.assertTrue(all(item["skipped"] and item["usable"] is None
                                for item in samples[0]["dns"].values()))
            self.assertFalse(samples[0]["web"]["enabled"])
            self.assertEqual(samples[0]["ping"]["target"], "8.8.8.8")
            rated = _rate_target(config, target, samples)
            self.assertNotIn("dns", [reason["metric"] for reason in rated["rating_reason"]])

    def test_same_two_initial_web_failures_stop_routine_samples_early(self):
        with tempfile.TemporaryDirectory() as temp:
            config = make_config(Path(temp))
            config.settings["sampling"].update(samples_per_target=3, sample_gap_s=0, early_stop_failures=2)
            target = {"host": "example.test", "url": "https://example.test/", "category": "test",
                      "region": "india_near", "ping": True, "https": True}

            def failed_curl(url, *, timeout_s, connect_timeout_s, resolve=None):
                return {"ok": False, "exit_code": 6, "error": "Could not resolve host",
                        "http_status": 0, "remote_ip": None}

            def ping(host, *, count, timeout_s):
                return PingResult(True, count, count, 0, 3, 0, (3, 3), "mock")

            samples = _collect_samples(config, target, dns_fn=fake_dns, ping_fn=ping,
                                       curl_fn=failed_curl, sleep_fn=lambda _seconds: None,
                                       sample_count=3)
            self.assertEqual(len(samples), 2)
            self.assertEqual(samples[-1]["early_stop_reason"], "first 2 web samples failed the same way")

    def test_budget_expiry_saves_incomplete_partial_result(self):
        with tempfile.TemporaryDirectory() as temp:
            config = make_config(Path(temp))
            config.settings["sampling"].update(run_time_budget_s=15, samples_per_target=1)
            target = {"host": "example.test", "url": "https://example.test/", "category": "test",
                      "region": "india_near", "ping": True, "https": True}
            saved = []
            run, path, code = run_routine(
                config, kind="check_all", targets=[target], dns_fn=lambda *args, **kwargs: (time.sleep(15.05), fake_dns(*args, **kwargs))[1], curl_fn=fake_curl,
                ping_fn=lambda host, *, count, timeout_s: PingResult(True, count, count, 0, 2, 0, (2,), "mock"),
                sleep_fn=lambda _seconds: None, cpu_fn=lambda interval: 1,
                capability_fn=lambda **_: ([{"name": "mock", "status": "verified", "detail": "offline"}], []),
                gateway_fn=lambda: None,
                save_fn=lambda data, *args, **kwargs: saved.append(data) or Path("partial.json"),
                progress_fn=lambda _message: None,
            )
            self.assertEqual(code, 5)
            self.assertEqual(path, Path("partial.json"))
            self.assertFalse(run["complete"])
            self.assertEqual(run["interrupted_reason"], "time_budget")
            self.assertEqual(run["targets"][0]["rating"], None)
            self.assertEqual(run["targets"][0]["verdict"]["text"], "Provisional only — run incomplete")
            self.assertNotIn("run_verdict", run)
            self.assertEqual(saved[0]["step_log"], run["step_log"])

    def test_v3_escalates_worst_reference_and_other_target_only(self):
        with tempfile.TemporaryDirectory() as temp:
            config = make_config(Path(temp))
            config.profile["calibration"] = "calibrated"
            config.settings["sampling"].update(samples_per_target=1, retest_samples=1,
                                                  sample_gap_s=0, retest_delay_s=1,
                                                  run_time_budget_s=900)
            targets = [
                {"host": "ref-one.test", "category": "ref", "region": "india_near", "reference": True},
                {"host": "ref-two.test", "category": "ref", "region": "india_near", "reference": True},
                {"host": "app-one.test", "category": "app", "region": "india_near", "reference": False},
                {"host": "app-two.test", "category": "app", "region": "india_near", "reference": False},
            ]
            for target in targets:
                target.update(ping=True, https=True, quick=True)
            escalated = []

            def ping(host, *, count, timeout_s):
                return PingResult(True, count, count, 0, 120, 0, tuple([120] * count), "mock")

            def diagnosis(_config, target, _result):
                escalated.append(target["host"])
                return ({"available": True, "traces_agree": True, "first_delay_hop": None}, [], [])

            run, _path, _code = run_routine(
                config, kind="check_all", targets=targets, dns_fn=fake_dns, curl_fn=fake_curl,
                ping_fn=ping, diagnosis_fn=diagnosis, sleep_fn=lambda _seconds: None,
                cpu_fn=lambda interval: 1,
                capability_fn=lambda **_: ([{"name": "mock", "status": "verified", "detail": "offline"}], []),
                gateway_fn=lambda: None, save_fn=lambda *_args, **_kwargs: Path("mock.json"),
                progress_fn=lambda _message: None,
            )
            self.assertEqual(len(escalated), 2)
            self.assertEqual(sum(name.startswith("ref-") for name in escalated), 1)
            self.assertEqual(sum(name.startswith("app-") for name in escalated), 1)
            skipped = [item for item in run["targets"] if item["host"] not in escalated]
            self.assertTrue(all(item["diagnosis"]["reason"] == "not diagnosed (limit reached)" for item in skipped))

    def test_diagnose_checks_local_references_first_then_skips_far_if_healthy(self):
        with tempfile.TemporaryDirectory() as temp:
            config = make_config(Path(temp))
            target_path = config.target_paths[0]
            target_path.write_text("""targets:
  - host: local-ref.test
    category: ref
    region: india_near
    reference: true
  - host: far-ref.test
    category: ref
    region: us_east_coast
    reference: true
""", encoding="utf-8")
            config = load_configuration(config.settings_path, kind="diagnose")
            config.settings["selfcheck"]["use_gateway_ping"] = False
            config.settings["sampling"].update(samples_per_target=1, retest_samples=1,
                                                  sample_gap_s=0, run_time_budget_s=900)
            primary = {"host": "complaint.test", "category": "one-off", "region": "india_near",
                       "region_source": "assumed", "ping": True, "https": True, "reference": False}
            queried = []

            def dns(host, *, resolver_address):
                queried.append(host)
                return fake_dns(host, resolver_address=resolver_address)

            def ping(host, *, count, timeout_s):
                rtt = 70 if host == "203.0.113.1" else 2
                return PingResult(True, count, count, 0, rtt, 1, tuple([rtt] * count), "mock")

            run_routine(config, kind="diagnose", targets=[primary], dns_fn=dns, curl_fn=fake_curl,
                        ping_fn=ping, sleep_fn=lambda _seconds: None, cpu_fn=lambda interval: 1,
                        capability_fn=lambda **_: ([{"name": "mock", "status": "verified", "detail": "offline"}], []),
                        gateway_fn=lambda: None, diagnosis_fn=lambda *_: ({}, [], []),
                        save_fn=lambda *_args, **_kwargs: Path("mock.json"),
                        progress_fn=lambda _message: None)
            self.assertIn("local-ref.test", queried)
            self.assertNotIn("far-ref.test", queried)


if __name__ == "__main__":
    unittest.main()
