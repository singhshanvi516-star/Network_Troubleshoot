"""Read-only comparison of two saved run JSON files."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class ComparisonError(ValueError):
    exit_code = 4


@dataclass(frozen=True)
class RunFile:
    path: Path
    data: dict[str, Any]
    notices: tuple[str, ...]


def _major_version(value: Any) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    return value.split(".", 1)[0]


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def _host_key(value: Any) -> str:
    return str(value).strip().rstrip(".").casefold()


def _profile_info(run: dict[str, Any]) -> tuple[str | None, str | None]:
    files = run.get("config", {}).get("files", [])
    if isinstance(files, list) and len(files) > 1 and isinstance(files[1], dict):
        return files[1].get("name"), files[1].get("sha256")
    return None, None


def load_run_file(path: str | Path) -> RunFile:
    file_path = Path(path)
    try:
        data = json.loads(file_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ComparisonError(f"cannot read JSON run file {file_path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ComparisonError(f"{file_path} must contain a JSON object")
    if _major_version(data.get("schema_version")) != "1":
        raise ComparisonError(f"{file_path} has an incompatible schema_version")
    if data.get("valid") is not True:
        raise ComparisonError(f"{file_path} has valid: false or no valid status")
    targets = data.get("targets")
    if not isinstance(targets, list) or not targets:
        raise ComparisonError(f"{file_path} has no targets")
    seen: set[str] = set()
    for target in targets:
        if not isinstance(target, dict) or not target.get("host"):
            raise ComparisonError(f"{file_path} contains a target without a host")
        key = _host_key(target["host"])
        if key in seen:
            raise ComparisonError(f"{file_path} has duplicate host '{target['host']}'")
        seen.add(key)
    notices: list[str] = []
    if data.get("complete") is False:
        notices.append(f"{file_path.name} is incomplete; comparing only hosts it contains")
    return RunFile(file_path, data, tuple(notices))


def _target_ips(target: dict[str, Any]) -> list[str]:
    found: set[str] = set()
    for sample in target.get("raw_samples", []):
        for resolver in sample.get("dns", {}).values():
            for answers in resolver.get("answers", {}).values():
                for answer in answers:
                    if answer.get("address"):
                        found.add(str(answer["address"]))
    for result in target.get("per_ip_results", []):
        if result.get("ip"):
            found.add(str(result["ip"]))
    return sorted(found)


def _compatibility(ours: dict[str, Any], theirs: dict[str, Any]) -> tuple[bool, list[str], str | None]:
    notices: list[str] = []
    if ours.get("operator_name") != theirs.get("operator_name"):
        notices.append("operator names differ; compare thresholds and network context")
    our_profile = _profile_info(ours)
    their_profile = _profile_info(theirs)
    if our_profile != their_profile:
        notices.append("profiles differ; thresholds may differ")
    our_time = _parse_time(ours.get("started_at"))
    their_time = _parse_time(theirs.get("started_at"))
    if our_time is None or their_time is None:
        return False, notices, "run start time missing or unparseable"
    gap_seconds = abs((our_time - their_time).total_seconds())
    if gap_seconds > 30 * 60:
        return False, notices, f"runs are {int(gap_seconds // 60)} minutes apart (over 30 minutes)"
    return True, notices, None


def _outcome(our_rating: str, their_rating: str) -> str:
    if "Warning" in (our_rating, their_rating):
        return "inconclusive"
    if our_rating == "Bad" and their_rating == "Healthy":
        return "our path"
    if our_rating == "Bad" and their_rating == "Bad":
        return "destination problem"
    if our_rating == "Healthy" and their_rating == "Bad":
        return "check the other probe"
    return "inconclusive"


def compare_target_records(ours: dict[str, Any], our_target: dict[str, Any],
                           theirs: RunFile) -> dict[str, Any]:
    compatible, notices, gap_reason = _compatibility(ours, theirs.data)
    notices = list(dict.fromkeys([*theirs.notices, *notices]))
    key = _host_key(our_target.get("host"))
    other_target = next((target for target in theirs.data["targets"] if _host_key(target.get("host")) == key), None)
    if other_target is None:
        return {"host": our_target.get("host"), "outcome": "not compared", "other_rating": None,
                "our_rating": our_target.get("rating"), "our_ips": _target_ips(our_target),
                "other_ips": [], "different_ips": [], "notices": notices}
    our_ips = _target_ips(our_target)
    other_ips = _target_ips(other_target)
    different_ips = sorted(set(our_ips) ^ set(other_ips))
    if not compatible:
        return {"host": our_target.get("host"), "outcome": "inconclusive", "other_rating": other_target.get("rating"),
                "our_rating": our_target.get("rating"), "our_ips": our_ips, "other_ips": other_ips,
                "different_ips": different_ips,
                "notices": [*notices, gap_reason]}
    return {"host": our_target.get("host"),
            "outcome": _outcome(str(our_target.get("rating")), str(other_target.get("rating"))),
            "other_rating": other_target.get("rating"), "our_rating": our_target.get("rating"),
            "our_ips": our_ips, "other_ips": other_ips,
            "different_ips": different_ips, "notices": notices}


def compare_run_files(ours_path: str | Path, theirs_path: str | Path) -> dict[str, Any]:
    ours = load_run_file(ours_path)
    theirs = load_run_file(theirs_path)
    compatible, notices, gap_reason = _compatibility(ours.data, theirs.data)
    notices = list(dict.fromkeys([*ours.notices, *theirs.notices, *notices]))
    other_map = {_host_key(target["host"]): target for target in theirs.data["targets"]}
    ours_map = {_host_key(target["host"]): target for target in ours.data["targets"]}
    targets: list[dict[str, Any]] = []
    for key, our_target in ours_map.items():
        other_target = other_map.get(key)
        if other_target is None:
            targets.append({"host": our_target["host"], "outcome": "not compared",
                            "our_rating": our_target.get("rating"), "other_rating": None,
                            "our_ips": _target_ips(our_target), "other_ips": [], "different_ips": []})
            continue
        our_ips = _target_ips(our_target)
        other_ips = _target_ips(other_target)
        different_ips = sorted(set(our_ips) ^ set(other_ips))
        outcome = (_outcome(str(our_target.get("rating")), str(other_target.get("rating")))
                   if compatible else "inconclusive")
        targets.append({"host": our_target["host"], "outcome": outcome,
                        "our_rating": our_target.get("rating"), "other_rating": other_target.get("rating"),
                        "our_ips": our_ips, "other_ips": other_ips,
                        "different_ips": different_ips})
    for key, other_target in other_map.items():
        if key not in ours_map:
            targets.append({"host": other_target["host"], "outcome": "not compared",
                            "our_rating": None, "other_rating": other_target.get("rating"),
                            "our_ips": [], "other_ips": _target_ips(other_target), "different_ips": []})
    if not compatible and gap_reason:
        notices.append(gap_reason)
    return {"compatible_time_window": compatible, "notices": list(dict.fromkeys(notices)), "targets": targets}
