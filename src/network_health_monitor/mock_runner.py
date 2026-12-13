"""Replay saved trace transcripts; this module never invokes network tools."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .trace_parser import find_first_delay_hop, hops_as_dicts, parse_trace


def replay(path: Path, *, trace_no: int = 1, destination_ip: str | None = None,
           warning_limit_ms: float | None = None, probe_floor_ms: float = 0.0) -> dict[str, object]:
    text = path.read_text(encoding="utf-8")
    trace = parse_trace(text, trace_no=trace_no, destination_ip=destination_ip)
    delay = None
    if warning_limit_ms is not None:
        delay_obj = find_first_delay_hop(trace, warning_limit_ms=warning_limit_ms,
                                         probe_floor_ms=probe_floor_ms)
        if delay_obj:
            delay = {
                "hop_no": delay_obj.hop_no,
                "ip": delay_obj.ip,
                "rtt_ms": delay_obj.rtt_ms,
                "limit_w_ms": delay_obj.limit_w_ms,
                "reply_count": delay_obj.reply_count,
                "single_reply": delay_obj.single_reply,
            }
    return {
        "trace_no": trace.trace_no,
        "parse_status": trace.parse_status,
        "reached_destination": trace.reached_destination,
        "destination_ip": trace.destination_ip,
        "hops": hops_as_dicts(trace.hops),
        "first_delay_hop": delay,
        "errors": list(trace.errors),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Replay a saved traceroute transcript (no network access).")
    parser.add_argument("transcript", type=Path)
    parser.add_argument("--trace-no", type=int, default=1)
    parser.add_argument("--destination-ip")
    parser.add_argument("--warning-limit-ms", type=float)
    parser.add_argument("--probe-floor-ms", type=float, default=0.0)
    args = parser.parse_args(argv)
    print(json.dumps(replay(args.transcript, trace_no=args.trace_no,
                            destination_ip=args.destination_ip,
                            warning_limit_ms=args.warning_limit_ms,
                            probe_floor_ms=args.probe_floor_ms), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
