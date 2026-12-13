"""Level-two, per-address diagnosis and agreed route-boundary detection."""

from __future__ import annotations

import ipaddress
import re
from statistics import median
from typing import Any, Callable

from .configuration import LoadedConfiguration
from .measurements import curl_sample, ping_sample
from .platform_tools import PingResult, run_trace
from .trace_parser import compare_first_delay_hops, find_first_delay_hop, hops_as_dicts, parse_trace


def _metric_rating(value: float | None, limits: dict[str, Any]) -> str | None:
    if value is None:
        return None
    if value > float(limits["warning"]):
        warning = float(limits["warning"])
        return "Warning" if warning > 0 and value <= warning * 1.1 else "Bad"
    if value > float(limits["healthy"]):
        return "Warning"
    return "Healthy"


def _all_our_addresses(target_result: dict[str, Any]) -> list[tuple[int, str]]:
    found: set[tuple[int, str]] = set()
    for sample in target_result.get("dns", {}).get("ours", []):
        answers = sample.get("answers", {})
        for record_type, family in (("A", 4), ("AAAA", 6)):
            for answer in answers.get(record_type, []):
                try:
                    address = str(ipaddress.ip_address(answer["address"]))
                except (ValueError, KeyError, TypeError):
                    continue
                found.add((family, address))
    return sorted(found, key=lambda item: (item[0], int(ipaddress.ip_address(item[1]))))


def _network_contains(address: str, prefixes: list[str]) -> bool:
    ip = ipaddress.ip_address(address)
    return any(ip in ipaddress.ip_network(prefix, strict=False) for prefix in prefixes)


def _classify_hop(config: LoadedConfiguration, hop: dict[str, Any], traces: list[dict[str, Any]]) -> tuple[str, str]:
    network = config.settings["network_classification"]
    own = network.get("own_network_prefixes", [])
    upstream = network.get("upstream_internal_prefixes", [])
    border = network.get("border_router")
    address = hop["ip"]
    if own and _network_contains(address, own):
        return "inside", "own_network_prefixes"
    if upstream and _network_contains(address, upstream):
        return "beyond", "upstream_internal_prefixes"
    if border:
        for trace in traces:
            border_hops = [item["hop_no"] for item in trace["parsed_hops"] if item.get("ip") == border]
            if border_hops:
                return ("inside" if hop["hop_no"] <= min(border_hops) else "beyond"), "border_router_position"
        return "ownership_not_configured", "border_router_not_observed"
    if own:
        return "beyond", "outside_own_network_prefixes"
    return "ownership_not_configured", "no_network_boundary_configured"


def _is_network_unreachable(value: str | None) -> bool:
    return bool(value and re.search(r"network\s+unreachable|no route to host", value, re.I))


def _rate_ip(config: LoadedConfiguration, target: dict[str, Any], ping: PingResult,
             web: dict[str, Any]) -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
    profile = config.profile
    limits = profile["rtt_ms"][target["region"]]
    ratings: list[tuple[str, str, Any]] = []
    metrics: dict[str, Any] = {}
    if web.get("exit_code") not in (None, 0) or not web.get("ok"):
        ratings.append(("curl", "Bad", web.get("error") or "curl failed"))
    status = int(web.get("http_status", 0) or 0)
    if status >= 500:
        ratings.append(("http_status", "Bad", status))
    if ping.supported:
        metrics["ping_avg_ms"] = ping.avg_ms
        metrics["loss_pct"] = ping.loss_pct
        metrics["jitter_ms"] = ping.jitter_ms
        for name, value, configured in (
            ("ping_rtt", ping.avg_ms, limits),
            ("packet_loss", ping.loss_pct, profile["loss_pct"]),
            ("jitter", ping.jitter_ms, profile["jitter_ms"]),
        ):
            rating = _metric_rating(value, configured)
            if rating and (name != "jitter" or profile.get("calibration") != "starter"):
                ratings.append((name, rating, value))

    lookup = web.get("time_namelookup_ms")
    connect = web.get("time_connect_ms")
    appconnect = web.get("time_appconnect_ms")
    starttransfer = web.get("time_starttransfer_ms")
    connect_ms = connect - lookup if connect is not None and lookup is not None else None
    tls_ms = appconnect - connect if appconnect is not None and connect is not None else None
    total_ms = web.get("time_total_ms")
    server_wait_ms = starttransfer - appconnect if starttransfer is not None and appconnect is not None else None
    download_ms = total_ms - starttransfer if total_ms is not None and starttransfer is not None else None
    metrics.update({"connect_ms": connect_ms, "tls_ms": tls_ms, "total_ms": total_ms,
                    "ttfb_ms": starttransfer, "tls_version": web.get("tls_version"),
                    "tls_version_status": web.get("tls_version_status", "unavailable"),
                    "server_wait_ms": server_wait_ms, "download_ms": download_ms,
                    "http_status": status, "remote_ip": web.get("remote_ip"),
                    "connect_ratio_status": "unavailable", "tls_ratio_status": "unavailable"})
    for name, value, configured in (("ttfb_ms", starttransfer, profile["ttfb_ms"]),):
        rating = _metric_rating(value, configured)
        if rating:
            ratings.append((name, rating, value))
    connect_profile = profile["connect_ratio"]
    if connect_ms is not None and connect_ms < connect_profile["min_connect_ms"]:
        metrics["connect_ratio"] = "skipped"
        metrics["connect_ratio_status"] = "skipped"
    elif connect_ms is not None:
        denominator = ping.avg_ms if ping.supported and ping.loss_pct != 100 and ping.avg_ms is not None else limits["healthy"]
        ratio = connect_ms / max(1.0, float(denominator))
        metrics["connect_ratio"] = ratio
        metrics["connect_ratio_status"] = "measured"
        rating = _metric_rating(ratio, connect_profile)
        if rating:
            ratings.append(("connect_ratio", rating, ratio))
    tls_profile = profile["tls_ratio"]
    if tls_ms is not None and tls_ms < tls_profile["min_tls_ms"]:
        metrics["tls_ratio"] = "skipped"
        metrics["tls_ratio_status"] = "skipped"
    elif tls_ms is not None and connect_ms is not None:
        ratio = tls_ms / max(1.0, connect_ms)
        metrics["tls_ratio"] = ratio
        metrics["tls_ratio_status"] = "measured"
        rating = _metric_rating(ratio, tls_profile)
        if rating:
            ratings.append(("tls_ratio", rating, ratio))
    severity = {"Healthy": 0, "Warning": 1, "Bad": 2}
    reachable_http = web.get("ok") and 200 <= status <= 499
    rating = max((entry[1] for entry in ratings), key=lambda value: severity[value],
                 default="Healthy" if reachable_http else "Unclear")
    reasons = [{"metric": name, "rating": value, "evidence": evidence}
               for name, value, evidence in ratings if value == rating]
    return rating, metrics, reasons


def diagnose_target(config: LoadedConfiguration, target: dict[str, Any], target_result: dict[str, Any], *,
                    ping_fn: Callable[..., PingResult] = ping_sample,
                    curl_fn: Callable[..., dict[str, Any]] = curl_sample,
                    trace_fn: Callable[..., tuple[str, int | None, str | None]] = run_trace,
                    progress_fn: Callable[[str], None] | None = None,
                    telemetry: Any = None,
                    mode: str = "escalation",
                    loss_probe_count: int | None = None) -> tuple[dict[str, Any], list[dict[str, Any]], list[str]]:
    """Escalate one confirmed problem, limiting address, ping, and route work."""
    from collections import Counter

    all_addresses = _all_our_addresses(target_result)
    try:
        literal_ip = str(ipaddress.ip_address(target["host"]))
    except (ValueError, KeyError, TypeError):
        literal_ip = None
    if literal_ip:
        family = ipaddress.ip_address(literal_ip).version
        all_addresses = [(family, literal_ip)]
    if target.get("ping_address"):
        pin = str(target["ping_address"])
        family = ipaddress.ip_address(pin).version
        if (family, pin) not in all_addresses:
            all_addresses.insert(0, (family, pin))
    settings = config.settings
    sampling = settings["sampling"]
    region_limits = config.profile["rtt_ms"][target["region"]]
    url = target.get("url") or f"https://{target['host']}/"
    report = progress_fn or (lambda _message: None)
    observations: list[str] = []
    if not all_addresses:
        return ({"available": False, "reason": "no usable addresses returned by operator resolver",
                 "traces": [], "traces_agree": False, "first_delay_hop": None}, [], observations)

    if not target.get("https", True):
        report("Deep address, HTTPS and route diagnosis skipped: target is configured as ping-only")
        return ({"available": False, "reason": "target is ping-only; route diagnosis requires HTTPS timing evidence",
                 "traces": [], "traces_agree": False, "first_delay_hop": None,
                 "loss_probe": {}}, [], observations)

    recent_samples = target_result.get("raw_samples", [])
    used_ips = Counter(sample.get("ping", {}).get("target") or sample.get("web", {}).get("remote_ip")
                       for sample in recent_samples
                       if sample.get("ping", {}).get("target") or sample.get("web", {}).get("remote_ip"))
    used_ip = (used_ips.most_common(1)[0][0] if used_ips else
               (target.get("ping_address") or all_addresses[0][1]))
    ordered = sorted(all_addresses, key=lambda pair: (pair[1] != used_ip, pair[0]))
    max_addresses = int(sampling["max_addresses_per_target"])
    selected = ordered[:max_addresses]
    if len(ordered) > len(selected):
        observations.append(f"address checks capped at {max_addresses}; {len(ordered) - len(selected)} addresses skipped")

    per_ip: list[dict[str, Any]] = []
    for family, address in selected:
        report(f"  Address check {address} (IPv{family}): one pinned HTTPS sample and {sampling['per_address_pings']} pings")
        ping_args = {"count": int(sampling["per_address_pings"]), "timeout_s": sampling["ping_timeout_s"]}
        if telemetry is not None and ping_fn is ping_sample:
            ping_args["hard_timeout_s"] = telemetry.remaining_s
            if telemetry.verbose:
                ping_args["on_reply"] = lambda line: report(f"    ping> {line.strip()}") if re.search(
                    r"(?:reply from|bytes from|request timed out|destination host unreachable)", line, re.I) else None
        call_ping = lambda: ping_fn(address, **ping_args)
        ping = telemetry.run("address_ping", target["host"], "ping", call_ping) if telemetry else call_ping()
        web_timeout = min(float(sampling["curl_timeout_s"]), telemetry.remaining_s) if telemetry else sampling["curl_timeout_s"]
        web_kwargs = {"timeout_s": web_timeout,
                      "connect_timeout_s": min(float(sampling["curl_connect_timeout_s"]), web_timeout),
                      "resolve": (target["host"], address)}
        if telemetry is not None and curl_fn is curl_sample:
            web_kwargs["hard_timeout_s"] = telemetry.remaining_s
        call_web = lambda: curl_fn(url, **web_kwargs)
        web = telemetry.run("address_web_sample", target["host"], "HTTPS", call_web) if telemetry else call_web()
        if family == 6 and _is_network_unreachable(f"{ping.error or ''} {ping.raw or ''} {web.get('error') or ''}"):
            observations.append("IPv6 unavailable: network unreachable; IPv6 address check skipped")
            per_ip.append({"ip": address, "family": family, "rating": "Unclear", "skipped": True,
                           "skip_reason": "IPv6 unavailable: network unreachable", "ping": ping.__dict__, "web": web})
            continue
        rating, metrics, reason = _rate_ip(config, target, ping, web)
        per_ip.append({"ip": address, "family": family, "rating": rating, "rating_reason": reason,
                       "metrics": metrics, "ping": ping.__dict__, "web": web, "traces": [],
                       "loss_probe": None})

    active = [item for item in per_ip if not item.get("skipped")]
    if not active:
        return ({"available": False, "reason": "no address could be tested", "traces": [],
                 "traces_agree": False, "first_delay_hop": None}, per_ip, observations)

    def severity(item: dict[str, Any]) -> tuple[int, int, float]:
        rank = {"Bad": 3, "Warning": 2, "Healthy": 1, "Unclear": 0}.get(item.get("rating"), 0)
        metrics = item.get("metrics", {})
        return (rank, len(item.get("rating_reason", [])), float(metrics.get("ping_avg_ms") or 0))

    worst = max(active, key=severity)
    # A confirmed Bad target gets one longer loss probe on its worst address only.
    count = int(loss_probe_count or sampling["loss_probe_count"])
    report(f"  Loss probe: {count} pings to worst address {worst['ip']} only")
    loss_args = {"count": count, "timeout_s": sampling["ping_timeout_s"]}
    if telemetry is not None and ping_fn is ping_sample:
        loss_args["hard_timeout_s"] = telemetry.remaining_s
        if telemetry.verbose:
            loss_args["on_reply"] = lambda line: report(f"    ping> {line.strip()}") if re.search(
                r"(?:reply from|bytes from|request timed out|destination host unreachable)", line, re.I) else None
    loss_call = lambda: ping_fn(worst["ip"], **loss_args)
    loss_result = telemetry.run("loss_probe", target["host"], "ping", loss_call) if telemetry else loss_call()
    worst["loss_probe"] = loss_result.__dict__

    connect_ratio = target_result.get("metrics", {}).get("connect_ratio_median")
    tls_ratio = target_result.get("metrics", {}).get("tls_ratio_median")
    download_ms = target_result.get("metrics", {}).get("download_ms_median")
    packet_size_needed = (
        connect_ratio is not None and connect_ratio <= config.profile["connect_ratio"]["healthy"] and
        ((tls_ratio is not None and _metric_rating(tls_ratio, config.profile["tls_ratio"]) in {"Warning", "Bad"}) or
         (download_ms is not None and download_ms > float(config.profile["total_ms"]["healthy"])))
    )
    packet_size_checks = []
    if packet_size_needed:
        for packet_size in (1472, 1400, 1300):
            report(f"  Checking do-not-fragment packet size {packet_size} bytes on {worst['ip']}")
            size_kwargs = {"count": int(sampling["loss_probe_count"]),
                           "timeout_s": sampling["ping_timeout_s"],
                           "packet_size": packet_size, "do_not_fragment": True}
            if telemetry is not None and ping_fn is ping_sample:
                size_kwargs["hard_timeout_s"] = telemetry.remaining_s
            size_call = lambda: ping_fn(worst["ip"], **size_kwargs)
            size_result = telemetry.run("packet_size_ping", target["host"], "ping", size_call) if telemetry else size_call()
            packet_size_checks.append({"size_bytes": packet_size, **size_result.__dict__})
    worst["packet_size_checks"] = packet_size_checks

    # Trace only the worst address. The second trace confirms a first delay hop.
    trace_records: list[dict[str, Any]] = []
    first_hop = None
    hop_class = None
    classification_method = None
    traces_agree = False
    trace_reason = None
    tolerance_applied = False
    family = int(worst["family"])
    trace_limit = min(float(sampling["trace_timeout_s"]), telemetry.remaining_s) if telemetry else float(sampling["trace_timeout_s"])
    trace_kwargs = {"max_hops": int(sampling["trace_max_hops"]), "timeout_s": trace_limit,
                    "family": family, "wait_ms": int(sampling["trace_wait_ms"]),
                    "silent_hop_limit": int(sampling["trace_stop_after_silent_hops"]),
                    "on_hop": report}
    def run_one_trace(trace_no: int) -> tuple[Any, dict[str, Any]]:
        report(f"  Route trace {trace_no}: {worst['ip']} (max {sampling['trace_max_hops']} hops)")
        call = lambda: trace_fn(worst["ip"], **trace_kwargs)
        result = telemetry.run("route_trace", target["host"], "trace", call) if telemetry else call()
        raw, return_code, error = result
        parsed = parse_trace(raw, trace_no=trace_no, destination_ip=worst["ip"])
        candidate = find_first_delay_hop(parsed, warning_limit_ms=region_limits["warning"],
                                         probe_floor_ms=settings["probe_floor_ms"])
        record = {"trace_no": trace_no, "raw_output": raw,
                  "parsed_hops": [{"hop_no": hop["hop_no"], "ip": hop["ip"], "rtts_ms": hop["rtts_ms"],
                                   "median_rtt_ms": hop["median_rtt_ms"], "reply_count": hop["reply_count"],
                                   "silent": hop["silent"], "single_reply": hop["single_reply"]}
                                  for hop in hops_as_dicts(parsed.hops)],
                  "parse_status": parsed.parse_status, "reached_destination": parsed.reached_destination,
                  "exit_code": return_code, "error": error}
        return (parsed, candidate), record

    (trace1, delay1), record1 = run_one_trace(1)
    trace_records.append(record1)
    if trace1.parse_status != "parsed" or not trace1.reached_destination:
        trace_reason = "trace failed"
    elif delay1 is None:
        traces_agree = True
        record1["second_trace_skipped"] = True
        record1["second_trace_skip_reason"] = "first trace found no delay hop"
    else:
        (trace2, delay2), record2 = run_one_trace(2)
        trace_records.append(record2)
        agreement = compare_first_delay_hops(delay1, delay2, trace1, trace2)
        traces_agree = agreement.agrees
        tolerance_applied = agreement.tolerance_applied
        trace_reason = agreement.reason
        if agreement.agrees and agreement.first_delay_hop:
            first_hop = {"hop_no": agreement.first_delay_hop.hop_no, "ip": agreement.first_delay_hop.ip,
                         "rtt_ms": agreement.first_delay_hop.rtt_ms,
                         "limit_w_ms": agreement.first_delay_hop.limit_w_ms,
                         "reply_count": agreement.first_delay_hop.reply_count,
                         "single_reply": agreement.first_delay_hop.single_reply}
            hop_class, classification_method = _classify_hop(config, first_hop, trace_records)

    worst["traces"] = trace_records
    for item in active:
        if item is not worst:
            item["traces_skipped_reason"] = "route tracing is limited to the worst address"
    diagnosis = {"available": True, "traces": trace_records, "traces_agree": traces_agree,
                 "tolerance_applied": tolerance_applied, "loss_probe": {worst["ip"]: loss_result.__dict__},
                 "first_delay_hop": first_hop, "hop_class": hop_class,
                 "classification_method": classification_method, "trace_reason": trace_reason,
                 "second_trace_skipped": len(trace_records) == 1,
                 "packet_size_check_ran": bool(packet_size_checks),
                 "packet_size_checks": packet_size_checks,
                 "address_summary": {"tested": len(active), "limit": max_addresses,
                                     "worst_address": worst["ip"]}}
    return diagnosis, per_ip, observations
