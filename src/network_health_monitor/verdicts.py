"""Fixed-order V1–V9 verdict rules and wide-reference assessment."""

from __future__ import annotations

from statistics import median
from typing import Any

from .comparison import RunFile, compare_target_records


def assess_wide_problem(targets: list[dict[str, Any]], *, probe_region: str) -> tuple[dict[str, Any], list[str]]:
    references = [target for target in targets if target.get("reference")]
    observations: list[str] = []
    if len(references) < 2:
        warning = "wide-problem rule unavailable: fewer than two reference services are configured"
        return {"available": False, "detected": False, "reason": warning, "bad_references": []}, [warning]
    local_refs = [target for target in references if target.get("region") == probe_region]
    bad_refs = [target for target in references if target.get("rating") == "Bad"]
    local_bad = [target for target in local_refs if target.get("rating") == "Bad"]
    if not local_refs:
        if len(bad_refs) >= 2:
            warning = "no reference is configured in probe_region; wide-problem near condition waived"
            return {"available": True, "detected": True, "fallback_warning": warning,
                    "bad_references": [target["host"] for target in bad_refs]}, [warning]
        return {"available": True, "detected": False, "bad_references": [target["host"] for target in bad_refs]}, observations
    if len(bad_refs) >= 2 and local_bad:
        return {"available": True, "detected": True, "bad_references": [target["host"] for target in bad_refs],
                "local_bad_references": [target["host"] for target in local_bad]}, observations
    if len(bad_refs) >= 2 and not local_bad:
        observations.append("long-distance references degraded, local references healthy")
    return {"available": True, "detected": False, "bad_references": [target["host"] for target in bad_refs]}, observations


def _dns_v2_evidence(target: dict[str, Any], dns_warning_ms: float) -> dict[str, Any] | None:
    dns = target.get("dns", {})
    ours = dns.get("ours", [])
    our_usable = [sample for sample in ours if sample.get("usable")]
    our_times = [sample.get("query_ms") for sample in our_usable if sample.get("query_ms") is not None]
    ours_bad = not our_usable or (bool(our_times) and median(our_times) > dns_warning_ms)
    if not ours_bad:
        return None
    public_answers: list[str] = []
    public_evidence: dict[str, Any] = {}
    for resolver_key, samples in dns.items():
        if resolver_key == "ours":
            continue
        usable = [sample for sample in samples if sample.get("usable")]
        times = [sample.get("query_ms") for sample in usable if sample.get("query_ms") is not None]
        normally = bool(usable and times and median(times) <= dns_warning_ms)
        public_evidence[resolver_key] = {"usable_samples": len(usable), "median_ms": median(times) if times else None,
                                         "answers_normally": normally}
        if normally:
            public_answers.append(resolver_key)
    if not public_answers:
        return None
    return {"our_resolver_bad": True, "our_usable_samples": len(our_usable),
            "our_median_ms": median(our_times) if our_times else None,
            "public_resolvers": public_evidence, "public_resolvers_normal": public_answers,
            "resolver_results": dns}


def _timings_healthy(target: dict[str, Any], profile: dict[str, Any]) -> tuple[bool, list[str]]:
    metrics = target.get("metrics", {})
    reasons: list[str] = []
    dns = metrics.get("dns_ms_median")
    if dns is None or dns > profile["dns_ms"]["healthy"]:
        reasons.append("DNS timing is not proven Healthy")
    server_wait = metrics.get("server_wait_ms_median")
    if server_wait is None or server_wait > profile["server_wait_ms"]["healthy"]:
        reasons.append("server wait is not proven Healthy")
    region_limits = profile["rtt_ms"].get(target.get("region"), {})
    ping = metrics.get("ping_avg_ms_median")
    if target.get("ping_supported") and (ping is None or ping > region_limits.get("healthy", float("inf"))):
        reasons.append("ping timing is not Healthy")
    if metrics.get("connect_ms_median") is None:
        reasons.append("connect timing is missing")
    if metrics.get("tls_ms_median") is None:
        reasons.append("TLS timing is missing")
    for metric_name, profile_name in (("connect_ratio_median", "connect_ratio"), ("tls_ratio_median", "tls_ratio")):
        value = metrics.get(metric_name)
        duration_key = "connect_ms_median" if profile_name == "connect_ratio" else "tls_ms_median"
        min_key = "min_connect_ms" if profile_name == "connect_ratio" else "min_tls_ms"
        if value is None and metrics.get(duration_key) is not None and metrics[duration_key] >= profile[profile_name][min_key]:
            reasons.append(f"{profile_name} is missing for a duration above its minimum")
        elif value is not None and value > profile[profile_name]["healthy"]:
            reasons.append(f"{profile_name} is not Healthy")
    return not reasons, reasons


def _verdict(ident: str | None, text: str, evidence: Any, unclear_reason: list[str] | None = None) -> dict[str, Any]:
    return {"id": ident, "text": text, "evidence": evidence,
            "unclear_reason": unclear_reason or []}


def evaluate_target_verdict(target: dict[str, Any], *, run_valid: bool,
                            all_targets: list[dict[str, Any]], probe_region: str,
                            profile: dict[str, Any], wide_problem: dict[str, Any],
                            outside: dict[str, Any] | None = None) -> dict[str, Any]:
    """Apply verdict rules in the approved order. Healthy targets have no V-id."""
    if not run_valid:
        return _verdict("V1", "Invalid run", {"invalid_reason": target.get("invalid_reason")})
    rating = target.get("rating")
    if rating == "Healthy":
        return _verdict(None, "Healthy", {"rating": rating})

    dns_evidence = _dns_v2_evidence(target, float(profile["dns_ms"]["warning"]))
    if dns_evidence:
        return _verdict("V2", "DNS problem on our side", dns_evidence)

    if wide_problem.get("detected"):
        evidence = {"bad_references": wide_problem.get("bad_references", []),
                    "fallback_warning": wide_problem.get("fallback_warning")}
        return _verdict("V3", "Wide problem", evidence)

    http = target.get("http", {})
    statuses = http.get("statuses", [])
    server_errors = [status for status in statuses if isinstance(status, int) and 500 <= status <= 599]
    bad_reasons = target.get("rating_reason", [])
    sole_5xx = bool(server_errors and bad_reasons and all(reason.get("metric") == "http_status" for reason in bad_reasons))
    timing_ok, timing_reasons = _timings_healthy(target, profile)
    if sole_5xx and timing_ok:
        return _verdict("V4", "Destination error", {"http_5xx": server_errors, "timings_healthy": True})

    if outside and outside.get("outcome") == "destination problem" and rating == "Bad":
        return _verdict("V5", "Destination problem", {"outside_comparison": outside})

    per_ip = [item for item in target.get("per_ip_results", []) if not item.get("skipped")]
    bad_ips = [item for item in per_ip if item.get("rating") == "Bad"]
    healthy_ips = [item for item in per_ip if item.get("rating") == "Healthy"]
    if bad_ips and healthy_ips:
        return _verdict("V6", "Partial problem", {"bad_addresses": [item["ip"] for item in bad_ips],
                                                     "healthy_addresses": [item["ip"] for item in healthy_ips]})

    diagnosis = target.get("diagnosis") or {}
    first_hop = diagnosis.get("first_delay_hop")
    if first_hop and diagnosis.get("traces_agree") is True:
        return _verdict("V7", "Delay found on the route", {
            "first_delay_hop": first_hop,
            "hop_class": diagnosis.get("hop_class"),
            "classification_method": diagnosis.get("classification_method"),
            "wording": "likely boundary, not proof",
        })

    if rating == "Bad" and diagnosis.get("available") and diagnosis.get("traces_agree") is True and not first_hop:
        outside_healthy = outside and outside.get("outcome") == "our path"
        text = ("fault is on our side but not localised; escalate with the traces" if outside_healthy
                else "Bad but not localised; compare with another network")
        return _verdict("V8", text, {"outside_comparison": outside, "traces": diagnosis.get("traces", [])})

    if rating == "Warning":
        return _verdict("V9", "Warning only", {"rating_reason": target.get("rating_reason", [])})

    unclear: list[str] = []
    if not diagnosis.get("available"):
        unclear.append(diagnosis.get("reason") or "diagnosis evidence missing")
    if diagnosis.get("trace_reason"):
        unclear.append(diagnosis["trace_reason"])
    if timing_reasons and server_errors:
        unclear.extend(timing_reasons)
    if outside and outside.get("outcome") in {"inconclusive", "not compared"}:
        unclear.append("outside comparison is inconclusive or did not match this host")
    if not unclear:
        unclear.append("evidence is incomplete or contradictory")
    return _verdict("UNCLEAR", "Unclear", {"rating_reason": target.get("rating_reason", []),
                                            "outside_comparison": outside}, unclear)


def evaluate_run_verdicts(run: dict[str, Any], *, profile: dict[str, Any], probe_region: str,
                          outside_file: RunFile | None = None) -> tuple[dict[str, Any], list[str]]:
    targets = run.get("targets", [])
    wide_problem, observations = assess_wide_problem(targets, probe_region=probe_region)
    if not run.get("valid"):
        run["run_verdict"] = {"id": "V1", "text": "Invalid run",
                              "evidence": {"invalid_reason": run.get("invalid_reason")},
                              "unclear_reason": []}
    for target in targets:
        outside_result = None
        if outside_file is not None:
            outside_result = compare_target_records(run, target, outside_file)
            target.setdefault("comparison", outside_result)
        target["verdict"] = evaluate_target_verdict(
            target, run_valid=bool(run.get("valid")), all_targets=targets,
            probe_region=probe_region, profile=profile,
            wide_problem=wide_problem, outside=outside_result,
        )
    return wide_problem, observations
