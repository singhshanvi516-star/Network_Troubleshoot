from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO

from network_health_monitor.comparison import ComparisonError, compare_run_files, compare_target_records, load_run_file
from network_health_monitor.__main__ import main


def make_run(started_at="2026-12-13T10:00:00Z", rating="Bad", *, host="www.example.test", valid=True, complete=True):
    return {
        "schema_version": "1", "valid": valid, "complete": complete,
        "started_at": started_at, "operator_name": "ISP A", "probe_name": "probe",
        "config": {"files": [{"name": "settings.yaml", "sha256": "a"},
                                {"name": "profile.yaml", "sha256": "p"}]},
        "targets": [{"host": host, "rating": rating,
                     "raw_samples": [{"dns": {"ours": {"answers": {"A": [{"address": "192.0.2.1"}]}}}}]}],
    }


class ComparisonTests(unittest.TestCase):
    def test_bad_vs_bad_is_destination_problem_and_ips_are_shown(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            ours = root / "ours.json"
            theirs = root / "theirs.json"
            ours.write_text(json.dumps(make_run()), encoding="utf-8")
            other = make_run(rating="Bad")
            other["targets"][0]["raw_samples"][0]["dns"]["ours"]["answers"]["A"][0]["address"] = "192.0.2.2"
            theirs.write_text(json.dumps(other), encoding="utf-8")
            result = compare_run_files(ours, theirs)
            self.assertEqual(result["targets"][0]["outcome"], "destination problem")
            self.assertEqual(result["targets"][0]["our_ips"], ["192.0.2.1"])
            self.assertEqual(result["targets"][0]["other_ips"], ["192.0.2.2"])

    def test_more_than_30_minutes_is_inconclusive(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            one, two = root / "one.json", root / "two.json"
            one.write_text(json.dumps(make_run()), encoding="utf-8")
            later = make_run(started_at="2026-12-13T10:31:00Z", rating="Healthy")
            two.write_text(json.dumps(later), encoding="utf-8")
            self.assertEqual(compare_run_files(one, two)["targets"][0]["outcome"], "inconclusive")

    def test_incomplete_file_is_accepted_with_notice(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            one, two = root / "one.json", root / "two.json"
            one.write_text(json.dumps(make_run()), encoding="utf-8")
            two.write_text(json.dumps(make_run(complete=False, rating="Healthy")), encoding="utf-8")
            self.assertTrue(any("incomplete" in notice for notice in compare_run_files(one, two)["notices"]))

    def test_invalid_run_and_duplicate_host_are_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "bad.json"
            path.write_text(json.dumps(make_run(valid=False)), encoding="utf-8")
            with self.assertRaisesRegex(ComparisonError, "valid: false"):
                load_run_file(path)
            duplicate = make_run()
            duplicate["targets"].append(dict(duplicate["targets"][0]))
            path.write_text(json.dumps(duplicate), encoding="utf-8")
            with self.assertRaisesRegex(ComparisonError, "duplicate host"):
                load_run_file(path)

    def test_missing_host_is_not_compared(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            one, two = root / "one.json", root / "two.json"
            one.write_text(json.dumps(make_run()), encoding="utf-8")
            two.write_text(json.dumps(make_run(host="other.example.test")), encoding="utf-8")
            comparison = compare_run_files(one, two)
            self.assertEqual({row["outcome"] for row in comparison["targets"]}, {"not compared"})

    def test_compare_cli_prints_side_by_side_result(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "run.json"
            path.write_text(json.dumps(make_run()), encoding="utf-8")
            output = StringIO()
            with redirect_stdout(output):
                code = main(["compare", str(path), str(path)])
            self.assertEqual(code, 0)
            self.assertIn("destination problem", output.getvalue())


if __name__ == "__main__":
    unittest.main()
