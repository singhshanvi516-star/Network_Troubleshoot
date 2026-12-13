"""YAML configuration loading and validation for the approved file shapes."""

from __future__ import annotations

from dataclasses import dataclass
import ipaddress
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml


class ConfigurationError(ValueError):
    """A user-correctable configuration problem (CLI exit code 4)."""

    exit_code = 4


@dataclass(frozen=True)
class LoadedConfiguration:
    settings_path: Path
    profile_path: Path
    target_paths: tuple[Path, ...]
    settings: dict[str, Any]
    profile: dict[str, Any]
    targets: tuple[dict[str, Any], ...]


_REQUIRED_SETTINGS = (
    "operator_name", "probe_name", "probe_region", "default_region",
    "probe_floor_ms", "gateway", "resolvers", "selfcheck_domain",
    "selfcheck", "network_classification", "sampling", "target_files",
    "profile", "output_dir",
)
_TARGET_FIELDS = {
    "host", "category", "region", "url", "ping", "https", "reference",
    "quick", "ping_address", "overrides", "notes",
}
_PROFILE_FIELDS = ("rtt_ms", "loss_pct", "jitter_ms", "dns_ms", "connect_ratio", "tls_ratio", "server_wait_ms", "total_ms", "calibration")


def _read_yaml(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as stream:
            value = yaml.safe_load(stream)
    except FileNotFoundError as exc:
        raise ConfigurationError(f"configuration file not found: {path}") from exc
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigurationError(f"cannot read YAML file {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ConfigurationError(f"{path} must contain a YAML mapping at its root")
    return value


def _require_keys(mapping: dict[str, Any], keys: tuple[str, ...], context: str) -> None:
    missing = [key for key in keys if key not in mapping]
    if missing:
        raise ConfigurationError(f"{context} is missing required field(s): {', '.join(missing)}")


def _resolve(base: Path, configured: Any, context: str) -> Path:
    if not isinstance(configured, str) or not configured.strip():
        raise ConfigurationError(f"{context} must be a non-empty path")
    path = Path(configured)
    return path if path.is_absolute() else (base / path).resolve()


def _validate_target(target: Any, path: Path, index: int) -> dict[str, Any]:
    context = f"{path} target #{index}"
    if not isinstance(target, dict):
        raise ConfigurationError(f"{context} must be a mapping")
    _require_keys(target, ("host", "category", "region"), context)
    for field in ("host", "category", "region"):
        if not isinstance(target[field], str) or not target[field].strip():
            raise ConfigurationError(f"{context}.{field} must be a non-empty string")
        target[field] = target[field].strip()
    unknown = sorted(set(target) - _TARGET_FIELDS)
    if unknown:
        raise ConfigurationError(f"{context} has unknown field(s): {', '.join(unknown)}")
    for field in ("ping", "https", "reference", "quick"):
        if field in target and not isinstance(target[field], bool):
            raise ConfigurationError(f"{context}.{field} must be true or false")
    if "ping_address" in target:
        if not isinstance(target["host"], str):
            raise ConfigurationError(f"{context}.ping_address can only be used with a hostname target")
        try:
            ipaddress.ip_address(target["host"])
        except ValueError:
            pass
        else:
            raise ConfigurationError(f"{context}.ping_address can only be used with a hostname target")
        try:
            target["ping_address"] = str(ipaddress.ip_address(target["ping_address"]))
        except (ValueError, TypeError) as exc:
            raise ConfigurationError(f"{context}.ping_address must be an IP address") from exc
    if "overrides" in target and not isinstance(target["overrides"], dict):
        raise ConfigurationError(f"{context}.overrides must be a mapping")
    if "url" in target:
        if not isinstance(target["url"], str):
            raise ConfigurationError(f"{context}.url must be a string")
        parsed_url = urlsplit(target["url"])
        if parsed_url.scheme not in {"http", "https"} or not parsed_url.hostname:
            raise ConfigurationError(f"{context}.url must be an absolute HTTP or HTTPS URL")
        if parsed_url.hostname.casefold().rstrip(".") != target["host"].casefold().rstrip("."):
            raise ConfigurationError(f"{context}.url hostname must match host")
    if not target.get("https", True) and "url" in target:
        raise ConfigurationError(f"{context}.url cannot be set when https is false")
    try:
        ipaddress.ip_address(target["host"])
    except ValueError:
        pass
    else:
        if target.get("https", True):
            raise ConfigurationError(f"{context}: IP-literal targets must set https: false")
        if "url" in target:
            raise ConfigurationError(f"{context}: IP-literal ping-only targets cannot have a url")
        if target.get("ping", True) is not True:
            raise ConfigurationError(f"{context}: IP-literal target must enable ping")
    if "notes" in target and not isinstance(target["notes"], str):
        raise ConfigurationError(f"{context}.notes must be a string")
    return dict(target)


def _number(value: Any, context: str, *, minimum: float = 0) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < minimum:
        raise ConfigurationError(f"{context} must be a number greater than or equal to {minimum:g}")
    return float(value)


def _validate_profile(profile: dict[str, Any], profile_path: Path) -> dict[str, dict[str, Any]]:
    missing = [field for field in _PROFILE_FIELDS if field not in profile]
    if missing:
        raise ConfigurationError(f"{profile_path} is missing profile field(s): {', '.join(missing)}")
    regions = profile["rtt_ms"]
    if not isinstance(regions, dict) or not regions:
        raise ConfigurationError(f"{profile_path}.rtt_ms must be a non-empty mapping of region labels")
    for region, limits in regions.items():
        if not isinstance(region, str) or not isinstance(limits, dict):
            raise ConfigurationError(f"{profile_path}.rtt_ms entries must map region labels to mappings")
        _require_keys(limits, ("healthy", "warning"), f"{profile_path}.rtt_ms.{region}")
        healthy = _number(limits["healthy"], f"{profile_path}.rtt_ms.{region}.healthy")
        warning = _number(limits["warning"], f"{profile_path}.rtt_ms.{region}.warning")
        if warning < healthy:
            raise ConfigurationError(f"{profile_path}.rtt_ms.{region}.warning must be at least healthy")
    for field in ("loss_pct", "jitter_ms", "dns_ms", "server_wait_ms", "total_ms"):
        limits = profile[field]
        if not isinstance(limits, dict):
            raise ConfigurationError(f"{profile_path}.{field} must be a mapping")
        _require_keys(limits, ("healthy", "warning"), f"{profile_path}.{field}")
        healthy = _number(limits["healthy"], f"{profile_path}.{field}.healthy")
        warning = _number(limits["warning"], f"{profile_path}.{field}.warning")
        if warning < healthy:
            raise ConfigurationError(f"{profile_path}.{field}.warning must be at least healthy")
    if profile["calibration"] not in {"starter", "calibrated"}:
        raise ConfigurationError(f"{profile_path}.calibration must be 'starter' or 'calibrated'")
    for field, minimum_key in (("connect_ratio", "min_connect_ms"), ("tls_ratio", "min_tls_ms")):
        limits = profile[field]
        if not isinstance(limits, dict):
            raise ConfigurationError(f"{profile_path}.{field} must be a mapping")
        _require_keys(limits, ("healthy", "warning", minimum_key), f"{profile_path}.{field}")
        healthy = _number(limits["healthy"], f"{profile_path}.{field}.healthy")
        warning = _number(limits["warning"], f"{profile_path}.{field}.warning")
        _number(limits[minimum_key], f"{profile_path}.{field}.{minimum_key}")
        if warning < healthy:
            raise ConfigurationError(f"{profile_path}.{field}.warning must be at least healthy")
    return regions


def _validate_settings_values(settings: dict[str, Any]) -> None:
    for field in ("operator_name", "probe_region", "default_region", "selfcheck_domain", "output_dir"):
        if not isinstance(settings[field], str) or not settings[field].strip():
            raise ConfigurationError(f"settings.{field} must be a non-empty string")
    _number(settings["probe_floor_ms"], "settings.probe_floor_ms")

    gateway = settings["gateway"]
    if gateway != "auto":
        try:
            ipaddress.ip_address(gateway)
        except (ValueError, TypeError) as exc:
            raise ConfigurationError("settings.gateway must be 'auto' or an IP address") from exc

    network = settings["network_classification"]
    for field in ("own_network_prefixes", "upstream_internal_prefixes"):
        prefixes = network.get(field)
        if not isinstance(prefixes, list):
            raise ConfigurationError(f"settings.network_classification.{field} must be a list")
        for prefix in prefixes:
            try:
                ipaddress.ip_network(prefix, strict=False)
            except (ValueError, TypeError) as exc:
                raise ConfigurationError(f"invalid prefix in settings.network_classification.{field}: {prefix!r}") from exc
    border = network.get("border_router")
    if border is not None:
        try:
            ipaddress.ip_address(border)
        except (ValueError, TypeError) as exc:
            raise ConfigurationError("settings.network_classification.border_router must be an IP or null") from exc

    resolvers = settings["resolvers"]
    if not isinstance(resolvers, dict) or "ours" not in resolvers or not isinstance(resolvers.get("public"), list):
        raise ConfigurationError("settings.resolvers must contain ours and a public list")
    if resolvers["ours"] != "auto":
        try:
            ipaddress.ip_address(resolvers["ours"])
        except (ValueError, TypeError) as exc:
            raise ConfigurationError("settings.resolvers.ours must be 'auto' or an IP address") from exc
    for address in resolvers["public"]:
        try:
            ipaddress.ip_address(address)
        except (ValueError, TypeError) as exc:
            raise ConfigurationError(f"invalid public resolver IP: {address!r}") from exc

    selfcheck = settings["selfcheck"]
    if not isinstance(selfcheck, dict):
        raise ConfigurationError("settings.selfcheck must be a mapping")
    _require_keys(selfcheck, ("gateway_avg_ms", "gateway_max_loss_pct", "cpu_pct", "use_gateway_ping"), "settings.selfcheck")
    for field in ("gateway_avg_ms", "gateway_max_loss_pct", "cpu_pct"):
        _number(selfcheck[field], f"settings.selfcheck.{field}")
    if not isinstance(selfcheck["use_gateway_ping"], bool):
        raise ConfigurationError("settings.selfcheck.use_gateway_ping must be true or false")

    sampling = settings["sampling"]
    if not isinstance(sampling, dict):
        raise ConfigurationError("settings.sampling must be a mapping")
    sample_fields = (
        "samples_per_target", "sample_gap_s", "early_stop_failures", "ping_count", "loss_probe_count",
        "ping_timeout_s", "curl_timeout_s", "curl_connect_timeout_s", "retest_delay_s",
        "retest_samples", "per_address_samples", "per_address_pings", "max_addresses_per_target",
        "check_other_family", "max_escalated_targets", "trace_max_hops", "trace_wait_ms",
        "trace_timeout_s", "trace_stop_after_silent_hops", "run_time_budget_s",
    )
    _require_keys(sampling, sample_fields, "settings.sampling")
    for field in sample_fields:
        if field == "check_other_family":
            if not isinstance(sampling[field], bool):
                raise ConfigurationError("settings.sampling.check_other_family must be true or false")
            continue
        _number(sampling[field], f"settings.sampling.{field}", minimum=1)


def load_configuration(settings_file: str | Path, *, kind: str = "check_all") -> LoadedConfiguration:
    """Load settings/profile/target YAML and validate approved structural rules.

    Paths in settings are resolved relative to the settings file. `kind` may be
    `check`, `check_all`, or `diagnose`.
    """
    if kind not in {"check", "check_all", "diagnose"}:
        raise ConfigurationError("kind must be 'check', 'check_all', or 'diagnose'")

    settings_path = Path(settings_file).resolve()
    settings = _read_yaml(settings_path)
    _require_keys(settings, _REQUIRED_SETTINGS, "settings")
    if not isinstance(settings["operator_name"], str) or not settings["operator_name"].strip() or settings["operator_name"].strip().upper() == "REQUIRED":
        raise ConfigurationError("settings.operator_name must be set to the operator's name")
    if not isinstance(settings["probe_name"], str) or not settings["probe_name"].strip() or settings["probe_name"].strip().upper() == "REQUIRED":
        raise ConfigurationError("settings.probe_name must be set to the probe's name")
    if not isinstance(settings["target_files"], list):
        raise ConfigurationError("settings.target_files must be a list")
    if not isinstance(settings["network_classification"], dict):
        raise ConfigurationError("settings.network_classification must be a mapping")
    _validate_settings_values(settings)

    base = settings_path.parent
    settings = dict(settings)
    settings["output_dir"] = str(_resolve(base, settings["output_dir"], "settings.output_dir"))
    profile_path = _resolve(base, settings["profile"], "settings.profile")
    profile = _read_yaml(profile_path)
    regions = _validate_profile(profile, profile_path)

    target_paths: list[Path] = []
    targets: list[dict[str, Any]] = []
    seen_hosts: dict[str, Path] = {}
    for configured_file in settings["target_files"]:
        target_path = _resolve(base, configured_file, "settings.target_files entry")
        target_doc = _read_yaml(target_path)
        if set(target_doc) != {"targets"}:
            raise ConfigurationError(f"{target_path} must have only a top-level 'targets' field")
        entries = target_doc["targets"]
        if not isinstance(entries, list):
            raise ConfigurationError(f"{target_path}.targets must be a list")
        target_paths.append(target_path)
        for index, entry in enumerate(entries, start=1):
            target = _validate_target(entry, target_path, index)
            host_key = target["host"].strip().rstrip(".").casefold()
            if host_key in seen_hosts:
                raise ConfigurationError(
                    f"duplicate target host '{target['host']}' in {target_path}; first declared in {seen_hosts[host_key]}"
                )
            seen_hosts[host_key] = target_path
            targets.append(target)

    labels = set(regions)
    for field in ("probe_region", "default_region"):
        value = settings[field]
        if value not in labels:
            raise ConfigurationError(f"settings.{field} region '{value}' is not defined in {profile_path}.rtt_ms")
    for target in targets:
        if target["region"] not in labels:
            raise ConfigurationError(
                f"target '{target['host']}' region '{target['region']}' is not defined in {profile_path}.rtt_ms"
            )

    if kind in {"check", "check_all"} and not targets:
        raise ConfigurationError(f"{kind} has no targets; add at least one target to a target file")

    return LoadedConfiguration(
        settings_path=settings_path,
        profile_path=profile_path,
        target_paths=tuple(target_paths),
        settings=settings,
        profile=profile,
        targets=tuple(targets),
    )
