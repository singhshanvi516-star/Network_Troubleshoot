"""Operating-system commands and parsers, isolated in one module."""

from __future__ import annotations

import locale
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path
from statistics import mean
from typing import Callable, Sequence

from .process_control import run_command, run_command_stream


@dataclass(frozen=True)
class PingResult:
    supported: bool
    sent: int | None
    received: int | None
    loss_pct: float | None
    avg_ms: float | None
    jitter_ms: float | None
    rtts_ms: tuple[float, ...]
    raw: str
    error: str | None = None
    timed_out: bool = False
    exit_code: int | None = None


def _is_windows(system: str | None = None) -> bool:
    return (system or platform.system()).lower().startswith("windows")


def _which_ping(system: str | None = None) -> str | None:
    return shutil.which("ping.exe" if _is_windows(system) else "ping") or shutil.which("ping")


def _which_trace(system: str | None = None) -> str | None:
    return shutil.which("tracert.exe" if _is_windows(system) else "traceroute") or (
        shutil.which("tracert") if _is_windows(system) else None
    )


def _parse_loss(output: str) -> tuple[int | None, int | None, float | None]:
    win = re.search(r"Packets:\s*Sent\s*=\s*(\d+),\s*Received\s*=\s*(\d+),\s*Lost\s*=\s*(\d+)\s*\((\d+)%\s*loss\)", output, re.I)
    if win:
        return int(win.group(1)), int(win.group(2)), float(win.group(4))
    linux = re.search(r"(\d+)\s+packets transmitted,\s*(\d+)\s+(?:packets )?received,.*?([\d.]+)%\s*packet loss", output, re.I | re.S)
    if linux:
        return int(linux.group(1)), int(linux.group(2)), float(linux.group(3))
    return None, None, None


def _parse_rtts(output: str) -> tuple[float, ...]:
    # Windows: time=12ms / time<1ms. Linux: time=12.3 ms.
    values: list[float] = []
    for match in re.finditer(r"time\s*[=<]\s*(\d+(?:\.\d+)?)\s*ms", output, re.I):
        values.append(float(match.group(1)))
    return tuple(values)


def _jitter(rtts: Sequence[float]) -> float | None:
    """Mean absolute change between consecutive RTT replies."""
    if len(rtts) < 2:
        return None
    return mean(abs(b - a) for a, b in zip(rtts, rtts[1:]))


def parse_ping_output(output: str, *, returncode: int = 0) -> PingResult:
    sent, received, loss = _parse_loss(output)
    rtts = _parse_rtts(output)
    avg: float | None = None
    win_avg = re.search(r"Average\s*=\s*(<\s*)?(\d+(?:\.\d+)?)\s*ms", output, re.I)
    linux_avg = re.search(r"(?:round-trip|rtt).*?=\s*[\d.]+/([\d.]+)/[\d.]+", output, re.I)
    if win_avg:
        avg = float(win_avg.group(2))
    elif linux_avg:
        avg = float(linux_avg.group(1))
    elif rtts:
        avg = mean(rtts)
    parsed = loss is not None or bool(rtts)
    supported = parsed and received != 0
    error = None if parsed and returncode == 0 else ("ping output could not be parsed" if not parsed else f"ping exited {returncode}")
    return PingResult(supported, sent, received, loss, avg, _jitter(rtts), rtts, output, error,
                      exit_code=returncode)


def ping_command(target: str, *, count: int, timeout_s: float, system: str | None = None,
                 packet_size: int | None = None, do_not_fragment: bool = False) -> list[str]:
    executable = _which_ping(system) or ("ping.exe" if _is_windows(system) else "ping")
    if _is_windows(system):
        command = [executable, "-n", str(count), "-w", str(int(timeout_s * 1000))]
        if packet_size is not None:
            command += ["-l", str(packet_size)]
        if do_not_fragment:
            command += ["-f"]
    else:
        command = [executable, "-c", str(count), "-W", str(max(1, int(timeout_s)))]
        if packet_size is not None:
            command += ["-s", str(packet_size)]
        if do_not_fragment:
            command += ["-M", "do"]
    return command + [target]


def run_ping(target: str, *, count: int, timeout_s: float, system: str | None = None,
             packet_size: int | None = None, do_not_fragment: bool = False,
             on_reply: Callable[[str], None] | None = None,
             hard_timeout_s: float | None = None) -> PingResult:
    command = ping_command(target, count=count, timeout_s=timeout_s, system=system,
                           packet_size=packet_size, do_not_fragment=do_not_fragment)
    try:
        completed, timed_out, _ = run_command_stream(
            command, timeout=min(count * (timeout_s + 1) + 5, hard_timeout_s) if hard_timeout_s is not None
            else count * (timeout_s + 1) + 5,
            on_stdout_line=(lambda line: (on_reply(line) if on_reply else None)),
        )
    except OSError as exc:
        return PingResult(False, None, None, None, None, None, (), "", str(exc))
    except subprocess.TimeoutExpired as exc:
        partial = exc.output or ""
        if isinstance(partial, bytes):
            partial = partial.decode(errors="replace")
        parsed = parse_ping_output(partial, returncode=0)
        return replace(parsed, error="ping command timed out", timed_out=True, exit_code=None)
    output = completed.stdout + completed.stderr
    parsed = parse_ping_output(output, returncode=completed.returncode if not timed_out else 0)
    if timed_out:
        return replace(parsed, error="ping command timed out", timed_out=True, exit_code=completed.returncode)
    return replace(parsed, exit_code=completed.returncode)


def trace_command(target: str, *, max_hops: int, timeout_s: float, wait_ms: int | None = None, system: str | None = None,
                  family: int | None = None) -> list[str]:
    executable = _which_trace(system) or ("tracert.exe" if _is_windows(system) else "traceroute")
    if _is_windows(system):
        per_hop_ms = max(1, int(wait_ms if wait_ms is not None else timeout_s * 1000 / max_hops))
        command = [executable, "-d"]
        if family in (4, 6):
            command.append(f"-{family}")
        return command + ["-h", str(max_hops), "-w", str(per_hop_ms), target]
    command = [executable, "-n"]
    if family in (4, 6):
        command.append(f"-{family}")
    per_probe_s = max(0.001, (wait_ms or int(timeout_s * 1000 / max_hops)) / 1000)
    return command + ["-m", str(max_hops), "-w", str(per_probe_s), target]


def run_trace(target: str, *, max_hops: int, timeout_s: float, system: str | None = None,
              family: int | None = None, wait_ms: int | None = None,
              silent_hop_limit: int | None = None,
              on_hop: Callable[[str], None] | None = None) -> tuple[str, int | None, str | None]:
    command = trace_command(target, max_hops=max_hops, timeout_s=timeout_s, wait_ms=wait_ms,
                            system=system, family=family)
    silent_count = 0

    def observe(line: str) -> bool:
        nonlocal silent_count
        if on_hop and re.match(r"^\s*\d+\s+", line):
            on_hop(line.rstrip())
        if re.match(r"^\s*\d+\s+", line):
            has_reply = bool(re.search(r"(?:<\s*)?\d+(?:\.\d+)?\s*ms", line, re.I))
            if "*" in line and not has_reply:
                silent_count += 1
            else:
                silent_count = 0
            return bool(silent_hop_limit and silent_count >= silent_hop_limit)
        return False
    try:
        completed, timed_out, stopped = run_command_stream(command, timeout=timeout_s, on_stdout_line=observe)
    except OSError as exc:
        return "", None, str(exc)
    error = "trace timed out" if timed_out else f"trace stopped after {silent_hop_limit} silent hops" if stopped else None
    return completed.stdout + completed.stderr, completed.returncode, error


def discover_gateway(system: str | None = None) -> str | None:
    if _is_windows(system):
        try:
            result = run_command(["route", "print", "-4"], timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            return None
        match = re.search(r"^\s*0\.0\.0\.0\s+0\.0\.0\.0\s+(\d+\.\d+\.\d+\.\d+)\s+", result.stdout, re.M)
        return match.group(1) if match else None
    try:
        result = run_command(["ip", "route", "show", "default"], timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = re.search(r"(?:^|\s)default\s+via\s+(\S+)", result.stdout)
    return match.group(1) if match else None


def curl_executable() -> str | None:
    return shutil.which("curl.exe") or shutil.which("curl")


def curl_version(executable: str) -> tuple[tuple[int, ...] | None, str]:
    try:
        result = run_command([executable, "--version"], timeout=5)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, str(exc)
    match = re.search(r"curl\s+(\d+(?:\.\d+)+)", result.stdout, re.I)
    if result.returncode != 0 or not match:
        return None, "could not parse curl --version output"
    return tuple(int(part) for part in match.group(1).split(".")), result.stdout.splitlines()[0]


def _curl_json_local_check(executable: str) -> tuple[bool, str]:
    """Verify `%{json}` against a temporary local file, without network access."""
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".txt", delete=False) as stream:
            stream.write("local curl capability check\n")
            local_path = stream.name
        try:
            result = run_command(
                [executable, "--silent", "--output", os.devnull, "--write-out", "%{json}",
                 Path(local_path).as_uri()],
                timeout=5,
            )
        finally:
            os.unlink(local_path)
        parsed = json.loads(result.stdout) if result.stdout else None
        ok = result.returncode == 0 and isinstance(parsed, dict) and "time_total" in parsed
        return ok, "local file URL JSON write-out " + ("passed" if ok else "failed")
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
        return False, f"local JSON write-out check failed: {exc}"


def startup_capabilities(*, system: str | None = None, probe_gateway: str | None = None,
                         perform_local_checks: bool = True) -> tuple[list[dict[str, str]], list[str]]:
    """Check local tools and loopback behavior only; never checks internet access."""
    system = system or platform.system()
    entries: list[dict[str, str]] = []
    fatal: list[str] = []

    def add(name: str, status: str, detail: str, required: bool = False) -> None:
        entries.append({"name": name, "status": status, "detail": detail})
        if required and status == "unavailable":
            fatal.append(name)

    py_ok = sys.version_info >= (3, 11)
    add("python", "verified" if py_ok else "unavailable", sys.version.split()[0], required=True)
    curl = curl_executable()
    if not curl:
        add("curl", "unavailable", "executable not found", required=True)
    else:
        version, detail = curl_version(curl)
        version_ok = version is not None and version >= (7, 70)
        if version_ok and perform_local_checks:
            checked, check_detail = _curl_json_local_check(curl)
            add("curl_json_writeout", "verified" if checked else "unavailable",
                f"{detail}; {check_detail}", required=True)
        else:
            add("curl_json_writeout", "unverified" if version_ok else "unavailable",
                detail if not version_ok else "local check skipped", required=True)

    ping = _which_ping(system)
    if not ping:
        add("ping", "unavailable", "executable not found", required=True)
    elif perform_local_checks:
        result = run_ping("127.0.0.1", count=1, timeout_s=1, system=system)
        ok = result.error is None and result.received is not None and result.received > 0
        add("ping", "verified" if ok else "unavailable", "loopback check " + ("passed" if ok else "failed"), required=True)
    else:
        add("ping", "unverified", "loopback check skipped", required=True)

    trace = _which_trace(system)
    if not trace:
        add("trace", "unavailable", "tracert/traceroute executable not found", required=True)
    elif perform_local_checks:
        output, code, error = run_trace("127.0.0.1", max_hops=1, timeout_s=2, system=system)
        ok = error is None and code == 0 and bool(output.strip())
        add("trace", "verified" if ok else "unavailable", "localhost check " + ("passed" if ok else "failed"), required=True)
    else:
        add("trace", "unverified", "localhost check skipped", required=True)

    try:
        import dns.resolver  # noqa: F401
        add("dns_library", "verified", "dnspython import succeeded")
    except ImportError as exc:
        add("dns_library", "unavailable", str(exc))
    try:
        import psutil
        add("cpu_measurement", "verified", f"psutil {psutil.__version__} imported")
    except ImportError as exc:
        add("cpu_measurement", "unavailable", str(exc))

    gateway = probe_gateway or discover_gateway(system)
    if gateway:
        add("gateway_discovery", "verified", gateway)
    else:
        add("gateway_discovery", "unavailable", "gateway was not set and could not be detected", required=True)

    language, encoding = locale.getlocale()
    language = language or "unknown"
    if language.lower().startswith("en"):
        add("system_output_language", "verified", f"locale {language}; encoding {encoding or 'unknown'}")
    else:
        add("system_output_language", "unverified", f"locale {language}; English tool output was not confirmed")

    # `probe_gateway` is consumed by the health check, not contacted here.
    return entries, fatal
