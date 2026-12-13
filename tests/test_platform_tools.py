import unittest
import subprocess
from unittest.mock import patch

from network_health_monitor.platform_tools import parse_ping_output, ping_command, run_ping, run_trace, trace_command


class PlatformToolTests(unittest.TestCase):
    def test_parses_windows_ping_summary_and_reply_times(self):
        output = """Reply from 192.0.2.1: bytes=32 time=4ms TTL=64
Reply from 192.0.2.1: bytes=32 time=6ms TTL=64
Packets: Sent = 2, Received = 2, Lost = 0 (0% loss),
Minimum = 4ms, Maximum = 6ms, Average = 5ms
"""
        result = parse_ping_output(output)
        self.assertTrue(result.supported)
        self.assertEqual(result.loss_pct, 0)
        self.assertEqual(result.avg_ms, 5)
        self.assertEqual(result.jitter_ms, 2)

    def test_parses_linux_ping_summary(self):
        output = """64 bytes from 192.0.2.1: icmp_seq=1 ttl=64 time=4.0 ms
64 bytes from 192.0.2.1: icmp_seq=2 ttl=64 time=6.0 ms
2 packets transmitted, 2 received, 0% packet loss, time 1001ms
rtt min/avg/max/mdev = 4.000/5.000/6.000/1.000 ms
"""
        result = parse_ping_output(output)
        self.assertTrue(result.supported)
        self.assertEqual((result.sent, result.received, result.loss_pct), (2, 2, 0))
        self.assertEqual(result.avg_ms, 5)

    def test_platform_commands_keep_os_flags_isolated(self):
        win_ping = ping_command("127.0.0.1", count=10, timeout_s=2, system="Windows")
        linux_ping = ping_command("127.0.0.1", count=10, timeout_s=2, system="Linux", packet_size=1400, do_not_fragment=True)
        self.assertIn("-n", win_ping)
        self.assertIn("-M", linux_ping)
        self.assertEqual(trace_command("127.0.0.1", max_hops=30, timeout_s=240, system="Windows")[1], "-d")
        self.assertEqual(trace_command("127.0.0.1", max_hops=30, timeout_s=240, system="Linux")[1], "-n")

    def test_ping_timeout_keeps_partial_replies_and_uses_per_packet_hard_limit(self):
        partial = "Reply from 192.0.2.2: bytes=32 time=10ms TTL=54\nReply from 192.0.2.2: bytes=32 time=12ms TTL=54\n"
        with patch("network_health_monitor.platform_tools.run_command_stream",
                   return_value=(subprocess.CompletedProcess([], -1, partial, ""), True, False)) as runner:
            result = run_ping("192.0.2.2", count=10, timeout_s=1, system="Windows")
        self.assertTrue(result.supported)
        self.assertTrue(result.timed_out)
        self.assertEqual(result.rtts_ms, (10.0, 12.0))
        self.assertEqual(result.avg_ms, 11)
        self.assertEqual(runner.call_args.kwargs["timeout"], 25)

    def test_trace_stops_after_configured_silent_hops_and_uses_wait_ms(self):
        def stream(command, *, timeout, on_stdout_line):
            lines = []
            stopped = False
            for number in range(1, 20):
                line = f" {number}    *        *        *     Request timed out.\n"
                lines.append(line)
                if on_stdout_line(line):
                    stopped = True
                    break
            return subprocess.CompletedProcess(command, -1, "".join(lines), ""), False, stopped

        with patch("network_health_monitor.platform_tools.run_command_stream", side_effect=stream):
            output, code, error = run_trace("192.0.2.2", max_hops=30, timeout_s=120,
                                            wait_ms=1000, silent_hop_limit=12,
                                            system="Windows")
        self.assertEqual(output.count("Request timed out"), 12)
        self.assertIsNotNone(error)
        self.assertIn("12 silent hops", error)
        command = trace_command("192.0.2.2", max_hops=30, timeout_s=120,
                                wait_ms=1000, system="Windows")
        self.assertEqual(command[command.index("-w") + 1], "1000")


if __name__ == "__main__":
    unittest.main()
