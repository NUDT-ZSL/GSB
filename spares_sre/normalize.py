"""Load, fingerprint, and normalize the scenario input files."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any


INPUT_FILES = (
    "registry.json",
    "probes.json",
    "events.json",
    "capacity_policy.json",
)

STAGE_ALIASES = {
    "query": "query",
    "catalog_query": "query",
    "查询": "query",
    "order": "order_acceptance",
    "order_acceptance": "order_acceptance",
    "order_intake": "order_acceptance",
    "订单受理": "order_acceptance",
    "transfer": "transfer_dispatch",
    "dispatch": "transfer_dispatch",
    "transfer_dispatch": "transfer_dispatch",
    "调拨派发": "transfer_dispatch",
}

DEFAULT_STAGES = ["query", "order_acceptance", "transfer_dispatch"]
DEFAULT_PERCENTILES = [50, 95, 99]
DEFAULT_SCORE_WEIGHTS = {
    "affected_requests": 0.001,
    "downstream_blast_radius": 1.5,
    "propagation_depth": 2.0,
    "business_level": 1.0,
}


class ScenarioInputError(ValueError):
    """Raised when a required input file cannot be read."""


def _read_json(path: Path) -> Any:
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError as exc:
        raise ScenarioInputError(f"missing input file: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ScenarioInputError(f"invalid JSON in {path}: {exc}") from exc


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def compute_input_fingerprint(documents: dict[str, Any]) -> str:
    """Fingerprint the parsed inputs, not their formatting or mtimes."""

    digest = hashlib.sha256()
    for name in INPUT_FILES:
        digest.update(name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(_canonical_json(documents[name]).encode("utf-8"))
        digest.update(b"\0")
    return digest.hexdigest()


def _as_float(value: Any, default: float | None = None) -> float | None:
    if value is None or value == "":
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(number):
        return default
    return number


def _as_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "required"}
    if isinstance(value, (int, float)):
        return bool(value)
    return default


def _normalize_stage_name(name: Any) -> str:
    text = str(name or "").strip()
    return STAGE_ALIASES.get(text.lower(), STAGE_ALIASES.get(text, text))


def _normalize_stages(raw: Any, errors: list[dict[str, Any]], record_id: str) -> dict[str, dict[str, Any]]:
    stages: dict[str, dict[str, Any]] = {}
    if raw is None:
        return stages

    items: list[tuple[str, Any]] = []
    if isinstance(raw, dict):
        items = list(raw.items())
    elif isinstance(raw, list):
        for entry in raw:
            if isinstance(entry, str):
                items.append((entry, {"weight": 1.0, "required": True}))
            elif isinstance(entry, dict):
                name = entry.get("stage", entry.get("name", entry.get("id")))
                items.append((str(name or ""), entry))
    else:
        errors.append(
            {
                "code": "invalid_stage_registration",
                "file": "registry.json",
                "record_id": record_id,
                "field": "stages",
                "message": "stages must be an object or a list",
                "raw": raw,
            }
        )
        return stages

    for raw_name, spec in items:
        stage = _normalize_stage_name(raw_name)
        if not stage:
            errors.append(
                {
                    "code": "invalid_stage_registration",
                    "file": "registry.json",
                    "record_id": record_id,
                    "field": "stages",
                    "message": "stage name is empty",
                    "raw": spec,
                }
            )
            continue

        if isinstance(spec, (int, float)):
            weight = float(spec)
            required = weight >= 1.0
        elif isinstance(spec, dict):
            weight = _as_float(spec.get("weight"), 1.0)
            required = _as_bool(spec.get("required"), weight >= 1.0)
        else:
            weight = 1.0
            required = True

        if weight is None or weight < 0:
            errors.append(
                {
                    "code": "invalid_stage_weight",
                    "file": "registry.json",
                    "record_id": record_id,
                    "field": f"stages.{stage}.weight",
                    "message": "stage weight must be a non-negative number",
                    "raw": spec,
                }
            )
            weight = 0.0

        stages[stage] = {
            "weight": round(min(weight, 1.0), 6),
            "required": required,
        }
    return stages


def _normalize_stations(raw: Any, errors: list[dict[str, Any]], record_id: str) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        values = [raw]
    elif isinstance(raw, list):
        values = raw
    else:
        errors.append(
            {
                "code": "invalid_station_registration",
                "file": "registry.json",
                "record_id": record_id,
                "field": "stations",
                "message": "stations must be a string or a list",
                "raw": raw,
            }
        )
        return []
    return sorted({str(value) for value in values if str(value).strip()})


def _percentile(sorted_values: list[float], percentile: float) -> float | None:
    if not sorted_values:
        return None
    rank = max(1, math.ceil((percentile / 100.0) * len(sorted_values)))
    return round(sorted_values[rank - 1], 6)


def _normalized_percentiles(probes: dict[str, Any], policy: dict[str, Any]) -> list[float]:
    raw = (
        probes.get("percentile_levels")
        or probes.get("percentiles")
        or policy.get("latency_percentiles")
        or DEFAULT_PERCENTILES
    )
    if not isinstance(raw, list):
        raw = DEFAULT_PERCENTILES
    result: list[float] = []
    for value in raw:
        number = _as_float(value)
        if number is not None and 0 < number <= 100:
            result.append(number)
    return result or [float(value) for value in DEFAULT_PERCENTILES]


def _event_time_key(value: Any) -> tuple[int, Any]:
    number = _as_float(value)
    if number is not None and not isinstance(value, bool):
        return (0, number)
    return (1, str(value))


def _normalize_target(event: dict[str, Any], fallback_event_id: str) -> dict[str, str] | None:
    target = event.get("target")
    if isinstance(target, dict):
        target_type = str(target.get("type", target.get("kind", ""))).strip().lower()
        target_id = str(target.get("id", target.get("service_id", target.get("edge_id", "")))).strip()
    else:
        target_type = str(event.get("target_type", "")).strip().lower()
        target_id = str(
            event.get("target_id", event.get("service_id", event.get("edge_id", "")))
        ).strip()

    if not target_type:
        if event.get("service_id"):
            target_type = "service"
        elif event.get("edge_id"):
            target_type = "edge"
    if target_type in {"node", "svc"}:
        target_type = "service"
    if target_type in {"link", "call_edge"}:
        target_type = "edge"
    if not target_id or target_type not in {"service", "edge"}:
        return None
    return {"type": target_type, "id": target_id}


def _normalize_events(
    raw_events: Any,
    services: dict[str, dict[str, Any]],
    edges: dict[str, dict[str, Any]],
    errors: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if isinstance(raw_events, dict):
        entries = raw_events.get("events", [])
    else:
        entries = raw_events
    if not isinstance(entries, list):
        raise ScenarioInputError("events.json must contain an events list")

    events: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(entries):
        if not isinstance(raw, dict):
            errors.append(
                {
                    "code": "invalid_event",
                    "file": "events.json",
                    "record_id": f"index:{index}",
                    "field": "",
                    "message": "event must be an object",
                    "raw": raw,
                }
            )
            continue

        generated_id = f"EVENT-{index + 1:04d}"
        event_id = str(raw.get("event_id", raw.get("id", generated_id))).strip() or generated_id
        record_id = str(raw.get("record_id", event_id))
        if event_id in seen_ids:
            errors.append(
                {
                    "code": "duplicate_event_id",
                    "file": "events.json",
                    "record_id": record_id,
                    "event_id": event_id,
                    "field": "event_id",
                    "message": "event id is duplicated; source order will be used after the id",
                    "raw": raw,
                }
            )
        seen_ids.add(event_id)

        kind = str(raw.get("kind", raw.get("type", ""))).strip().lower()
        kind_aliases = {
            "fault": "failure",
            "inject": "failure",
            "failure": "failure",
            "recover": "recovery",
            "restore": "recovery",
            "recovery": "recovery",
        }
        kind = kind_aliases.get(kind, kind)
        if kind not in {"failure", "recovery"}:
            errors.append(
                {
                    "code": "invalid_event_kind",
                    "file": "events.json",
                    "record_id": record_id,
                    "event_id": event_id,
                    "field": "kind",
                    "message": "event kind must be failure or recovery",
                    "raw": raw,
                }
            )
            continue

        target = _normalize_target(raw, event_id)
        if target is None:
            errors.append(
                {
                    "code": "invalid_event_target",
                    "file": "events.json",
                    "record_id": record_id,
                    "event_id": event_id,
                    "field": "target",
                    "message": "event target must name a service or edge",
                    "raw": raw,
                }
            )
            continue
        if target["type"] == "service" and target["id"] not in services:
            errors.append(
                {
                    "code": "unknown_event_service",
                    "file": "events.json",
                    "record_id": record_id,
                    "event_id": event_id,
                    "service_id": target["id"],
                    "field": "target.id",
                    "message": "event references an unregistered service; event skipped",
                    "raw": raw,
                }
            )
            continue
        if target["type"] == "edge" and target["id"] not in edges:
            errors.append(
                {
                    "code": "unknown_event_edge",
                    "file": "events.json",
                    "record_id": record_id,
                    "event_id": event_id,
                    "edge_id": target["id"],
                    "field": "target.id",
                    "message": "event references an unregistered edge; event skipped",
                    "raw": raw,
                }
            )
            continue

        logical_time = raw.get("logical_time", raw.get("time", index))
        severity = _as_float(raw.get("severity"), 1.0)
        threshold = _as_float(
            raw.get("sensitivity_threshold", raw.get("threshold")),
            0.0,
        )
        capacity_loss = _as_float(
            raw.get("capacity_loss_ratio", raw.get("capacity_loss")),
            0.0,
        )
        affected_requests = _as_float(raw.get("affected_requests", raw.get("request_volume")), 0.0)

        if severity is None or threshold is None or capacity_loss is None:
            errors.append(
                {
                    "code": "invalid_event_numeric_field",
                    "file": "events.json",
                    "record_id": record_id,
                    "event_id": event_id,
                    "field": "severity/sensitivity_threshold/capacity_loss_ratio",
                    "message": "numeric event fields must be finite numbers",
                    "raw": raw,
                }
            )
            severity = 1.0 if severity is None else severity
            threshold = 0.0 if threshold is None else threshold
            capacity_loss = 0.0 if capacity_loss is None else capacity_loss

        capacity_loss = min(1.0, max(0.0, capacity_loss))
        affected_requests = max(0.0, affected_requests or 0.0)
        events.append(
            {
                "event_id": event_id,
                "record_id": record_id,
                "ordinal": index,
                "logical_time": logical_time,
                "_time_key": list(_event_time_key(logical_time)),
                "kind": kind,
                "target": target,
                "severity": round(severity, 6),
                "sensitivity_threshold": round(threshold, 6),
                "capacity_loss_ratio": round(capacity_loss, 6),
                "affected_requests": round(affected_requests, 6),
                "active": kind == "failure" and severity >= threshold,
                "note": str(raw.get("note", raw.get("description", ""))),
            }
        )

    events.sort(
        key=lambda item: (
            item["_time_key"][0],
            item["_time_key"][1],
            item["event_id"],
            item["ordinal"],
        )
    )
    for item in events:
        item.pop("_time_key", None)
    return events


def load_scenario(input_dir: str | Path) -> dict[str, Any]:
    """Load and normalize all scenario files without stopping on bad records."""

    directory = Path(input_dir)
    documents = {name: _read_json(directory / name) for name in INPUT_FILES}
    fingerprint = compute_input_fingerprint(documents)
    errors: list[dict[str, Any]] = []

    registry = documents["registry.json"]
    probes = documents["probes.json"]
    events_doc = documents["events.json"]
    policy = documents["capacity_policy.json"]
    if not isinstance(registry, dict):
        raise ScenarioInputError("registry.json must contain an object")
    if not isinstance(probes, dict):
        raise ScenarioInputError("probes.json must contain an object")
    if not isinstance(policy, dict):
        raise ScenarioInputError("capacity_policy.json must contain an object")

    scenario_id = str(registry.get("scenario_id", "default-scenario"))
    declared_ids = {
        str(doc.get("scenario_id"))
        for doc in (probes, events_doc, policy)
        if isinstance(doc, dict) and doc.get("scenario_id") is not None
    }
    for declared in sorted(declared_ids):
        if declared != scenario_id:
            errors.append(
                {
                    "code": "scenario_id_mismatch",
                    "file": "scenario",
                    "record_id": scenario_id,
                    "field": "scenario_id",
                    "message": f"input document declares scenario_id {declared!r}",
                    "raw": declared,
                }
            )

    business_stages = policy.get("business_stages", DEFAULT_STAGES)
    if not isinstance(business_stages, list) or not business_stages:
        business_stages = list(DEFAULT_STAGES)
    business_stages = [_normalize_stage_name(item) for item in business_stages]
    business_stages = list(dict.fromkeys(stage for stage in business_stages if stage))

    services: dict[str, dict[str, Any]] = {}
    raw_services = registry.get("services", [])
    if not isinstance(raw_services, list):
        raise ScenarioInputError("registry.json services must be a list")
    for index, raw in enumerate(raw_services):
        if not isinstance(raw, dict):
            errors.append(
                {
                    "code": "invalid_service_record",
                    "file": "registry.json",
                    "record_id": f"index:{index}",
                    "field": "",
                    "message": "service record must be an object",
                    "raw": raw,
                }
            )
            continue

        service_id = str(raw.get("service_id", raw.get("id", ""))).strip()
        record_id = str(raw.get("record_id", f"service-index:{index}"))
        if not service_id:
            errors.append(
                {
                    "code": "missing_service_id",
                    "file": "registry.json",
                    "record_id": record_id,
                    "field": "service_id",
                    "message": "service record has no service_id; record skipped",
                    "raw": raw,
                }
            )
            continue
        if service_id in services:
            errors.append(
                {
                    "code": "duplicate_service_declaration",
                    "file": "registry.json",
                    "record_id": record_id,
                    "service_id": service_id,
                    "field": "service_id",
                    "message": (
                        f"duplicate declaration of {service_id}; "
                        f"first declaration {services[service_id]['record_id']} remains canonical"
                    ),
                    "raw": raw,
                }
            )
            continue

        raw_dc = str(raw.get("dc", raw.get("data_center", raw.get("machine_room", "")))).strip()
        dc = raw_dc
        if not dc:
            dc = "UNASSIGNED"
            errors.append(
                {
                    "code": "missing_dc",
                    "file": "registry.json",
                    "record_id": record_id,
                    "service_id": service_id,
                    "field": "dc",
                    "message": "machine-room affiliation is missing; normalized to UNASSIGNED",
                    "raw": raw,
                }
            )

        team = str(raw.get("team", raw.get("owner_team", ""))).strip() or "UNASSIGNED"
        level = _as_float(raw.get("business_level", raw.get("level")), 1.0)
        if level is None or int(level) != level or level < 0:
            errors.append(
                {
                    "code": "invalid_business_level",
                    "file": "registry.json",
                    "record_id": record_id,
                    "service_id": service_id,
                    "field": "business_level",
                    "message": "business_level must be a non-negative integer; normalized to 1",
                    "raw": raw,
                }
            )
            level = 1.0

        services[service_id] = {
            "service_id": service_id,
            "record_id": record_id,
            "name": str(raw.get("name", service_id)),
            "dc": dc,
            "dc_registered": bool(raw_dc),
            "team": team,
            "business_level": int(level),
            "stages": _normalize_stages(raw.get("stages"), errors, record_id),
            "stations": _normalize_stations(raw.get("stations"), errors, record_id),
            "latency_percentiles": {},
            "probe_sample_count": 0,
        }

    edges: dict[str, dict[str, Any]] = {}
    raw_edges = registry.get("edges", [])
    if not isinstance(raw_edges, list):
        raise ScenarioInputError("registry.json edges must be a list")
    for index, raw in enumerate(raw_edges):
        if not isinstance(raw, dict):
            errors.append(
                {
                    "code": "invalid_edge_record",
                    "file": "registry.json",
                    "record_id": f"index:{index}",
                    "field": "",
                    "message": "edge record must be an object",
                    "raw": raw,
                }
            )
            continue

        source = str(raw.get("from", raw.get("source", raw.get("from_service", "")))).strip()
        target = str(raw.get("to", raw.get("target", raw.get("to_service", "")))).strip()
        generated_id = f"{source}->{target}"
        edge_id = str(raw.get("edge_id", raw.get("id", generated_id))).strip() or generated_id
        record_id = str(raw.get("record_id", f"edge-index:{index}"))
        if source not in services or target not in services:
            errors.append(
                {
                    "code": "edge_unknown_endpoint",
                    "file": "registry.json",
                    "record_id": record_id,
                    "edge_id": edge_id,
                    "field": "from/to",
                    "message": "edge endpoint is not a registered service; edge skipped",
                    "raw": raw,
                }
            )
            continue
        if edge_id in edges:
            errors.append(
                {
                    "code": "duplicate_edge_declaration",
                    "file": "registry.json",
                    "record_id": record_id,
                    "edge_id": edge_id,
                    "field": "edge_id",
                    "message": (
                        f"duplicate declaration of {edge_id}; "
                        f"first declaration {edges[edge_id]['record_id']} remains canonical"
                    ),
                    "raw": raw,
                }
            )
            continue

        capacity = _as_float(raw.get("capacity", raw.get("capacity_limit")))
        load = _as_float(raw.get("current_load", raw.get("load")), 0.0)
        if capacity is None or capacity <= 0 or load is None or load < 0:
            errors.append(
                {
                    "code": "invalid_edge_capacity",
                    "file": "registry.json",
                    "record_id": record_id,
                    "edge_id": edge_id,
                    "field": "capacity/current_load",
                    "message": "capacity must be positive and current_load non-negative; edge skipped",
                    "raw": raw,
                }
            )
            continue

        conflict = capacity < load
        normalized_load = load
        if conflict:
            normalized_load = capacity
            errors.append(
                {
                    "code": "capacity_below_current_load",
                    "file": "registry.json",
                    "record_id": record_id,
                    "edge_id": edge_id,
                    "field": "capacity/current_load",
                    "message": (
                        f"capacity {capacity:g} is below current_load {load:g}; "
                        "load is clamped to capacity for replay and the original pair is retained"
                    ),
                    "raw": raw,
                }
            )

        edges[edge_id] = {
            "edge_id": edge_id,
            "record_id": record_id,
            "source": source,
            "target": target,
            "capacity": round(capacity, 6),
            "current_load": round(normalized_load, 6),
            "reported_current_load": round(load, 6),
            "load_capacity_conflict": conflict,
            "current_load_ratio": round(normalized_load / capacity, 6),
        }

    outgoing: dict[str, list[str]] = {service_id: [] for service_id in services}
    incoming: dict[str, list[str]] = {service_id: [] for service_id in services}
    for edge in edges.values():
        outgoing[edge["source"]].append(edge["edge_id"])
        incoming[edge["target"]].append(edge["edge_id"])
    for edge_ids in outgoing.values():
        edge_ids.sort()
    for edge_ids in incoming.values():
        edge_ids.sort()

    percentile_levels = _normalized_percentiles(probes, policy)
    samples = probes.get("samples", [])
    if not isinstance(samples, list):
        raise ScenarioInputError("probes.json samples must be a list")
    latencies: dict[str, list[float]] = {service_id: [] for service_id in services}
    for index, raw in enumerate(samples):
        if not isinstance(raw, dict):
            errors.append(
                {
                    "code": "invalid_probe_sample",
                    "file": "probes.json",
                    "record_id": f"index:{index}",
                    "field": "",
                    "message": "probe sample must be an object",
                    "raw": raw,
                }
            )
            continue
        service_id = str(raw.get("service_id", raw.get("service", ""))).strip()
        latency = _as_float(raw.get("latency_ms", raw.get("latency")))
        if service_id not in services:
            errors.append(
                {
                    "code": "probe_unknown_service",
                    "file": "probes.json",
                    "record_id": str(raw.get("probe_id", f"probe-index:{index}")),
                    "service_id": service_id,
                    "field": "service_id",
                    "message": "probe references an unregistered service; sample skipped",
                    "raw": raw,
                }
            )
            continue
        if latency is None or latency < 0:
            errors.append(
                {
                    "code": "invalid_probe_latency",
                    "file": "probes.json",
                    "record_id": str(raw.get("probe_id", f"probe-index:{index}")),
                    "service_id": service_id,
                    "field": "latency_ms",
                    "message": "probe latency must be a non-negative number; sample skipped",
                    "raw": raw,
                }
            )
            continue
        latencies[service_id].append(latency)

    for service_id, service in services.items():
        values = sorted(latencies[service_id])
        service["probe_sample_count"] = len(values)
        service["latency_percentiles"] = {
            f"p{str(level).rstrip('0').rstrip('.').replace('.', '_')}": _percentile(values, level)
            for level in percentile_levels
        }

    events = _normalize_events(events_doc, services, edges, errors)
    score_weights_raw = policy.get("score_weights", {})
    score_weights = dict(DEFAULT_SCORE_WEIGHTS)
    if isinstance(score_weights_raw, dict):
        for key in DEFAULT_SCORE_WEIGHTS:
            number = _as_float(score_weights_raw.get(key))
            if number is not None and number >= 0:
                score_weights[key] = number

    rate_limit = policy.get("rate_limit", {})
    if not isinstance(rate_limit, dict):
        rate_limit = {}
    rate_limit_ratio = _as_float(
        rate_limit.get("incoming_capacity_ratio", rate_limit.get("ratio")),
        0.35,
    )
    if rate_limit_ratio is None or rate_limit_ratio <= 0:
        rate_limit_ratio = 0.35

    return {
        "scenario_id": scenario_id,
        "input_dir": str(directory),
        "input_fingerprint": fingerprint,
        "services": services,
        "edges": edges,
        "outgoing": outgoing,
        "incoming": incoming,
        "events": events,
        "policy": {
            "business_stages": business_stages,
            "latency_percentiles": percentile_levels,
            "score_weights": score_weights,
            "rate_limit_ratio": round(min(1.0, rate_limit_ratio), 6),
        },
        "errors": errors,
    }


def scenario_summary_inputs(scenario: dict[str, Any]) -> dict[str, Any]:
    """Compact, JSON-safe view of normalized inputs for artifacts."""

    return {
        "scenario_id": scenario["scenario_id"],
        "input_fingerprint": scenario["input_fingerprint"],
        "service_count": len(scenario["services"]),
        "edge_count": len(scenario["edges"]),
        "event_count": len(scenario["events"]),
        "error_count": len(scenario["errors"]),
        "services": scenario["services"],
        "edges": scenario["edges"],
        "policy": scenario["policy"],
    }
