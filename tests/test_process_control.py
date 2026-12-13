import signal
import subprocess
import sys
import unittest
from unittest.mock import patch

from network_health_monitor.process_control import InterruptController, RunInterrupted, run_command


class ProcessControlTests(unittest.TestCase):
    def test_runs_and_captures_local_child_output(self):
        result = run_command([sys.executable, "-c", "print('local child')"], timeout=5)
        self.assertEqual(result.returncode, 0)
        self.assertIn("local child", result.stdout)

    def test_first_interrupt_raises_and_second_exits_immediately(self):
        controller = InterruptController()
        with patch("network_health_monitor.process_control.stop_active_processes") as stop:
            with self.assertRaises(RunInterrupted):
                controller._handle(signal.SIGINT, None)
            self.assertEqual(stop.call_count, 1)
            with patch("network_health_monitor.process_control.os._exit", side_effect=SystemExit(5)) as exit_now:
                with self.assertRaises(SystemExit):
                    controller._handle(signal.SIGTERM, None)
                exit_now.assert_called_once_with(5)

    def test_timeout_stops_child(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            run_command([sys.executable, "-c", "import time; time.sleep(2)"], timeout=0.05)


if __name__ == "__main__":
    unittest.main()
