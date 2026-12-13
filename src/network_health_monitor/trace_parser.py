"""Parsers and agreement logic for saved Windows/Linux traceroute output."""

from __future__ import annotations

import ipaddress
import re
import statistics
from dataclasses import dataclass
from typing import Iterable


_HOP_LINE = re.compile(r"^\s*(\d+)\s+(.*)$")
_IP = re.compile(r"(?<![\w.])(?:\d{1,3}(?:\.\d{1,3}){3}|[0-9A-Fa-f:]*:[0-9A-Fa-f:.]+)(?![\w.])")
_RTT = re.compile(r"(?<![\w.])(<\s*\d+(?:\.\d+)?|\d+(?:\.\d+)?)\s*ms\b", re.IGNORECASE)


@dataclass(frozen=True)
class Hop:
    number: int
    ip: str | None
    rtts_ms: tuple[float, ...]
    median_rtt_ms: float | None
    reply_count: int
    single_reply: bool
    silent: bool


@dataclass(frozen=True)
class ParsedTrace:
    trace_no: int
    hops: tuple[Hop, ...]
    parse_status: str
    reached_destination: bool
    destination_ip: str | None
    errors: tuple[str, ...] = ()


def _normalise_ip(candidate: str) -> str | None:
    try:
        return str(ipaddress.ip_address(candidate.strip("[](),")))
    except ValueError:
        return None


def _extract_ip(line: str) -> str | None:
    for match in _IP.finditer(line):
        ip = _normalise_ip(match.group(0))
        if ip is not None:
            return ip
    return None


def _extract_rtts(line: str) -> tuple[float, ...]:
    values: list[float] = []
    for match in _RTT.finditer(line):
        token = match.group(1).replace(" ", "")
        values.append(1.0 if token.startswith("<") else float(token))
    return tuple(values)


def parse_trace(text: str, *, trace_no: int = 1, destination_ip: str | None = None) -> ParsedTrace:
    """Parse a saved `tracert` or `traceroute` transcript without running a tool."""
    normal_destination = _normalise_ip(destination_ip) if destination_ip else None
    hops: list[Hop] = []
    errors: list[str] = []
    saw_hop_line = False

    for line in text.splitlines():
        match = _HOP_LINE.match(line)
        if not match:
            continue
        saw_hop_line = True
        number = int(match.group(1))
        body = match.group(2)
        rtts = _extract_rtts(body)
        ip = _extract_ip(body)
        # A hostname without an address can still have replies, but ownership and
        # trace matching require an address, so retain the hop and report it.
        hops.append(Hop(
            number=number,
            ip=ip,
            rtts_ms=rtts,
            median_rtt_ms=statistics.median(rtts) if rtts else None,
            reply_count=len(rtts),
            single_reply=len(rtts) == 1,
            silent=len(rtts) == 0,
        ))
        if rtts and ip is None:
            errors.append(f"hop {number} has replies but no parseable IP")

    if not saw_hop_line:
        status = "unparseable"
    elif errors:
        status = "partial"
    else:
        status = "parsed"

    reached = bool(normal_destination and any(h.ip == normal_destination for h in hops))
    return ParsedTrace(
        trace_no=trace_no,
        hops=tuple(hops),
        parse_status=status,
        reached_destination=reached,
        destination_ip=normal_destination,
        errors=tuple(errors),
    )


@dataclass(frozen=True)
class DelayHop:
    hop_no: int
    ip: str
    rtt_ms: float
    limit_w_ms: float
    reply_count: int
    single_reply: bool


def find_first_delay_hop(trace: ParsedTrace, *, warning_limit_ms: float, probe_floor_ms: float) -> DelayHop | None:
    """Find the first sustained above-W responding hop, including destination."""
    w = warning_limit_ms + probe_floor_ms
    responding = [h for h in trace.hops if not h.silent and h.median_rtt_ms is not None]
    for index, hop in enumerate(responding):
        if hop.ip is None or hop.median_rtt_ms is None or hop.median_rtt_ms <= w:
            continue
        later = responding[index:]
        if all(item.median_rtt_ms is not None and item.median_rtt_ms > w for item in later):
            return DelayHop(hop.number, hop.ip, hop.median_rtt_ms, w, hop.reply_count, hop.single_reply)
    return None


@dataclass(frozen=True)
class TraceAgreement:
    agrees: bool
    first_delay_hop: DelayHop | None
    tolerance_applied: bool
    reason: str | None


def compare_first_delay_hops(first: DelayHop | None, second: DelayHop | None,
                             first_trace: ParsedTrace, second_trace: ParsedTrace) -> TraceAgreement:
    """Apply the approved deterministic two-trace agreement rule."""
    if first_trace.parse_status != "parsed" or second_trace.parse_status != "parsed":
        return TraceAgreement(False, None, False, "trace failed")
    if not first_trace.reached_destination or not second_trace.reached_destination:
        return TraceAgreement(False, None, False, "trace failed")
    if first is None and second is None:
        return TraceAgreement(True, None, False, None)
    if first is None or second is None:
        return TraceAgreement(False, None, False, "traces disagree")
    if first.ip == second.ip:
        chosen = first if first.hop_no <= second.hop_no else second
        return TraceAgreement(True, chosen, False, None)

    lower, higher = (first, second) if first.hop_no < second.hop_no else (second, first)
    lower_trace, higher_trace = (first_trace, second_trace) if first.hop_no < second.hop_no else (second_trace, first_trace)
    if higher.hop_no == lower.hop_no + 1:
        lower_slot = next((h for h in higher_trace.hops if h.number == lower.hop_no), None)
        if lower_slot is not None and lower_slot.silent:
            return TraceAgreement(True, lower, True, None)
    return TraceAgreement(False, None, False, "traces disagree")


def hops_as_dicts(hops: Iterable[Hop]) -> list[dict[str, object]]:
    return [{
        "hop_no": hop.number,
        "ip": hop.ip,
        "rtts_ms": list(hop.rtts_ms),
        "median_rtt_ms": hop.median_rtt_ms,
        "reply_count": hop.reply_count,
        "single_reply": hop.single_reply,
        "silent": hop.silent,
    } for hop in hops]
