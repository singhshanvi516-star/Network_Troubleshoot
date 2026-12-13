import unittest

from network_health_monitor.verdicts import assess_wide_problem, evaluate_target_verdict


PROFILE = {
    "dns_ms": {"healthy": 50, "warning": 200},
    "calibration": "calibrated",
    "ttfb_ms": {"healthy": 3000, "warning": 6000},
    "total_ms": {"healthy": 3000, "warning": 6000},
    "rtt_ms": {"india_near": {"healthy": 60, "warning": 90}},
    "connect_ratio": {"healthy": 2, "warning": 3, "min_connect_ms": 100},
    "tls_ratio": {"healthy": 2, "warning": 4, "min_tls_ms": 150},
}


def make_target(rating="Bad"):
    return {"host": "example.test", "rating": rating, "region": "india_near",
            "rating_reason": [{"metric": "ttfb_ms", "rating": "Bad", "evidence": 8000}],
            "metrics": {"dns_ms_median": 20, "ttfb_ms_median": 8000, "total_ms_median": 8000,
                        "ping_avg_ms_median": 45, "connect_ms_median": 500,
                        "tls_ms_median": 100, "connect_ratio_median": 2,
                        "tls_ratio_median": None},
            "ping_supported": True, "http": {"statuses": [200]},
            "diagnosis": {"available": True, "traces_agree": True,
                          "traces": [], "first_delay_hop": None},
            "per_ip_results": []}


def no_wide():
    return {"available": True, "detected": False, "bad_references": []}


class VerdictTests(unittest.TestCase):
    def test_invalid_run_is_v1(self):
        self.assertEqual(evaluate_target_verdict(make_target(), run_valid=False, all_targets=[],
                                                  probe_region="india_near", profile=PROFILE,
                                                  wide_problem=no_wide())["id"], "V1")

    def test_dns_problem_v2(self):
        target = make_target()
        target["dns"] = {
            "ours": [{"usable": False, "query_ms": None}],
            "public_1": [{"usable": True, "query_ms": 20}],
        }
        self.assertEqual(evaluate_target_verdict(target, run_valid=True, all_targets=[],
                                                 probe_region="india_near", profile=PROFILE,
                                                 wide_problem=no_wide())["id"], "V2")

    def test_wide_problem_v3(self):
        target = make_target()
        wide = {"detected": True, "bad_references": ["ref-a", "ref-b"]}
        verdict = evaluate_target_verdict(target, run_valid=True, all_targets=[],
                                          probe_region="india_near", profile=PROFILE,
                                          wide_problem=wide)
        self.assertEqual(verdict["id"], "V3")

    def test_destination_error_requires_only_5xx_and_healthy_timings(self):
        target = make_target()
        target["rating_reason"] = [{"metric": "http_status", "rating": "Bad", "evidence": [500]}]
        target["http"] = {"statuses": [500]}
        target["metrics"].update({"dns_ms_median": 20, "ttfb_ms_median": 1000, "total_ms_median": 1000,
                                  "ping_avg_ms_median": 20, "connect_ratio_median": 1})
        self.assertEqual(evaluate_target_verdict(target, run_valid=True, all_targets=[],
                                                 probe_region="india_near", profile=PROFILE,
                                                 wide_problem=no_wide())["id"], "V4")
        target["metrics"]["ttfb_ms_median"] = 5000
        self.assertNotEqual(evaluate_target_verdict(target, run_valid=True, all_targets=[],
                                                    probe_region="india_near", profile=PROFILE,
                                                    wide_problem=no_wide())["id"], "V4")

    def test_outside_bad_v5_precedes_partial_problem(self):
        target = make_target()
        target["per_ip_results"] = [{"ip": "192.0.2.1", "rating": "Bad"},
                                    {"ip": "192.0.2.2", "rating": "Healthy"}]
        verdict = evaluate_target_verdict(target, run_valid=True, all_targets=[],
                                          probe_region="india_near", profile=PROFILE,
                                          wide_problem=no_wide(),
                                          outside={"outcome": "destination problem"})
        self.assertEqual(verdict["id"], "V5")

    def test_partial_problem_v6(self):
        target = make_target()
        target["per_ip_results"] = [{"ip": "192.0.2.1", "rating": "Bad"},
                                    {"ip": "192.0.2.2", "rating": "Healthy"}]
        self.assertEqual(evaluate_target_verdict(target, run_valid=True, all_targets=[],
                                                 probe_region="india_near", profile=PROFILE,
                                                 wide_problem=no_wide())["id"], "V6")

    def test_delay_found_v7_and_unlocalised_v8(self):
        target = make_target()
        target["diagnosis"].update({"first_delay_hop": {"hop_no": 7, "ip": "198.51.100.7"},
                                    "hop_class": "ownership_not_configured"})
        verdict = evaluate_target_verdict(target, run_valid=True, all_targets=[],
                                          probe_region="india_near", profile=PROFILE,
                                          wide_problem=no_wide())
        self.assertEqual(verdict["id"], "V7")
        target["diagnosis"]["first_delay_hop"] = None
        verdict = evaluate_target_verdict(target, run_valid=True, all_targets=[],
                                          probe_region="india_near", profile=PROFILE,
                                          wide_problem=no_wide(), outside={"outcome": "our path"})
        self.assertEqual(verdict["id"], "V8")
        self.assertEqual(verdict["text"], "fault is on our side but not localised; escalate with the traces")

    def test_warning_v9_and_unresolved_bad_unclear(self):
        warning = make_target("Warning")
        self.assertEqual(evaluate_target_verdict(warning, run_valid=True, all_targets=[],
                                                 probe_region="india_near", profile=PROFILE,
                                                 wide_problem=no_wide())["id"], "V9")
        unclear = make_target()
        unclear["diagnosis"].update({"available": False, "traces_agree": False,
                                     "trace_reason": "trace failed"})
        verdict = evaluate_target_verdict(unclear, run_valid=True, all_targets=[],
                                          probe_region="india_near", profile=PROFILE,
                                          wide_problem=no_wide())
        self.assertEqual(verdict["id"], "UNCLEAR")

    def test_wide_problem_local_reference_rules(self):
        refs = [
            {"host": "local", "reference": True, "region": "india_near", "rating": "Healthy"},
            {"host": "far-a", "reference": True, "region": "europe", "rating": "Bad"},
            {"host": "far-b", "reference": True, "region": "europe", "rating": "Bad"},
        ]
        wide, observations = assess_wide_problem(refs, probe_region="india_near")
        self.assertFalse(wide["detected"])
        self.assertEqual(observations, ["long-distance references degraded, local references healthy"])
        refs[0]["rating"] = "Bad"
        self.assertTrue(assess_wide_problem(refs, probe_region="india_near")[0]["detected"])


if __name__ == "__main__":
    unittest.main()
