"""Shared normalization helpers for scenario data."""

from __future__ import annotations

import copy
import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any


DEFAULT_BATCH_SECONDS = 60
DEFAULT_TIMELINE_START = "2026-01-01T00:00:00Z"


def deep_copy(value: Any) -> Any:
    return copy.deepcopy(value)


def stable_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def digest(value: Any) -> str:
    return hashlib.sha256(stable_json(value).encode("utf-8")).hexdigest()


def parse_int(value: Any) -> int | None:
    """Parse an integral JSON number without accepting booleans or strings."""

    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def normalize_sha256(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    candidate = value.strip().lower()
    for prefix in ("sha256:", "sha256="):
        if candidate.startswith(prefix):
            candidate = candidate[len(prefix) :]
            break
    if len(candidate) != 64:
        return None
    if any(ch not in "0123456789abcdef" for ch in candidate):
        return None
    return candidate


def parse_iso(value: str) -> datetime:
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def format_iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z"
    )


def timeline_start(scenario: dict[str, Any]) -> datetime:
    value = scenario.get("timeline_start", DEFAULT_TIMELINE_START)
    try:
        return parse_iso(value)
    except (TypeError, ValueError):
        return parse_iso(DEFAULT_TIMELINE_START)


def offset_time(scenario: dict[str, Any], seconds: float) -> str:
    value = timeline_start(scenario) + timedelta(seconds=float(seconds))
    return format_iso(value)


def node_by_id(scenario: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {node["id"]: node for node in scenario["nodes"]}


def terminal_by_id(scenario: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {terminal["id"]: terminal for terminal in scenario["terminals"]}


def chunk_by_id(scenario: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {chunk["id"]: chunk for chunk in scenario["chunks"]}


def upload_samples(profile: dict[str, Any]) -> list[int]:
    raw = profile.get("upload_usage_bps", 0)
    if isinstance(raw, list):
        return [int(item) for item in raw]
    return [int(raw)]


def profile_for_node(
    scenario: dict[str, Any], node_id: str
) -> dict[str, Any]:
    """Resolve node-specific bandwidth with global fallback."""

    global_cfg = scenario.get("bandwidth", {})
    result = {
        "uplink_limit_bps": global_cfg.get("uplink_limit_bps", 1_000_000_000),
        "upload_usage_bps": upload_samples(global_cfg),
        "batch_seconds": global_cfg.get(
            "batch_seconds", global_cfg.get("sample_interval_seconds", DEFAULT_BATCH_SECONDS)
        ),
        "migration_reserve_ratio": global_cfg.get("migration_reserve_ratio", 1.0),
    }
    node_profiles = global_cfg.get("node_profiles", {})
    node_profile = node_profiles.get(node_id, {}) if isinstance(node_profiles, dict) else {}
    if isinstance(node_profile, dict):
        for key in ("uplink_limit_bps", "batch_seconds", "migration_reserve_ratio"):
            if key in node_profile:
                result[key] = node_profile[key]
        if "upload_usage_bps" in node_profile:
            result["upload_usage_bps"] = upload_samples(node_profile)
    nodes = node_by_id(scenario)
    node = nodes.get(node_id, {})
    for key in ("uplink_limit_bps", "batch_seconds", "migration_reserve_ratio"):
        if key in node:
            result[key] = node[key]
    if "upload_usage_bps" in node:
        result["upload_usage_bps"] = upload_samples(node)
    return result

