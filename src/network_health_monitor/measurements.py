"""DNS and HTTPS sample collection; network calls occur only when invoked."""

from __future__ import annotations

import json
import os
import subprocess
import time
from dataclasses import dataclass
from statistics import median
from typing import Any
from urllib.parse import urlsplit

from .platform_tools import PingResult, curl_executable, run_ping
from .process_control import run_command


@dataclass(frozen=True)
class DnsResult:
    resolver: str
    answers: dict[str, list[dict[str, Any]]]
    usable: bool
    query_ms: float | None
    errors: tuple[str, ...]


def dns_sample(host: str, *, resolver_address: str, timeout_s: float = 5.0) -> DnsResult:
    """Query A and AAAA from one explicit resolver and retain TTLs and errors."""
    import dns.exception
    import dns.resolver

    if resolver_address == "auto":
        resolver = dns.resolver.Resolver(configure=True)
        resolver_label = ",".join(resolver.nameservers) or "system"
    else:
        resolver = dns.resolver.Resolver(configure=False)
        resolver.nameservers = [resolver_address]
        resolver_label = resolver_address
    resolver.timeout = timeout_s
    resolver.lifetime = timeout_s
    answer_map: dict[str, list[dict[str, Any]]] = {"A": [], "AAAA": []}
    times: list[float] = []
    errors: list[str] = []
    for record_type in ("A", "AAAA"):
        try:
            started = time.perf_counter()
            answer = resolver.resolve(host, record_type, raise_on_no_answer=False, lifetime=timeout_s)
            times.append((time.perf_counter() - started) * 1000)
            ttl = int(answer.rrset.ttl) if answer.rrset is not None else None
            answer_map[record_type] = [
                {"address": record.address, "ttl": ttl}
                for record in answer
                if hasattr(record, "address")
            ]
        except (dns.resolver.NXDOMAIN, dns.resolver.NoNameservers, dns.resolver.Timeout,
                dns.resolver.NoAnswer, dns.exception.DNSException, OSError) as exc:
            errors.append(f"{record_type}: {type(exc).__name__}: {exc}")
    usable = bool(answer_map["A"] or answer_map["AAAA"])
    return DnsResult(resolver_label, answer_map, usable, median(times) if times else None, tuple(errors))


def curl_sample(url: str, *, timeout_s: float, connect_timeout_s: float,
                resolve: tuple[str, str] | None = None,
                hard_timeout_s: float | None = None) -> dict[str, Any]:
    """Collect curl's JSON write-out fields without following redirects."""
    executable = curl_executable()
    if not executable:
        return {"ok": False, "exit_code": None, "error": "curl executable not found", "raw_json": None}
    command = [executable, "--silent", "--show-error", "--output", os.devnull,
               "--connect-timeout", str(connect_timeout_s), "--max-time", str(timeout_s)]
    if resolve:
        host, ip = resolve
        address = f"[{ip}]" if ":" in ip else ip
        parsed_url = urlsplit(url)
        resolve_host = parsed_url.hostname or host
        port = parsed_url.port or (443 if parsed_url.scheme.lower() == "https" else 80)
        command += ["--resolve", f"{resolve_host}:{port}:{address}"]
    command += ["--write-out", "%{json}", url]
    try:
        process_timeout = timeout_s + 2
        if hard_timeout_s is not None:
            process_timeout = min(process_timeout, hard_timeout_s)
        completed = run_command(command, timeout=process_timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "exit_code": None, "error": str(exc), "raw_json": None}
    raw = completed.stdout.strip()
    try:
        payload = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        payload = {}
    ok = completed.returncode == 0
    return {
        "ok": ok,
        "exit_code": completed.returncode,
        "error": None if ok else completed.stderr.strip() or f"curl exited {completed.returncode}",
        "raw_json": payload or None,
        "http_status": int(payload.get("http_code", 0) or 0),
        "remote_ip": payload.get("remote_ip") or None,
        "time_namelookup_ms": _seconds_ms(payload.get("time_namelookup")),
        "time_connect_ms": _seconds_ms(payload.get("time_connect")),
        "time_appconnect_ms": _seconds_ms(payload.get("time_appconnect")),
        "time_starttransfer_ms": _seconds_ms(payload.get("time_starttransfer")),
        "time_total_ms": _seconds_ms(payload.get("time_total")),
        "tls_version": payload.get("tls_version") or payload.get("ssl_version"),
        "tls_version_status": "measured" if payload.get("tls_version") or payload.get("ssl_version")
        else "unavailable",
        "size_download": payload.get("size_download"),
    }


def _seconds_ms(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number * 1000


def ping_sample(host: str, *, count: int, timeout_s: float,
                packet_size: int | None = None, do_not_fragment: bool = False,
                hard_timeout_s: float | None = None,
                on_reply: Any = None) -> PingResult:
    return run_ping(host, count=count, timeout_s=timeout_s,
                    packet_size=packet_size, do_not_fragment=do_not_fragment,
                    hard_timeout_s=hard_timeout_s, on_reply=on_reply)
