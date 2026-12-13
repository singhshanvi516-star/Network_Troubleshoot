"""Probe self-checks and routine service sampling."""

from __future__ import annotations

import hashlib
import ipaddress
from collections import Counter
from functools import wraps
import re
import subprocess
import time
from datetime import timezone
from pathlib import Path
from statistics import median
from typing import Any, Callable

from .configuration import LoadedConfiguration
from .comparison import RunFile
from .diagnosis import diagnose_target
from .json_writer import save_run, utc_now
from .measurements import curl_sample, dns_sample, ping_sample
from .platform_tools import PingResult, discover_gateway, startup_capabilities
from .process_control import InterruptController, RunInterrupted
from .verdicts import assess_wide_problem, evaluate_run_verdicts


def _cpu_percent(*, interval: float) -> float:
    import psutil
    return float(psutil.cpu_percent(interval=interval))


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _median(values: list[float | int | None]) -> float | None:
    clean = [float(value) for value in values if value is not None]
    return median(clean) if clean else None


def _maximum(values: list[float | int | None]) -> float | None:
    clean = [float(value) for value in values if value is not None]
    return max(clean) if clean else None


class _RunTelemetry:
    """Collect elapsed time and progress for measurable run steps."""

    def __init__(self, budget_s: float, progress: Callable[[str], None], *, verbose: bool = False) -> None:
        self.started = time.perf_counter()
        self.budget_s = float(budget_s)
        self.progress = progress
        self.verbose = verbose
        self.steps: list[dict[str, Any]] = []

    def check_budget(self) -> None:
        if time.perf_counter() - self.started >= self.budget_s:
            raise RunInterrupted("time_budget")

    @property
    def remaining_s(self) -> float:
        return max(0.05, self.budget_s - (time.perf_counter() - self.started))

    def run(self, step: str, target: str | None, command_kind: str,
            function: Callable[[], Any]) -> Any:
        self.check_budget()
        began = time.perf_counter()
        started_at = utc_now().astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        timed_out = False
        exit_code: int | None = None
        if self.verbose:
            self.progress(f"    {step}: started")
        try:
            result = function()
            if isinstance(result, dict):
                exit_code = result.get("exit_code")
                error = str(result.get("error") or "")
                timed_out = "timed out" in error.casefold() or "timeout" in error.casefold()
            elif hasattr(result, "error"):
                error = str(getattr(result, "error") or "")
                timed_out = "timed out" in error.casefold() or "timeout" in error.casefold()
                exit_code = getattr(result, "exit_code", None)
                timed_out = timed_out or bool(getattr(result, "timed_out", False))
            elif isinstance(result, tuple) and len(result) >= 2:
                exit_code = result[1] if isinstance(result[1], int) else None
                error = str(result[2] or "") if len(result) >= 3 else ""
                timed_out = "timed out" in error.casefold() or "timeout" in error.casefold()
            return result
        except subprocess.TimeoutExpired:
            timed_out = True
            raise
        finally:
            elapsed_ms = round((time.perf_counter() - began) * 1000, 3)
            self.steps.append({"step": step, "target": target, "command_kind": command_kind,
                               "started_at": started_at, "elapsed_ms": elapsed_ms,
                               "timed_out": timed_out, "exit_code": exit_code})
            if self.verbose:
                self.progress(f"    {step}: finished in {elapsed_ms / 1000:.2f} s" + (" (timed out)" if timed_out else ""))

    def wait(self, seconds: float, target: str | None,
             sleep_fn: Callable[[float], None]) -> None:
        self.check_budget()
        allowed = min(float(seconds), max(0.0, self.budget_s - (time.perf_counter() - self.started)))
        if allowed <= 0:
            raise RunInterrupted("time_budget")
        self.run("retest_wait", target, "sleep", lambda: sleep_fn(allowed))
        if allowed < seconds:
            raise RunInterrupted("time_budget")

    def summary(self) -> dict[str, Any]:
        elapsed = (time.perf_counter() - self.started) * 1000
        phases: dict[str, float] = {}
        targets: dict[str, float] = {}
        for item in self.steps:
            name = str(item["step"])
            phase = name.split("_", 1)[0]
            phases[phase] = phases.get(phase, 0.0) + item["elapsed_ms"]
            target = item.get("target")
            if target:
                targets[target] = targets.get(target, 0.0) + item["elapsed_ms"]
        return {"total_elapsed_ms": round(elapsed, 3),
                "elapsed_by_phase_ms": {key: round(value, 3) for key, value in phases.items()},
                "elapsed_by_target_ms": {key: round(value, 3) for key, value in targets.items()},
                "five_slowest_steps": sorted(self.steps, key=lambda item: item["elapsed_ms"], reverse=True)[:5]}


def _interruptible_run(function: Callable[..., Any]) -> Callable[..., Any]:
    @wraps(function)
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        controller = InterruptController()
        with controller:
            kwargs["_interrupt_controller"] = controller
            return function(*args, **kwargs)
    return wrapped


def _metric_rating(value: float | None, limits: dict[str, Any]) -> str | None:
    if value is None:
        return None
    warning = float(limits["warning"])
    if value > warning:
        if warning > 0 and value <= warning * 1.1:
            return "Warning"
        return "Bad"
    if value > float(limits["healthy"]):
        return "Warning"
    return "Healthy"


def _rating_trigger_text(target: dict[str, Any], reason: dict[str, Any],
                        profile: dict[str, Any]) -> str:
    metric = reason.get("metric")
    names = {"ping_rtt": "Ping RTT", "packet_loss": "Packet loss", "jitter": "Ping jitter",
             "dns": "DNS", "ttfb_ms": "Time to first byte", "connect_ratio": "Connect ratio",
             "tls_ratio": "TLS ratio", "curl": "HTTPS request", "http_status": "HTTP status"}
    label = names.get(metric, str(metric or "measurement"))
    value = reason.get("evidence")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        limits = (profile.get("rtt_ms", {}).get(target.get("region")) if metric == "ping_rtt"
                  else profile.get({"packet_loss": "loss_pct", "jitter": "jitter_ms", "dns": "dns_ms",
                                   "ttfb_ms": "ttfb_ms", "connect_ratio": "connect_ratio",
                                   "tls_ratio": "tls_ratio"}.get(metric, "")))
        if limits:
            level = reason.get("rating")
            boundary = limits["warning"] if level == "Bad" else limits["healthy"]
            relation = "exceeds the configured Warning guide" if level == "Bad" else "is above the configured Healthy guide"
            region = f" for {target.get('region')}" if metric == "ping_rtt" else ""
            unit = "%" if metric == "packet_loss" else "×" if metric in {"connect_ratio", "tls_ratio"} else " ms"
            return f"{label} {value:.1f}{unit} {relation} of {boundary}{unit}{region}"
        return f"{label}: {value}"
    return f"{label}: {value}"


def _resolve_name(target: dict[str, Any]) -> str:
    return target.get("url") or f"https://{target['host']}/"


def _web_failure_signature(web: dict[str, Any]) -> str | None:
    if not web.get("ok"):
        error = str(web.get("error") or "request failed")
        lower = error.casefold()
        category = next((name for token, name in (("resolve", "dns"), ("timed out", "timeout"),
                                                    ("timeout", "timeout"), ("ssl", "tls"),
                                                    ("certificate", "tls"), ("connect", "connect"))
                         if token in lower), "curl_error")
        return f"curl:{category}"
    status = int(web.get("http_status", 0) or 0)
    return f"http:{status}" if 500 <= status <= 599 else None


def _collect_reference_routine(config: LoadedConfiguration, target: dict[str, Any], *,
                               dns_fn: Callable[..., Any], ping_fn: Callable[..., PingResult],
                               curl_fn: Callable[..., dict[str, Any]],
                               sleep_fn: Callable[[float], None], dns_available: bool,
                               telemetry: _RunTelemetry, progress_fn: Callable[[str], None],
                               verbose: bool) -> dict[str, Any]:
    samples = _collect_samples(
        config, target, dns_fn=dns_fn, ping_fn=ping_fn, curl_fn=curl_fn,
        sleep_fn=sleep_fn, sample_count=int(config.settings["sampling"]["samples_per_target"]),
        dns_available=dns_available, telemetry=telemetry,
        progress_fn=progress_fn,
        phase="reference",
    )
    result = _rate_target(config, target, samples, dns_available=dns_available)
    result["checks_run"] = [{"check": "reference_routine_pass", "reason": "needed to assess V3"},
                            {"check": "retest", "reason": "skipped: references are routine-only in diagnose"},
                            {"check": "deep_diagnosis", "reason": "skipped: references are routine-only in diagnose"}]
    return result


def _collect_samples(config: LoadedConfiguration, target: dict[str, Any], *,
                     dns_fn: Callable[..., Any], ping_fn: Callable[..., PingResult],
                     curl_fn: Callable[..., dict[str, Any]], sleep_fn: Callable[[float], None],
                     sample_count: int, dns_available: bool = True,
                     on_sample: Callable[[dict[str, Any]], None] | None = None,
                     progress_fn: Callable[[str], None] | None = None,
                     telemetry: _RunTelemetry | None = None,
                     phase: str = "initial") -> list[dict[str, Any]]:
    sampling = config.settings["sampling"]
    resolver_cfg = config.settings["resolvers"]
    resolvers = [("ours", resolver_cfg["ours"])] + [
        (f"public_{index + 1}", resolver) for index, resolver in enumerate(resolver_cfg["public"])
    ]
    url = _resolve_name(target)
    raw: list[dict[str, Any]] = []
    for sample_no in range(sample_count):
        sample_label = f"{phase} sample {sample_no + 1}/{sample_count}"
        dns_results: dict[str, Any] = {}
        if not target.get("https", True):
            dns_results = {name: {"usable": None, "skipped": True,
                                  "reason": "target is configured as ping-only"}
                           for name, _resolver in ([('ours', resolver_cfg['ours'])] +
                                                   [(f"public_{index + 1}", resolver)
                                                    for index, resolver in enumerate(resolver_cfg["public"])])}
            if progress_fn:
                progress_fn(f"{sample_label}: {target['host']} — DNS and HTTPS skipped (ping-only target)")
        elif progress_fn:
            progress_fn(f"{sample_label}: {target['host']} — starting DNS checks")
        if dns_available and target.get("https", True):
            for resolver_name, resolver in resolvers:
                if progress_fn:
                    progress_fn(f"  DNS {resolver_name}: querying {target['host']}")
                dns_kwargs = {"resolver_address": resolver}
                if telemetry and dns_fn is dns_sample:
                    dns_kwargs["timeout_s"] = min(5.0, telemetry.remaining_s / 2)
                call_dns = lambda: dns_fn(target["host"], **dns_kwargs)
                result = (telemetry.run("dns_query", target["host"], "DNS", call_dns)
                          if telemetry else call_dns())
                dns_results[resolver_name] = {
                    "resolver": result.resolver,
                    "answers": result.answers,
                    "usable": result.usable,
                    "query_ms": result.query_ms,
                    "errors": list(result.errors),
                }
                if progress_fn:
                    addresses = [answer["address"] for record in ("A", "AAAA")
                                 for answer in result.answers.get(record, [])]
                    answer_text = ", ".join(addresses) if addresses else "no usable address"
                    elapsed = f"{result.query_ms:.1f} ms" if result.query_ms is not None else "no timing"
                    progress_fn(f"  DNS {resolver_name}: {answer_text}; {elapsed}" +
                                (f"; errors: {'; '.join(result.errors)}" if result.errors else ""))
        if progress_fn and target.get("https", True):
            progress_fn(f"  HTTPS: requesting {url} (redirects are not followed)")
        if target.get("https", True):
            curl_timeout = min(float(sampling["curl_timeout_s"]), telemetry.remaining_s) if telemetry else sampling["curl_timeout_s"]
            curl_kwargs = {"timeout_s": curl_timeout,
                           "connect_timeout_s": min(float(sampling["curl_connect_timeout_s"]), curl_timeout)}
            if telemetry and curl_fn is curl_sample:
                curl_kwargs["hard_timeout_s"] = telemetry.remaining_s
            call_web = lambda: curl_fn(url, **curl_kwargs)
            web = (telemetry.run("web_sample", target["host"], "HTTPS", call_web) if telemetry else call_web())
            if progress_fn:
                lookup = web.get("time_namelookup_ms")
                connect = web.get("time_connect_ms")
                tls = web.get("time_appconnect_ms")
                first_byte = web.get("time_starttransfer_ms")
                total = web.get("time_total_ms")
                stage = lambda end, start: round(end - start, 1) if end is not None and start is not None else None
                shown = lambda value: f"{value:.1f}" if value is not None else "not measured"
                progress_fn(
                    f"  HTTPS result: HTTP {web.get('http_status') or 'no response'}; "
                    f"connected IP {web.get('remote_ip') or 'unknown'}; "
                    f"URL lookup (curl) {shown(lookup)} ms, TCP connect {shown(stage(connect, lookup))} ms, "
                    f"TLS setup {shown(stage(tls, connect))} ms, server wait {shown(stage(first_byte, tls))} ms, "
                    f"transfer tail {shown(stage(total, first_byte))} ms, total {shown(total)} ms"
                )
        else:
            web = {"enabled": False, "ok": None, "error": "disabled by target config"}
        ping_destination = target.get("ping_address") or web.get("remote_ip") or target["host"]
        if target.get("ping", True):
            if progress_fn:
                progress_fn(f"  Ping: {ping_destination}, {sampling['ping_count']} packets")
            ping_kwargs = {"count": sampling["ping_count"], "timeout_s": sampling["ping_timeout_s"]}
            if telemetry and ping_fn is ping_sample:
                ping_kwargs["hard_timeout_s"] = telemetry.remaining_s
            if ping_fn is ping_sample and progress_fn and telemetry and telemetry.verbose:
                def show_ping_reply(line: str) -> None:
                    if re.search(r"(?:reply from|bytes from|request timed out|destination host unreachable)", line, re.I):
                        progress_fn(f"    ping> {line.strip()}")
                ping_kwargs["on_reply"] = show_ping_reply
            call_ping = lambda: ping_fn(ping_destination, **ping_kwargs)
            ping = (telemetry.run("routine_ping", target["host"], "ping", call_ping)
                    if telemetry else call_ping())
            ping_data = {
                "target": ping_destination,
                "supported": ping.supported,
                "sent": ping.sent,
                "received": ping.received,
                "loss_pct": ping.loss_pct,
                "avg_ms": ping.avg_ms,
                "jitter_ms": ping.jitter_ms,
                "rtts_ms": list(ping.rtts_ms),
                "raw": ping.raw,
                "error": ping.error,
            }
        else:
            ping_data = {"target": None, "supported": None, "error": "disabled by target config"}
        sample = {"sample_no": sample_no + 1, "dns": dns_results, "web": web, "ping": ping_data}
        raw.append(sample)
        if on_sample:
            on_sample(sample)
        if progress_fn:
            status_parts = []
            if web.get("enabled") is not False:
                status_parts.append(f"HTTP {web.get('http_status') or 'no response'}; remote IP {web.get('remote_ip') or 'unknown'}")
            if ping_data.get("supported"):
                status_parts.append(
                    f"ping {ping_data.get('received')}/{ping_data.get('sent')} replies, "
                    f"loss {ping_data.get('loss_pct')}%, average {ping_data.get('avg_ms')} ms, "
                    f"jitter {ping_data.get('jitter_ms')} ms"
                )
            progress_fn(f"{sample_label}: {target['host']} — done ({'; '.join(status_parts) or 'no measurements'})")
        early_n = int(sampling["early_stop_failures"])
        recent_signatures = [_web_failure_signature(item["web"]) for item in raw[-early_n:]]
        if (phase in {"initial", "reference"} and len(raw) >= early_n and sample_count > early_n and
                recent_signatures[0] is not None and len(set(recent_signatures)) == 1):
            sample["early_stop_reason"] = f"first {early_n} web samples failed the same way"
            if progress_fn:
                progress_fn(f"  Stopping early: first {early_n} web samples failed the same way ({recent_signatures[0]})")
            break
        if sample_no + 1 < sample_count and sampling["sample_gap_s"] > 0:
            if progress_fn:
                progress_fn(f"  Waiting {sampling['sample_gap_s']} seconds before next sample")
            if telemetry:
                telemetry.wait(float(sampling["sample_gap_s"]), target["host"], sleep_fn)
            else:
                sleep_fn(sampling["sample_gap_s"])
    return raw


def _rate_target(config: LoadedConfiguration, target: dict[str, Any], samples: list[dict[str, Any]],
                 *, dns_available: bool = True) -> dict[str, Any]:
    profile = config.profile
    region_limits = profile["rtt_ms"][target["region"]]
    ratings: list[tuple[str, str, Any]] = []
    reasons: list[dict[str, Any]] = []

    ours_dns = [sample["dns"]["ours"] for sample in samples if "ours" in sample["dns"]]
    ours_times = [sample["query_ms"] for sample in ours_dns if sample["usable"]]
    dns_usable_count = sum(1 for item in ours_dns if item["usable"])
    if dns_available and target.get("https", True) and dns_usable_count == 0:
        ratings.append(("dns", "Bad", "operator resolver returned no usable A/AAAA address"))
    elif dns_available and target.get("https", True):
        dns_rating = _metric_rating(_median(ours_times), profile["dns_ms"])
        if dns_rating:
            ratings.append(("dns", dns_rating, _median(ours_times)))

    ping_samples = [sample["ping"] for sample in samples if sample["ping"].get("supported") is not None]
    ping_supported = any(item["supported"] for item in ping_samples)
    ping_avgs = [item["avg_ms"] for item in ping_samples if item["supported"]]
    ping_losses = [item["loss_pct"] for item in ping_samples if item["loss_pct"] is not None]
    ping_jitters = [item["jitter_ms"] for item in ping_samples if item["supported"]]
    avg_ms = _median(ping_avgs)
    loss_pct = _median(ping_losses)
    jitter_ms = _median(ping_jitters)
    if ping_supported:
        rating = _metric_rating(avg_ms, region_limits)
        if rating:
            ratings.append(("ping_rtt", rating, avg_ms))
        rating = _metric_rating(loss_pct, profile["loss_pct"])
        if rating:
            ratings.append(("packet_loss", rating, loss_pct))
        rating = _metric_rating(jitter_ms, profile["jitter_ms"])
        if rating and profile.get("calibration") != "starter":
            ratings.append(("jitter", rating, jitter_ms))

    web_samples = [sample["web"] for sample in samples if sample["web"].get("enabled", True)]
    failures = [sample for sample in web_samples if not sample.get("ok")]
    if failures:
        if len(failures) * 2 > len(web_samples):
            ratings.append(("curl", "Bad", f"{len(failures)}/{len(web_samples)} samples failed"))
        else:
            ratings.append(("curl", "Warning", "intermittent failures"))
    statuses = [int(sample.get("http_status", 0) or 0) for sample in web_samples if sample.get("ok")]
    restricted = any(400 <= status <= 499 for status in statuses)
    server_errors = [status for status in statuses if status >= 500]
    if server_errors:
        ratings.append(("http_status", "Bad", server_errors))
    connect_ms_values: list[float | None] = []
    tls_ms_values: list[float | None] = []
    server_wait_ms_values: list[float | None] = []
    download_ms_values: list[float | None] = []
    total_ms_values: list[float | None] = []
    ttfb_ms_values: list[float | None] = []
    for item in web_samples:
        lookup = item.get("time_namelookup_ms")
        connect = item.get("time_connect_ms")
        appconnect = item.get("time_appconnect_ms")
        connect_ms_values.append(connect - lookup if connect is not None and lookup is not None else None)
        tls_ms_values.append(appconnect - connect if appconnect is not None and connect is not None else None)
        starttransfer = item.get("time_starttransfer_ms")
        server_wait_ms_values.append(starttransfer - appconnect if starttransfer is not None and appconnect is not None else None)
        download_ms_values.append(item.get("time_total_ms") - starttransfer
                                  if item.get("time_total_ms") is not None and starttransfer is not None else None)
        total_ms_values.append(item.get("time_total_ms"))
        ttfb_ms_values.append(starttransfer)

    connect_ms = _median(connect_ms_values)
    tls_ms = _median(tls_ms_values)
    total_ms = _median(total_ms_values)
    ttfb_ms = _median(ttfb_ms_values)
    tls_versions = list(dict.fromkeys(item.get("tls_version") for item in web_samples
                                      if item.get("tls_version")))
    if ttfb_ms is not None:
        rating = _metric_rating(ttfb_ms, profile["ttfb_ms"])
        if rating:
            ratings.append(("ttfb_ms", rating, ttfb_ms))
    connect_ratios: list[float] = []
    tls_ratios: list[float] = []
    connect_ratio_statuses: list[str] = []
    tls_ratio_statuses: list[str] = []
    connect_profile = profile["connect_ratio"]
    tls_profile = profile["tls_ratio"]
    for index, sample in enumerate(samples):
        raw_web = sample["web"]
        sample_connect = raw_web.get("time_connect_ms")
        sample_lookup = raw_web.get("time_namelookup_ms")
        sample_appconnect = raw_web.get("time_appconnect_ms")
        sample_connect_ms = sample_connect - sample_lookup if sample_connect is not None and sample_lookup is not None else None
        sample_tls_ms = sample_appconnect - sample_connect if sample_appconnect is not None and sample_connect is not None else None
        matching_ping = sample["ping"]
        denominator = matching_ping.get("avg_ms") if matching_ping.get("supported") and matching_ping.get("loss_pct") != 100 else None
        if denominator is None:
            denominator = float(region_limits["healthy"])
        denominator = max(1.0, float(denominator))
        if sample_connect_ms is None:
            connect_status = "unavailable"
            connect_value: float | str | None = None
        elif sample_connect_ms < float(connect_profile["min_connect_ms"]):
            connect_status = "skipped"
            connect_value = "skipped"
        else:
            connect_status = "measured"
            connect_value = sample_connect_ms / denominator
            connect_ratios.append(connect_value)
        if sample_tls_ms is None or sample_connect_ms is None:
            tls_status = "unavailable"
            tls_value: float | str | None = None
        elif sample_tls_ms < float(tls_profile["min_tls_ms"]):
            tls_status = "skipped"
            tls_value = "skipped"
        else:
            tls_status = "measured"
            tls_value = sample_tls_ms / max(1.0, sample_connect_ms)
            tls_ratios.append(tls_value)
        sample["derived_metrics"] = {
            "connect_ms": sample_connect_ms,
            "connect_ratio": connect_value,
            "connect_ratio_status": connect_status,
            "tls_ms": sample_tls_ms,
            "tls_ratio": tls_value,
            "tls_ratio_status": tls_status,
        }
        connect_ratio_statuses.append(connect_status)
        tls_ratio_statuses.append(tls_status)
    connect_ratio = _median(connect_ratios)
    tls_ratio = _median(tls_ratios)
    if connect_ratio is not None:
        rating = _metric_rating(connect_ratio, connect_profile)
        if rating:
            ratings.append(("connect_ratio", rating, connect_ratio))
    if tls_ratio is not None:
        rating = _metric_rating(tls_ratio, tls_profile)
        if rating:
            ratings.append(("tls_ratio", rating, tls_ratio))

    # Starter thresholds are screening guides. Isolated latency-only Bad results
    # remain visible as Warning until the operator calibrates the profile.
    if profile.get("calibration") == "starter":
        hard_bad = any(rating == "Bad" and metric not in {"ping_rtt", "connect_ratio", "tls_ratio", "ttfb_ms"}
                       for metric, rating, _ in ratings)
        web_works = bool(web_samples) and not failures and not server_errors
        no_loss = bool(ping_samples) and all(item.get("loss_pct") == 0 for item in ping_samples if item.get("supported"))
        if not hard_bad and web_works and no_loss:
            ratings = [(metric, "Warning" if rating == "Bad" else rating, evidence)
                       for metric, rating, evidence in ratings]

    borderline: list[dict[str, Any]] = []
    threshold_map: dict[str, Any] = {"ping_rtt": region_limits, "packet_loss": profile["loss_pct"],
        "jitter": profile["jitter_ms"], "dns": profile["dns_ms"], "ttfb_ms": profile["ttfb_ms"],
        "connect_ratio": connect_profile, "tls_ratio": tls_profile}
    values = {"ping_rtt": avg_ms, "packet_loss": loss_pct, "jitter": jitter_ms,
              "dns": _median(ours_times), "ttfb_ms": ttfb_ms,
              "connect_ratio": connect_ratio, "tls_ratio": tls_ratio}
    for metric, value in values.items():
        configured = threshold_map[metric]
        if value is None:
            continue
        for boundary_name in ("healthy", "warning"):
            boundary = float(configured[boundary_name])
            if boundary and abs(float(value) - boundary) <= boundary * 0.1:
                borderline.append({"metric": metric, "boundary": boundary_name,
                                   "value": value, "limit": boundary, "band_pct": 10})

    severity = {"Healthy": 0, "Warning": 1, "Bad": 2}
    overall = max((rating for _, rating, _ in ratings), key=lambda rating: severity[rating], default="Healthy")
    for metric, rating, evidence in ratings:
        if rating == overall:
            reasons.append({"metric": metric, "rating": rating, "evidence": evidence})
    return {
        "host": target["host"],
        "category": target["category"],
        "region": target["region"],
        "region_source": target.get("region_source", "configured"),
        "reference": bool(target.get("reference", False)),
        "rating": overall,
        "rating_reason": reasons,
        "rating_notes": (["starter latency guide: latency-only Bad triggers were shown as Warning because HTTPS worked and no packet loss was measured"]
                         if profile.get("calibration") == "starter" and web_samples and not failures and not server_errors
                         and ping_samples and all(item.get("loss_pct") == 0 for item in ping_samples if item.get("supported"))
                         else []),
        "restricted": restricted,
        "unstable": bool(failures and len(failures) * 2 <= len(web_samples)),
        "ping_supported": ping_supported if target.get("ping", True) else False,
        "metrics": {
            "dns_ms_median": _median(ours_times),
            "dns_ms_worst": _maximum(ours_times),
            "ping_avg_ms_median": avg_ms,
            "ping_avg_ms_worst": _maximum(ping_avgs),
            "loss_pct_median": loss_pct,
            "loss_pct_worst": _maximum(ping_losses),
            "jitter_ms_median": jitter_ms,
            "jitter_ms_worst": _maximum(ping_jitters),
            "jitter_role": "informational_clue" if profile.get("calibration") == "starter" else "rated_metric",
            "borderline": borderline,
            "jitter_method": "mean_absolute_consecutive_rtt_delta",
            "connect_ms_median": connect_ms,
            "connect_ms_worst": _maximum(connect_ms_values),
            "connect_ratio_median": connect_ratio,
            "connect_ratio_worst": _maximum(connect_ratios),
            "connect_ratio_status": "measured" if connect_ratios else "skipped" if "skipped" in connect_ratio_statuses else "unavailable",
            "tls_ms_median": tls_ms,
            "tls_ms_worst": _maximum(tls_ms_values),
            "tls_ratio_median": tls_ratio,
            "tls_ratio_worst": _maximum(tls_ratios),
            "server_wait_ms_median": _median(server_wait_ms_values),
            "server_wait_ms_worst": _maximum(server_wait_ms_values),
            "download_ms_median": _median(download_ms_values),
            "download_ms_worst": _maximum(download_ms_values),
            "tls_ratio_status": "measured" if tls_ratios else "skipped" if "skipped" in tls_ratio_statuses else "unavailable",
            "total_ms_median": total_ms,
            "total_ms_worst": _maximum(total_ms_values),
            "ttfb_ms_median": ttfb_ms,
            "ttfb_ms_worst": _maximum(ttfb_ms_values),
            "tls_versions": tls_versions,
            "tls_version_status": "measured" if tls_versions else "unavailable",
            "dns_usable_samples": dns_usable_count,
            "dns_samples": len(ours_dns),
            "curl_failed_samples": len(failures),
            "curl_samples": len(web_samples),
            "http_statuses": statuses,
        },
        "raw_samples": samples,
        "dns": {
            resolver_name: [sample["dns"][resolver_name] for sample in samples]
            for resolver_name in samples[0]["dns"]
        } if samples else {},
        "per_ip_results": [],
        "ping": {"supported": ping_supported, "samples": [sample["ping"] for sample in samples]},
        "http": {"samples": web_samples, "statuses": statuses},
        "diagnosis": None,
        "verdict": None,
    }


def _self_check(config: LoadedConfiguration, gateway: str | None,
                ping_fn: Callable[..., PingResult], cpu_fn: Callable[..., float],
                on_measurement_start: Callable[[], None] | None = None) -> dict[str, Any]:
    checks: dict[str, Any] = {"gateway": None, "cpu": None}
    invalid_reasons: list[str] = []
    settings = config.settings["selfcheck"]
    if settings["use_gateway_ping"]:
        if not gateway:
            checks["gateway"] = {"measured": False, "passed": False, "reason": "gateway not available"}
            invalid_reasons.append("check could not be measured")
        else:
            if on_measurement_start:
                on_measurement_start()
            result = ping_fn(gateway, count=config.settings["sampling"]["ping_count"],
                             timeout_s=config.settings["sampling"]["ping_timeout_s"])
            loss_measured = result.loss_pct is not None
            measured = loss_measured and (result.loss_pct > settings["gateway_max_loss_pct"] or result.avg_ms is not None)
            passed = measured and result.loss_pct <= settings["gateway_max_loss_pct"] and result.avg_ms is not None and result.avg_ms < settings["gateway_avg_ms"]
            checks["gateway"] = {
                "gateway": gateway, "measured": measured, "passed": bool(passed),
                "avg_ms": result.avg_ms, "loss_pct": result.loss_pct,
                "reason": None if measured else "check could not be measured",
            }
            if not measured:
                invalid_reasons.append("check could not be measured")
            elif not passed:
                invalid_reasons.append("gateway self-check failed")
    else:
        checks["gateway"] = {"measured": False, "passed": None, "reason": "gateway check skipped by configuration"}
    try:
        if on_measurement_start:
            on_measurement_start()
        cpu_pct = float(cpu_fn(interval=10.0))
        passed = cpu_pct < settings["cpu_pct"]
        checks["cpu"] = {"measured": True, "passed": passed, "average_pct": cpu_pct}
        if not passed:
            invalid_reasons.append("CPU self-check failed")
    except Exception as exc:  # provider errors become explicit invalid-run evidence
        checks["cpu"] = {"measured": False, "passed": False, "reason": "check could not be measured", "detail": str(exc)}
        invalid_reasons.append("check could not be measured")
    return {"checks": checks, "valid": not invalid_reasons, "invalid_reasons": list(dict.fromkeys(invalid_reasons))}


@_interruptible_run
def run_routine(config: LoadedConfiguration, *, kind: str = "check_all",
                targets: list[dict[str, Any]] | None = None,
                dns_fn: Callable[..., Any] = dns_sample,
                ping_fn: Callable[..., PingResult] = ping_sample,
                curl_fn: Callable[..., dict[str, Any]] = curl_sample,
                sleep_fn: Callable[[float], None] = time.sleep,
                cpu_fn: Callable[..., float] = _cpu_percent,
                capability_fn: Callable[..., tuple[list[dict[str, str]], list[str]]] = startup_capabilities,
                gateway_fn: Callable[..., str | None] = discover_gateway,
                save_fn: Callable[..., Path] = save_run,
                diagnosis_fn: Callable[..., Any] = diagnose_target,
                outside_file: RunFile | None = None,
                output_host: str | None = None,
                progress_fn: Callable[[str], None] | None = None,
                verbose: bool = False,
                with_references: bool = False,
                no_references: bool = False,
                _interrupt_controller: InterruptController | None = None) -> tuple[dict[str, Any], Path | None, int]:
    """Run startup checks and routine measurements. Injected functions enable offline tests."""
    if kind not in {"check", "check_all", "check_host", "diagnose"}:
        raise ValueError("kind must be 'check', 'check_all', 'check_host', or 'diagnose'")
    started = utc_now()
    report = progress_fn or (lambda message: None)
    telemetry = _RunTelemetry(float(config.settings["sampling"]["run_time_budget_s"]), report,
                              verbose=verbose)
    controller = _interrupt_controller
    capabilities: list[dict[str, str]] = []
    fatal_tools: list[str] = []
    startup_interrupted: str | None = None
    try:
        report("Startup: locating gateway and checking local tools")
        configured_gateway = config.settings["gateway"]
        gateway = (configured_gateway if configured_gateway != "auto" else
                   telemetry.run("gateway_discovery", None, "local", gateway_fn))
        capabilities, fatal_tools = telemetry.run("startup_capabilities", None, "local",
                                                  lambda: capability_fn(probe_gateway=gateway))
        for capability in capabilities:
            report(f"Capability {capability['name']}: {capability['status']} — {capability['detail']}")
    except RunInterrupted as exc:
        if exc.reason != "time_budget":
            return {"error": "interrupted before measurements", "complete": False,
                    "interrupted_reason": exc.reason}, None, 5
        startup_interrupted = exc.reason
        report("Time budget exhausted during startup; saving an incomplete result")
    except Exception as exc:
        return {"error": f"startup failed: {exc}", "complete": False,
                "interrupted_reason": "internal_error"}, None, 5
    if fatal_tools and startup_interrupted is None:
        report(f"Cannot start: required tools unavailable: {', '.join(fatal_tools)}")
        return {"capabilities": capabilities, "error": f"required tool(s) unavailable: {', '.join(fatal_tools)}"}, None, 4

    target_defs = targets if targets is not None else (
        [dict(target) for target in config.targets if target.get("quick", False)]
        if kind == "check" else list(config.targets))
    observations: list[str] = []
    if not config.settings["selfcheck"]["use_gateway_ping"]:
        observations.append("gateway was not verified")
    dns_available = not any(item["name"] == "dns_library" and item["status"] == "unavailable" for item in capabilities)
    if not dns_available:
        observations.append("DNS checks skipped: DNS library unavailable")
    collection_started = False
    interrupted_reason: str | None = startup_interrupted
    internal_error: str | None = None
    self_check: dict[str, Any] = {
        "checks": {"gateway": None, "cpu": None},
        "valid": False,
        "invalid_reasons": ["check could not be measured"],
    }
    target_results: list[dict[str, Any]] = []
    target_definitions: dict[str, dict[str, Any]] = {}
    current_target: dict[str, Any] | None = None
    current_samples: list[dict[str, Any]] = []

    def mark_measurement_started() -> None:
        nonlocal collection_started
        collection_started = True

    try:
        if startup_interrupted is None:
            report("Probe self-check: " + ("checking gateway and CPU" if config.settings["selfcheck"]["use_gateway_ping"] else "gateway skipped; checking CPU"))
            def timed_ping(host: str, **kwargs: Any) -> PingResult:
                if ping_fn is ping_sample:
                    kwargs["hard_timeout_s"] = telemetry.remaining_s
                return telemetry.run("selfcheck_ping", host, "ping", lambda: ping_fn(host, **kwargs))
            def timed_cpu(**kwargs: Any) -> float:
                if telemetry.remaining_s < float(kwargs.get("interval", 10)):
                    raise RunInterrupted("time_budget")
                return telemetry.run("cpu_check", "probe", "cpu", lambda: cpu_fn(**kwargs))
            self_check = _self_check(config, gateway, timed_ping, timed_cpu,
                                     on_measurement_start=mark_measurement_started)
        else:
            self_check = {"checks": {"gateway": None, "cpu": None}, "valid": False,
                          "invalid_reasons": ["time budget exhausted during startup"]}
        report(f"Probe self-check {'passed' if self_check['valid'] else 'failed'}")
        if self_check["checks"].get("gateway"):
            check = self_check["checks"]["gateway"]
            report(f"  Gateway: {check.get('avg_ms')} ms average, {check.get('loss_pct')}% loss; passed={check.get('passed')}")
        if self_check["checks"].get("cpu"):
            check = self_check["checks"]["cpu"]
            report(f"  CPU: {check.get('average_pct')}% average; passed={check.get('passed')}")
        if not self_check["valid"]:
            observations.extend(self_check["invalid_reasons"])
        if not config.settings["selfcheck"]["use_gateway_ping"]:
            now = utc_now().astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
            telemetry.steps.append({"step": "gateway_selfcheck", "target": gateway,
                                    "command_kind": "skipped", "started_at": now,
                                    "elapsed_ms": 0.0, "timed_out": False, "exit_code": None,
                                    "reason": "gateway check skipped by configuration"})
        if self_check["valid"] and interrupted_reason is None:
            first_passes: dict[str, dict[str, Any]] = {}
            initially_bad: list[dict[str, Any]] = []
            for target_index, target in enumerate(target_defs, start=1):
                target_started = time.perf_counter()
                collection_started = True
                current_target = target
                current_samples = []
                report(f"[{target_index}/{len(target_defs)}] {target['host']}: checking")
                detail_report = report
                samples = _collect_samples(
                    config, target, dns_fn=dns_fn, ping_fn=ping_fn, curl_fn=curl_fn,
                    sleep_fn=sleep_fn, sample_count=int(config.settings["sampling"]["samples_per_target"]),
                    dns_available=dns_available,
                    on_sample=current_samples.append,
                    progress_fn=detail_report,
                    telemetry=telemetry,
                )
                result = _rate_target(config, target, samples, dns_available=dns_available)
                result["checks_run"] = [{"check": "routine_pass", "reason": "selected by command"}]
                if not target.get("https", True):
                    result["checks_run"].extend([
                        {"check": "dns", "reason": "skipped: target is configured as ping-only"},
                        {"check": "https", "reason": "skipped: target is configured as ping-only"},
                    ])
                initial = {"rating": result["rating"], "rating_reason": result["rating_reason"],
                           "metrics": result["metrics"], "raw_samples": samples}
                result["initial_pass"] = initial
                if result["rating"] == "Bad":
                    result["checks_run"].append({"check": "retest", "reason": "initial routine pass rated Bad; pending batch retest"})
                    initially_bad.append(result)
                else:
                    result["initial_pass"] = initial
                    result["checks_run"].extend([
                        {"check": "retest", "reason": f"skipped: initial rating was {result['rating']}"},
                        {"check": "deep_diagnosis", "reason": "skipped: target was not Bad"},
                    ])
                target_results.append(result)
                target_definitions[target["host"].casefold().rstrip(".")] = target
                first_passes[target["host"].casefold().rstrip(".")] = initial
                current_target = None
                current_samples = []
                pass_label = "Bad — needs re-test" if result["rating"] == "Bad" else result["rating"]
                report(f"[{target_index}/{len(target_defs)}] {target['host']} first pass {pass_label} ({time.perf_counter() - target_started:.1f} s)")
                for reason in result.get("rating_reason", []):
                    report("  Rating basis: " + _rating_trigger_text(target, reason, config.profile))

            # Retest initially Bad targets as one batch, with exactly one wait.
            confirmed_bad: list[dict[str, Any]] = []
            if initially_bad:
                wait_target = ", ".join(item["host"] for item in initially_bad)
                report(f"Waiting {config.settings['sampling']['retest_delay_s']} seconds once before retesting {len(initially_bad)} Bad target(s)")
                telemetry.wait(float(config.settings["sampling"]["retest_delay_s"]), wait_target, sleep_fn)
                for result in initially_bad:
                    target = target_definitions[result["host"].casefold().rstrip(".")]
                    current_target = target
                    current_samples = []
                    retest = _collect_samples(
                        config, target, dns_fn=dns_fn, ping_fn=ping_fn, curl_fn=curl_fn,
                        sleep_fn=sleep_fn, sample_count=int(config.settings["sampling"]["retest_samples"]),
                        dns_available=dns_available, on_sample=current_samples.append,
                        progress_fn=report,
                        telemetry=telemetry, phase="retest",
                    )
                    retested = _rate_target(config, target, retest, dns_available=dns_available)
                    retested["initial_pass"] = first_passes[target["host"].casefold().rstrip(".")]
                    retested["checks_run"] = [
                        {"check": "routine_pass", "reason": "selected by command"},
                        {"check": "retest", "reason": "initial routine pass rated Bad"},
                    ]
                    result_index = target_results.index(result)
                    target_results[result_index] = retested
                    target_results[result_index]["checks_run"].append(
                        {"check": "deep_diagnosis", "reason": "pending confirmation result"})
                    if retested["rating"] == "Bad":
                        confirmed_bad.append(retested)
                        retested["checks_run"][-1]["reason"] = "still Bad after retest"
                    else:
                        retested["checks_run"][-1]["reason"] = f"skipped: retest rating is {retested['rating']}"
                    current_target = None
                    current_samples = []
                    retest_label = "still Bad after re-test" if retested["rating"] == "Bad" else retested["rating"]
                    report(f"[{target_results.index(retested) + 1}/{len(target_results)}] {target['host']} re-test {retest_label}")
                    for reason in retested.get("rating_reason", []):
                        report("  Retest rating basis: " + _rating_trigger_text(target, reason, config.profile))

            # Compare address families as supporting evidence when RTT is elevated.
            for result in target_results:
                target = target_definitions.get(result["host"].casefold().rstrip("."))
                if not target or not target.get("https", True) or result.get("rating") is None:
                    continue
                metrics = result.get("metrics", {})
                limits = config.profile["rtt_ms"].get(target.get("region"), {})
                rtt = metrics.get("ping_avg_ms_median")
                if rtt is None or rtt <= float(limits.get("healthy", 0)):
                    continue
                addresses: dict[int, list[str]] = {4: [], 6: []}
                for sample in result.get("raw_samples", []):
                    for record, family in (("A", 4), ("AAAA", 6)):
                        for answer in sample.get("dns", {}).get("ours", {}).get("answers", {}).get(record, []):
                            ip = answer.get("address")
                            if ip and ip not in addresses[family]:
                                addresses[family].append(ip)
                pinged = next((sample.get("ping", {}).get("target") for sample in result.get("raw_samples", [])
                               if sample.get("ping", {}).get("target")), None)
                try:
                    used_family = ipaddress.ip_address(pinged).version if pinged else None
                except ValueError:
                    used_family = None
                other_family = 6 if used_family == 4 else 4 if used_family == 6 else None
                choices = addresses.get(other_family, []) if other_family else []
                evidence: dict[str, Any] = {"status": "skipped", "reason": "no address from the alternate family",
                                            "trigger_rtt_ms": rtt, "trigger_rating": result.get("rating")}
                if choices:
                    ip = choices[0]
                    family_name = "IPv6" if other_family == 6 else "IPv4"
                    url = _resolve_name(target)
                    report(f"Alternate-family comparison for {target['host']}: {family_name} {ip}; one pinned HTTPS sample and 10 pings (evidence only)")
                    web_kwargs = {"timeout_s": float(config.settings["sampling"]["curl_timeout_s"]),
                                  "connect_timeout_s": float(config.settings["sampling"]["curl_connect_timeout_s"]),
                                  "resolve": (target["host"], ip)}
                    if telemetry and curl_fn is curl_sample:
                        web_kwargs["hard_timeout_s"] = telemetry.remaining_s
                    ping_kwargs = {"count": 10, "timeout_s": config.settings["sampling"]["ping_timeout_s"]}
                    if telemetry and ping_fn is ping_sample:
                        ping_kwargs["hard_timeout_s"] = telemetry.remaining_s
                    try:
                        web = telemetry.run("other_family_https", target["host"], "HTTPS",
                                            lambda: curl_fn(url, **web_kwargs)) if telemetry else curl_fn(url, **web_kwargs)
                        ping = telemetry.run("other_family_ping", target["host"], "ping",
                                             lambda: ping_fn(ip, **ping_kwargs)) if telemetry else ping_fn(ip, **ping_kwargs)
                        evidence = {"status": "measured", "address": ip, "family": family_name,
                                    "web": web, "ping": {"sent": ping.sent, "received": ping.received,
                                    "loss_pct": ping.loss_pct, "avg_ms": ping.avg_ms,
                                    "jitter_ms": ping.jitter_ms, "rtts_ms": list(ping.rtts_ms)},
                                    "affects_rating": False, "trigger_rtt_ms": rtt,
                                    "trigger_rating": result.get("rating")}
                    except TypeError as exc:
                        evidence["reason"] = f"injected measurement function does not support pinned checks: {exc}"
                result["other_family_check"] = evidence
                result.setdefault("checks_run", []).append({"check": "other_family_comparison",
                    "reason": "supporting evidence only" if evidence["status"] == "measured" else evidence["reason"]})

            # Longer packet-loss checks are reserved for evidence that merits them.
            confirmed_hosts = {item["host"].casefold().rstrip(".") for item in confirmed_bad}
            for result in target_results:
                initial = result.get("initial_pass", {})
                initial_samples = initial.get("raw_samples", [])
                trigger_reason = None
                if initial.get("rating") == "Bad":
                    trigger_reason = "routine screen rated Bad"
                else:
                    for sample in initial_samples:
                        ping = sample.get("ping", {})
                        if ping.get("loss_pct") is not None and ping["loss_pct"] > 0:
                            trigger_reason = "10-ping screen showed loss"
                            break
                        jitter = ping.get("jitter_ms")
                        if jitter is not None and _metric_rating(jitter, config.profile["jitter_ms"]) in {"Warning", "Bad"}:
                            trigger_reason = "10-ping screen showed Warning/Bad jitter"
                            break
                host_key = result["host"].casefold().rstrip(".")
                if not trigger_reason or host_key in confirmed_hosts:
                    if not trigger_reason and host_key not in confirmed_hosts:
                        result.setdefault("checks_run", []).append(
                            {"check": "loss_probe", "reason": "skipped: no loss, Bad rating, or Warning/Bad jitter on the routine screen"})
                    continue
                samples_to_rank = initial_samples or result.get("raw_samples", [])
                worst_sample = max(samples_to_rank, key=lambda sample: (
                    float(sample.get("ping", {}).get("loss_pct") or 0),
                    float(sample.get("ping", {}).get("jitter_ms") or 0),
                    float(sample.get("ping", {}).get("avg_ms") or 0))) if samples_to_rank else None
                if not worst_sample:
                    continue
                ping_target = (result.get("initial_pass", {}).get("raw_samples", [{}])[-1]
                               .get("ping", {}).get("target")) if result.get("initial_pass", {}).get("raw_samples") else None
                ping_target = ping_target or worst_sample.get("ping", {}).get("target") or result["host"]
                report(f"Loss probe for {result['host']}: {trigger_reason}")
                result.setdefault("checks_run", []).append({"check": "loss_probe", "reason": trigger_reason})
                loss_kwargs = {"count": int(config.settings["sampling"]["loss_probe_count"]),
                               "timeout_s": config.settings["sampling"]["ping_timeout_s"]}
                if ping_fn is ping_sample:
                    loss_kwargs["hard_timeout_s"] = telemetry.remaining_s
                loss_call = lambda: ping_fn(ping_target, **loss_kwargs)
                result["loss_probe"] = telemetry.run("loss_probe", result["host"], "ping", loss_call).__dict__

            # Diagnose mode checks references only after the complaint target is not Healthy.
            if kind == "diagnose" and no_references:
                observations.append("wide-problem rule unavailable: references skipped by request")
                if target_results:
                    target_results[0].setdefault("checks_run", []).append(
                        {"check": "references", "reason": "skipped by --no-references"})
            if (kind == "diagnose" and target_results and
                    (target_results[0]["rating"] != "Healthy" or with_references) and not no_references):
                references = [dict(item) for item in config.targets if item.get("reference") and
                              item["host"].casefold().rstrip(".") != target_results[0]["host"].casefold().rstrip(".")]
                local_refs = [item for item in references if item["region"] == config.settings["probe_region"]]
                first_refs = references if with_references or not local_refs else local_refs
                first_results: list[dict[str, Any]] = []
                for ref in first_refs:
                    ref_result = _collect_reference_routine(
                        config, ref, dns_fn=dns_fn, ping_fn=ping_fn, curl_fn=curl_fn,
                        sleep_fn=sleep_fn, dns_available=dns_available, telemetry=telemetry,
                        progress_fn=report, verbose=verbose)
                    first_results.append(ref_result)
                    target_results.append(ref_result)
                    target_definitions[ref["host"].casefold().rstrip(".")] = ref
                if with_references or not local_refs or any(item["rating"] == "Bad" for item in first_results):
                    remaining = [item for item in references if item not in first_refs]
                    for ref in remaining:
                        ref_result = _collect_reference_routine(
                            config, ref, dns_fn=dns_fn, ping_fn=ping_fn, curl_fn=curl_fn,
                            sleep_fn=sleep_fn, dns_available=dns_available, telemetry=telemetry,
                            progress_fn=report, verbose=verbose)
                        target_results.append(ref_result)
                        target_definitions[ref["host"].casefold().rstrip(".")] = ref
                else:
                    observations.append("references skipped: local references healthy; wide-problem rule cannot apply")
                    target_results[0].setdefault("checks_run", []).append(
                        {"check": "references", "reason": "skipped: local references healthy"})
            elif kind == "diagnose" and target_results and not no_references:
                target_results[0].setdefault("checks_run", []).append(
                    {"check": "references", "reason": "skipped: host Healthy"})

            # Choose limited escalations after all results needed for V3 are available.
            wide_preview, wide_observations = assess_wide_problem(target_results, probe_region=config.settings["probe_region"])
            observations.extend(wide_observations)
            escalation_pool = confirmed_bad
            if kind == "diagnose":
                escalation_pool = [target_results[0]] if target_results and target_results[0]["rating"] == "Bad" else []
            escalation_pool = sorted(escalation_pool, key=lambda item: len(item.get("rating_reason", [])), reverse=True)
            max_escalated = int(config.settings["sampling"]["max_escalated_targets"])
            if wide_preview.get("detected") and kind != "diagnose":
                refs_bad = [item for item in escalation_pool if item.get("reference")]
                others_bad = [item for item in escalation_pool if not item.get("reference")]
                escalation_pool = (refs_bad[:1] + others_bad[:1])[:2]
            elif kind != "diagnose":
                escalation_pool = escalation_pool[:max_escalated]
            for result in escalation_pool:
                target = target_definitions[result["host"].casefold().rstrip(".")]
                report(f"Escalating target still Bad after re-test: {target['host']}")
                if diagnosis_fn is diagnose_target:
                    diagnosis, per_ip, diag_observations = diagnosis_fn(
                        config, target, result, progress_fn=report,
                        telemetry=telemetry, mode="diagnose" if kind == "diagnose" else "escalation")
                else:
                    diagnosis, per_ip, diag_observations = diagnosis_fn(config, target, result)
                result["diagnosis"] = diagnosis
                result["per_ip_results"] = per_ip
                observations.extend(diag_observations)
                result.setdefault("checks_run", []).append({"check": "loss_probe", "reason": "still Bad after retest; single worst address only"})
            escalated_hosts = {result["host"].casefold().rstrip(".") for result in escalation_pool}
            for result in confirmed_bad:
                if result["host"].casefold().rstrip(".") not in escalated_hosts:
                    skipped_reason = ("skipped: one-off check does not escalate" if kind == "check_host"
                                      else "not diagnosed (limit reached)")
                    result["diagnosis"] = {"available": False, "reason": skipped_reason,
                                           "traces": [], "traces_agree": False, "first_delay_hop": None}
                    checks = result.setdefault("checks_run", [])
                    if checks and checks[-1].get("check") == "deep_diagnosis":
                        checks[-1]["reason"] = skipped_reason
                    else:
                        checks.append({"check": "deep_diagnosis", "reason": skipped_reason})
    except RunInterrupted as exc:
        interrupted_reason = exc.reason
        observations.append(f"interrupted: {exc.reason}")
    except Exception as exc:
        interrupted_reason = "internal_error"
        internal_error = str(exc)
        observations.append(f"internal error: {exc}")

    if interrupted_reason and not collection_started and interrupted_reason != "time_budget":
        return {"error": interrupted_reason, "complete": False,
                "interrupted_reason": interrupted_reason}, None, 5
    if (interrupted_reason and current_target is not None and
            not any(result.get("host", "").casefold().rstrip(".") == current_target["host"].casefold().rstrip(".")
                    for result in target_results)):
        partial = {
            "host": current_target["host"], "category": current_target["category"],
            "region": current_target["region"], "region_source": current_target.get("region_source", "configured"),
            "reference": bool(current_target.get("reference", False)), "rating": None,
            "rating_reason": [], "metrics": {}, "raw_samples": current_samples,
            "dns": {}, "per_ip_results": [], "ping_supported": None,
            "restricted": False, "unstable": False, "http": {"samples": [], "statuses": []},
            "diagnosis": None, "verdict": None, "partial": True,
        }
        target_results.append(partial)

    counts = {rating: sum(1 for target in target_results if target["rating"] == rating)
              for rating in ("Healthy", "Warning", "Bad")}
    finished = utc_now()
    config_files = (config.settings_path, config.profile_path, *config.target_paths)
    run = {
        "schema_version": "1",
        "program_version": "0.1.0",
        "operator_name": config.settings["operator_name"],
        "probe_name": config.settings["probe_name"],
        "kind": "check" if kind == "check_host" else kind,
        "started_at": started.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        "finished_at": finished.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        "complete": interrupted_reason is None,
        "interrupted_reason": interrupted_reason,
        "valid": self_check["valid"],
        "invalid_reason": "; ".join(self_check["invalid_reasons"]) or None,
        "config": {
            "files": [{"name": path.name, "sha256": _hash_file(path)} for path in config_files]
        },
        "capabilities": capabilities,
        "step_log": telemetry.steps,
        "timings": telemetry.summary(),
        "self_check": self_check["checks"],
        "summary": {"counts": counts, "target_count": len(target_results)},
        "wide_problem": {"available": False, "reason": "verdict phase not run"},
        "observations": observations,
        "targets": target_results,
    }
    if interrupted_reason:
        wide_problem = {"available": False, "detected": False,
                        "reason": "run incomplete; run-level verdict withheld"}
        verdict_observations = ["run incomplete; target ratings are provisional and final verdicts were withheld"]
        for target in target_results:
            target["verdict"] = {"id": "UNCLEAR", "text": "Provisional only — run incomplete",
                                 "evidence": {},
                                 "unclear_reason": ["run did not finish all configured checks"]}
    else:
        wide_problem, verdict_observations = evaluate_run_verdicts(
            run, profile=config.profile, probe_region=config.settings["probe_region"], outside_file=outside_file,
        )
    run["wide_problem"] = wide_problem
    run["observations"].extend(verdict_observations)
    run["summary"]["verdict_counts"] = {
        verdict: sum(1 for target in target_results if target.get("verdict", {}).get("id") == verdict)
        for verdict in ("V1", "V2", "V3", "V4", "V5", "V6", "V7", "V8", "V9", "UNCLEAR")
    }
    host = output_host or (target_defs[0]["host"] if kind == "diagnose" and len(target_defs) == 1 else "all")
    try:
        if controller:
            controller.writing = True
        report("Saving JSON result atomically…")
        path = save_fn(run, config.settings["output_dir"], probe_name=config.settings["probe_name"],
                       kind="check" if kind == "check_host" else kind, host=host)
    except RunInterrupted as exc:
        if controller:
            controller.writing = False
        run["complete"] = False
        run["interrupted_reason"] = exc.reason
        run["finished_at"] = utc_now().astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        run["observations"].append(f"interrupted while writing result: {exc.reason}")
        try:
            if controller:
                controller.writing = True
            path = save_fn(run, config.settings["output_dir"], probe_name=config.settings["probe_name"],
                           kind="check" if kind == "check_host" else kind, host=host)
        except Exception:
            return run, None, 5
        finally:
            if controller:
                controller.writing = False
        return run, path, 5
    except OSError as exc:
        run["complete"] = False
        run["interrupted_reason"] = "internal_error"
        run["observations"].append(f"could not save result: {exc}")
        return run, None, 5
    finally:
        if controller:
            controller.writing = False
    report(f"Saved result: {path}")
    total_s = run["timings"]["total_elapsed_ms"] / 1000
    report(f"Time summary: total {total_s:.1f} s")
    for phase, elapsed_ms in sorted(run["timings"]["elapsed_by_phase_ms"].items(), key=lambda item: item[1], reverse=True):
        report(f"  {phase}: {elapsed_ms / 1000:.1f} s")
    for item in run["timings"]["five_slowest_steps"]:
        report(f"  slow: {item['step']} {item.get('target') or ''} {item['elapsed_ms'] / 1000:.1f} s")
    if interrupted_reason:
        return run, path, 5
    if not self_check["valid"]:
        return run, path, 3
    if counts["Bad"]:
        return run, path, 2
    if counts["Warning"]:
        return run, path, 1
    return run, path, 0
