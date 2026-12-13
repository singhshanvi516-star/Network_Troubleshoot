from pathlib import Path
import unittest

from network_health_monitor.trace_parser import (
    compare_first_delay_hops,
    find_first_delay_hop,
    parse_trace,
)
from network_health_monitor.mock_runner import replay


FIXTURES = Path(__file__).parent / "fixtures"
DESTINATION = "203.0.113.9"


class TraceParserTests(unittest.TestCase):
    def test_parses_windows_trace_and_medians(self):
        trace = parse_trace((FIXTURES / "windows_trace.txt").read_text(), destination_ip=DESTINATION)
        self.assertEqual(trace.parse_status, "parsed")
        self.assertTrue(trace.reached_destination)
        self.assertEqual(trace.hops[0].median_rtt_ms, 1)
        self.assertEqual(trace.hops[2].median_rtt_ms, 130)

    def test_parses_linux_silent_hop(self):
        trace = parse_trace((FIXTURES / "linux_trace.txt").read_text(), destination_ip=DESTINATION)
        self.assertEqual(trace.parse_status, "parsed")
        self.assertTrue(trace.hops[1].silent)
        self.assertEqual(trace.hops[2].ip, "198.51.100.3")

    def test_sustained_delay_ignores_silent_hop(self):
        trace = parse_trace((FIXTURES / "linux_trace.txt").read_text(), destination_ip=DESTINATION)
        delay = find_first_delay_hop(trace, warning_limit_ms=90, probe_floor_ms=0)
        self.assertEqual((delay.hop_no, delay.ip, delay.rtt_ms), (3, "198.51.100.3", 131))
        self.assertFalse(delay.single_reply)

    def test_single_reply_is_explicit(self):
        trace = parse_trace(" 1  1 ms 192.0.2.1\n 2  100 ms 203.0.113.9", destination_ip=DESTINATION)
        delay = find_first_delay_hop(trace, warning_limit_ms=50, probe_floor_ms=0)
        self.assertTrue(delay.single_reply)
        self.assertEqual(delay.reply_count, 1)

    def test_same_ip_agrees_across_different_hop_numbers(self):
        a = parse_trace("1 1 ms 192.0.2.1\n2 100 ms 203.0.113.9", destination_ip=DESTINATION)
        b = parse_trace("1 1 ms 192.0.2.1\n2 10 ms 198.51.100.1\n3 110 ms 203.0.113.9", destination_ip=DESTINATION)
        ah = find_first_delay_hop(a, warning_limit_ms=50, probe_floor_ms=0)
        bh = find_first_delay_hop(b, warning_limit_ms=50, probe_floor_ms=0)
        result = compare_first_delay_hops(ah, bh, a, b)
        self.assertTrue(result.agrees)
        self.assertFalse(result.tolerance_applied)

    def test_adjacent_hop_tolerance_requires_lower_slot_silent(self):
        a = parse_trace("1 1 ms 192.0.2.1\n2 100 ms 198.51.100.2\n3 110 ms 203.0.113.9", destination_ip=DESTINATION)
        b = parse_trace("1 1 ms 192.0.2.1\n2 * * *\n3 100 ms 198.51.100.3\n4 110 ms 203.0.113.9", destination_ip=DESTINATION)
        ah = find_first_delay_hop(a, warning_limit_ms=50, probe_floor_ms=0)
        bh = find_first_delay_hop(b, warning_limit_ms=50, probe_floor_ms=0)
        result = compare_first_delay_hops(ah, bh, a, b)
        self.assertTrue(result.agrees)
        self.assertTrue(result.tolerance_applied)
        self.assertEqual(result.first_delay_hop.hop_no, 2)

    def test_different_ip_without_silent_tolerance_disagrees(self):
        a = parse_trace("1 100 ms 198.51.100.2\n2 110 ms 203.0.113.9", destination_ip=DESTINATION)
        b = parse_trace("1 100 ms 198.51.100.3\n2 110 ms 203.0.113.9", destination_ip=DESTINATION)
        ah = find_first_delay_hop(a, warning_limit_ms=50, probe_floor_ms=0)
        bh = find_first_delay_hop(b, warning_limit_ms=50, probe_floor_ms=0)
        self.assertEqual(compare_first_delay_hops(ah, bh, a, b).reason, "traces disagree")

    def test_trace_must_reach_destination(self):
        trace = parse_trace("1 1 ms 192.0.2.1", destination_ip=DESTINATION)
        self.assertFalse(trace.reached_destination)

    def test_unparseable_trace_cannot_agree(self):
        first = parse_trace("trace output format not recognised", destination_ip=DESTINATION)
        second = parse_trace((FIXTURES / "windows_trace.txt").read_text(), destination_ip=DESTINATION)
        second_hop = find_first_delay_hop(second, warning_limit_ms=90, probe_floor_ms=0)
        result = compare_first_delay_hops(None, second_hop, first, second)
        self.assertFalse(result.agrees)
        self.assertEqual(result.reason, "trace failed")

    def test_mock_runner_replays_saved_fixture(self):
        result = replay(FIXTURES / "windows_trace.txt", destination_ip=DESTINATION,
                        warning_limit_ms=90)
        self.assertEqual(result["parse_status"], "parsed")
        self.assertEqual(result["first_delay_hop"]["ip"], "198.51.100.3")


if __name__ == "__main__":
    unittest.main()
