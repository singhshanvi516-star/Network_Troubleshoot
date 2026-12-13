import json
import unittest
from unittest.mock import patch

from network_health_monitor.measurements import curl_sample, ping_sample


class MeasurementTests(unittest.TestCase):
    @patch("network_health_monitor.measurements.curl_executable", return_value="curl")
    @patch("network_health_monitor.measurements.run_command")
    def test_curl_json_timing_is_normalized_to_milliseconds(self, run, _curl):
        payload = {
            "http_code": 200, "remote_ip": "203.0.113.4",
            "time_namelookup": 0.01, "time_connect": 0.03,
            "time_appconnect": 0.08, "time_starttransfer": 0.1,
            "time_total": 0.2, "size_download": 1234,
        }
        run.return_value.returncode = 0
        run.return_value.stdout = json.dumps(payload)
        run.return_value.stderr = ""
        result = curl_sample("https://example.test/", timeout_s=15, connect_timeout_s=10,
                             resolve=("example.test", "203.0.113.4"))
        self.assertTrue(result["ok"])
        self.assertEqual(result["time_connect_ms"], 30)
        self.assertEqual(result["time_total_ms"], 200)
        self.assertEqual(result["tls_version_status"], "unavailable")
        args = run.call_args.args[0]
        self.assertIn("--resolve", args)
        self.assertNotIn("-L", args)

    @patch("network_health_monitor.measurements.run_ping")
    def test_ping_sample_forwards_hard_timeout(self, run):
        result = ping_sample("8.8.8.8", count=10, timeout_s=1, hard_timeout_s=2.5)
        run.assert_called_once_with("8.8.8.8", count=10, timeout_s=1,
                                    packet_size=None, do_not_fragment=False,
                                    hard_timeout_s=2.5, on_reply=None)
        self.assertIs(result, run.return_value)


if __name__ == "__main__":
    unittest.main()
