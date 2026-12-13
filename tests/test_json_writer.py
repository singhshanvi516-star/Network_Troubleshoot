from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from network_health_monitor.json_writer import save_run


class JsonWriterTests(unittest.TestCase):
    def test_writes_atomic_json_and_adds_counter_without_overwrite(self):
        fixed = datetime(2026, 12, 13, 12, 0, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as temp, patch("network_health_monitor.json_writer.utc_now", return_value=fixed):
            first = save_run({"schema_version": "1", "targets": []}, temp,
                             probe_name="probe one", kind="check_all")
            second = save_run({"schema_version": "1", "targets": [1]}, temp,
                              probe_name="probe one", kind="check_all")
            self.assertNotEqual(first, second)
            self.assertEqual(first.name, "probe_one_check_all_20261213T120000Z_all.json")
            self.assertEqual(second.name, "probe_one_check_all_20261213T120000Z_all_1.json")
            self.assertEqual(json.loads(first.read_text(encoding="utf-8"))["targets"], [])
            self.assertEqual(json.loads(second.read_text(encoding="utf-8"))["targets"], [1])
            self.assertFalse(list(Path(temp).glob("*.tmp")))


if __name__ == "__main__":
    unittest.main()
