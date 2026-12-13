"""Command-line entry point for manual check and one-site diagnosis runs."""

from __future__ import annotations

import argparse
import sys
from statistics import median
from typing import Any

from .configuration import ConfigurationError, load_configuration
from .comparison import ComparisonError, compare_run_files, load_run_file
from .routine import run_routine


def _target_for_diagnosis(config: Any, host: str, region: str | None) -> dict[str, Any]:
    matches = [target for target in config.targets if target["host"].casefold().rstrip(".") == host.casefold().rstrip(".")]
    target = dict(matches[0]) if matches else {
        "host": host,
        "category": "One-off diagnosis",
        "region": region or config.settings["default_region"],
        "ping": True,
        "https": True,
        "reference": False,
        "quick": False,
    }
    if region:
        target["region"] = region
        target["region_source"] = "override"
    elif not matches:
        target["region_source"] = "assumed"
    else:
        target["region_source"] = "configured"
    if target["region"] not in config.profile["rtt_ms"]:
        raise ConfigurationError(f"region '{target['region']}' is not defined in the profile")
    return target


def _ms(value: Any) -> str:
    return "not measured" if value is None else f"{float(value):.1f} ms"


def _rating_guide(metric: str, region: str, profile: dict[str, Any]) -> str | None:
    mapping = {"ping_rtt": profile.get("rtt_ms", {}).get(region),
               "packet_loss": profile.get("loss_pct"),
               "jitter": profile.get("jitter_ms"),
               "dns": profile.get("dns_ms"),
               "server_wait_ms": profile.get("server_wait_ms"),
               "connect_ratio": profile.get("connect_ratio"),
               "tls_ratio": profile.get("tls_ratio")}
    limits = mapping.get(metric)
    if not limits:
        return None
    return f"guide: Healthy ≤ {limits['healthy']}; Warning ≤ {limits['warning']}; Bad > {limits['warning']}"


def _target_summary(target: dict[str, Any], profile: dict[str, Any], *, complete: bool) -> list[str]:
    metrics = target.get("metrics", {})
    region = target.get("region", "unknown")
    label = "Rating" if complete else "Provisional rating"
    verdict = (target.get("verdict") or {}).get("text") if complete else None
    heading = f"{target.get('host')}: {label} {target.get('rating') or 'incomplete'}"
    if verdict:
        heading += f" — {verdict}"
    lines = [heading, f"  Distance class: {region} ({target.get('region_source', 'configured')})"]
    lines.append("  Rating profile: calibrated screening guide; thresholds are not provider compliance certification")
    samples = target.get("raw_samples", [])
    addresses = list(dict.fromkeys(
        sample.get("web", {}).get("remote_ip") or sample.get("ping", {}).get("target")
        for sample in samples
        if sample.get("web", {}).get("remote_ip") or sample.get("ping", {}).get("target")
    ))
    if addresses:
        lines.append("  Reached/pinged address: " + ", ".join(addresses[:3]))

    ping_profile = profile.get("rtt_ms", {}).get(region, {})
    if target.get("ping_supported"):
        lines.append(f"  Ping RTT median: {_ms(metrics.get('ping_avg_ms_median'))} "
                     f"(guide Healthy ≤ {ping_profile.get('healthy', '?')}; "
                     f"Warning ≤ {ping_profile.get('warning', '?')}; Bad above Warning)")
        loss_value = metrics.get("loss_pct_aggregate")
        loss_text = "not measured" if loss_value is None else f"{loss_value:.1f}%"
        lines.append(f"  Packet loss: aggregate {loss_text} across {metrics.get('loss_packets_received', 0)}/"
                     f"{metrics.get('loss_packets_sent', 0)} packets; "
                     f"jitter median {_ms(metrics.get('jitter_ms_median'))}")
    else:
        lines.append("  Ping: not measured")

    dns_value = metrics.get("dns_ms_median")
    if metrics.get("dns_samples", 0):
        dns_guide = profile.get("dns_ms", {})
        lines.append(f"  DNS (operator resolver): {_ms(dns_value)} "
                     f"(guide Healthy ≤ {dns_guide.get('healthy', '?')}; "
                     f"Warning ≤ {dns_guide.get('warning', '?')})")
    elif target.get("raw_samples") and target["raw_samples"][0].get("web", {}).get("enabled") is False:
        lines.append("  DNS and HTTPS: skipped (ping-only target)")

    http = target.get("http", {})
    statuses = list(dict.fromkeys(http.get("statuses", [])))
    if statuses:
        lines.append("  HTTPS: HTTP " + ", ".join(str(status) for status in statuses))
        web_samples = http.get("samples", [])
        lookups = [sample.get("time_namelookup_ms") for sample in web_samples
                   if sample.get("time_namelookup_ms") is not None]
        timing = [f"URL lookup (curl) {_ms(median(lookups))}" if lookups else None,
                  f"connect {_ms(metrics.get('connect_ms_median'))}" if metrics.get("connect_ms_median") is not None else None,
                  f"TLS {_ms(metrics.get('tls_ms_median'))}" if metrics.get("tls_ms_median") is not None else None,
                  f"server wait {_ms(metrics.get('server_wait_ms_median'))}" if metrics.get("server_wait_ms_median") is not None else None,
                  f"transfer {_ms(metrics.get('download_ms_median'))}" if metrics.get("download_ms_median") is not None else None,
                  f"time to first byte (info only) {_ms(metrics.get('ttfb_ms_median'))}" if metrics.get("ttfb_ms_median") is not None else None,
                  f"total (info only) {_ms(metrics.get('total_ms_median'))}" if metrics.get("total_ms_median") is not None else None]
        lines.append("  HTTPS timings: " + " | ".join(part for part in timing if part))
        for key, label in (("connect_ratio", "Connect ratio"), ("tls_ratio", "TLS ratio")):
            if metrics.get(f"{key}_status") == "skipped":
                gate = profile.get(key, {}).get("min_connect_ms" if key == "connect_ratio" else "min_tls_ms")
                duration = metrics.get("connect_ms_median" if key == "connect_ratio" else "tls_ms_median")
                lines.append(f"  {label}: skipped (measured duration {_ms(duration)} is below {gate} ms minimum gate)")
        tls_versions = metrics.get("tls_versions", [])
        lines.append("  Negotiated TLS version: " + (", ".join(tls_versions) if tls_versions
                     else "unavailable from curl JSON output"))
    for item in metrics.get("borderline", []):
        lines.append(f"  Borderline: {item['metric']} is within {item['band_pct']}% of its {item['boundary']} guide ({item['value']} vs {item['limit']})")
    for note in target.get("rating_notes", []):
        lines.append("  Rating note: " + note)
    family = target.get("other_family_check")
    if family:
        if family.get("status") == "measured":
            ping = family.get("ping", {})
            lines.append(f"  Alternate-family evidence ({family.get('family')} {family.get('address')}): "
                         f"ping average {_ms(ping.get('avg_ms'))}, loss {ping.get('loss_pct')}%; "
                         f"comparison only, does not change rating")
        else:
            lines.append("  Alternate-family comparison: skipped — " + str(family.get("reason")))

    reasons = target.get("rating_reason", [])
    if reasons:
        lines.append("  Rating trigger(s):")
        for reason in reasons:
            metric = reason.get("metric", "measurement")
            friendly = {"ping_rtt": "Ping RTT", "packet_loss": "Packet loss", "jitter": "Ping jitter",
                        "dns": "DNS", "server_wait_ms": "Server wait", "connect_ratio": "Connect ratio",
                        "tls_ratio": "TLS ratio", "curl": "HTTPS request", "http_status": "HTTP status"}.get(metric, metric)
            evidence = reason.get("evidence")
            if isinstance(evidence, (int, float)) and not isinstance(evidence, bool):
                unit = "%" if metric == "packet_loss" else "×" if metric in {"connect_ratio", "tls_ratio"} else " ms"
                evidence = f"{evidence:.1f}{unit}"
            text = f"{friendly}: {evidence}"
            guide = _rating_guide(metric, region, profile)
            if guide:
                text += f" ({guide})"
            lines.append("    - " + text)
    if not complete:
        lines.append("  This run was interrupted; measurements and ratings are provisional, with no final diagnosis.")
    return lines


def _summary(run: dict[str, Any], output_path: object | None,
             profile: dict[str, Any] | None = None) -> None:
    complete = run.get("complete", True)
    if not complete:
        print("Run incomplete: " + str(run.get("interrupted_reason") or "interrupted"))
    if not run.get("valid", False):
        print("Run invalid: " + str(run.get("invalid_reason") or run.get("error") or "probe checks failed"))
    else:
        counts = run.get("summary", {}).get("counts", {})
        label = "Results" if complete else "Provisional measurements (no final diagnosis)"
        print(f"{label}: {counts.get('Healthy', 0)} Healthy, {counts.get('Warning', 0)} Warning, {counts.get('Bad', 0)} Bad")
        for target in run.get("targets", []):
            for line in _target_summary(target, profile or {}, complete=complete):
                print(line)
        run_verdict = run.get("run_verdict")
        if complete and run_verdict:
            print(f"Run verdict: {run_verdict['text']}")
    if output_path:
        print(f"JSON: {output_path}")


def _comparison_summary(result: dict[str, Any]) -> None:
    for notice in result.get("notices", []):
        print(f"Notice: {notice}")
    for item in result.get("targets", []):
        ours = item.get("our_rating") or "—"
        theirs = item.get("other_rating") or "—"
        print(f"{item['host']}: ours {ours} | other {theirs} | {item['outcome']}")
        if item.get("different_ips"):
            print(f"  different IPs; ours={item.get('our_ips', [])}; other={item.get('other_ips', [])}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="network-health-monitor")
    parser.add_argument("--settings", default="settings.yaml", help="settings YAML path")
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="quick routine check for quick targets or one host")
    check.add_argument("--host", help="check only this host (routine checks, no escalation)")
    check.add_argument("--verbose", action="store_true", help="print each measurement and elapsed time")
    check_all = commands.add_parser("check_all", aliases=["check-all"], help="routine check every configured target")
    check_all.add_argument("--verbose", action="store_true", help="print each measurement and elapsed time")
    diagnose = commands.add_parser("diagnose", help="run routine checks for one hostname")
    diagnose.add_argument("host")
    diagnose.add_argument("--region", help="override the target's configured region")
    diagnose.add_argument("--outside", help="compare against another probe's JSON result")
    diagnose.add_argument("--loss-probe-count", type=int, help="override diagnosis loss-probe packet count")
    refs = diagnose.add_mutually_exclusive_group()
    refs.add_argument("--with-references", action="store_true", help="check all references regardless of the host result")
    refs.add_argument("--no-references", action="store_true", help="skip references; wide-problem rule is unavailable")
    diagnose.add_argument("--verbose", action="store_true", help="print each measurement and elapsed time")
    compare = commands.add_parser("compare", help="compare two saved run files; performs no network checks")
    compare.add_argument("ours")
    compare.add_argument("theirs")
    args = parser.parse_args(argv)
    if args.command == "compare":
        try:
            _comparison_summary(compare_run_files(args.ours, args.theirs))
            return 0
        except ComparisonError as exc:
            print(str(exc), file=sys.stderr)
            return 4
    kind = "check" if args.command == "check" else "check_all" if args.command in {"check_all", "check-all"} else "diagnose"
    try:
        config = load_configuration(args.settings, kind=kind)
        selected = None
        outside_file = None
        run_kind = kind
        if kind == "check":
            if args.host:
                primary = _target_for_diagnosis(config, args.host, None)
                primary["region_source"] = "configured" if any(t["host"].casefold() == args.host.casefold() for t in config.targets) else "assumed"
                selected = [primary]
                run_kind = "check_host"
            else:
                selected = [dict(target) for target in config.targets if target.get("quick", False)]
                if not selected:
                    raise ConfigurationError("no quick targets configured; mark targets with quick: true or use check --host HOST")
        elif kind == "diagnose":
            primary = _target_for_diagnosis(config, args.host, args.region)
            selected = [primary]
            if args.outside:
                outside_file = load_run_file(args.outside)
            if args.loss_probe_count is not None and args.loss_probe_count < 1:
                raise ConfigurationError("--loss-probe-count must be a positive integer")
            config.settings["sampling"]["loss_probe_count"] = args.loss_probe_count or 50
        run, output_path, code = run_routine(config, kind=run_kind, targets=selected,
                                             outside_file=outside_file,
                                             output_host=args.host if kind in {"check", "diagnose"} and getattr(args, "host", None) else None,
                                             progress_fn=lambda message: print(message, flush=True),
                                             verbose=getattr(args, "verbose", False),
                                             with_references=getattr(args, "with_references", False),
                                             no_references=getattr(args, "no_references", False))
        _summary(run, output_path, config.profile)
        if code == 4 and run.get("error"):
            print(run["error"], file=sys.stderr)
        return code
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return 4
    except ComparisonError as exc:
        print(str(exc), file=sys.stderr)
        return 4
    except KeyboardInterrupt:
        print("Interrupted before collection completed", file=sys.stderr)
        return 5
    except Exception as exc:
        print(f"internal error: {exc}", file=sys.stderr)
        return 5


if __name__ == "__main__":
    raise SystemExit(main())
