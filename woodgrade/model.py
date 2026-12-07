from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any, Iterable


INPUT_FILES = {
    "graph": "graph.json",
    "ledger": "ledger.json",
    "detection_events": "detection_events.json",
    "control_events": "control_events.json",
    "config": "config.json",
}


def canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def digest_json(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def write_json(path: str | Path, value: Any) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )


def read_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _read_input_path(path: str | Path) -> dict[str, Any]:
    source = Path(path)
    if source.is_dir():
        missing = [name for name in INPUT_FILES.values() if not (source / name).is_file()]
        if missing:
            raise FileNotFoundError(
                f"input directory {source} is missing files: {', '.join(missing)}"
            )
        return {key: read_json(source / filename) for key, filename in INPUT_FILES.items()}

    data = read_json(source)
    if not isinstance(data, dict):
        raise ValueError("scenario file must contain a JSON object")
    required = ("graph", "ledger", "detection_events", "control_events")
    missing = [key for key in required if key not in data]
    if missing:
        raise ValueError(f"scenario file is missing keys: {', '.join(missing)}")
    return {
        "graph": data["graph"],
        "ledger": data["ledger"],
        "detection_events": data["detection_events"],
        "control_events": data["control_events"],
        "config": data.get("config", {}),
    }


def load_scenario(path: str | Path) -> dict[str, Any]:
    raw = _read_input_path(path)
    if not isinstance(raw["graph"], dict):
        raise ValueError("graph must be an object")
    if not isinstance(raw["ledger"], dict):
        raise ValueError("ledger must be an object")
    if not isinstance(raw["config"], dict):
        raise ValueError("config must be an object")
    for key in ("detection_events", "control_events"):
        value = raw[key]
        if isinstance(value, dict):
            value = value.get("events")
        if not isinstance(value, list):
            raise ValueError(f"{key} must be a list or an object with an events list")
        raw[key] = value
    return raw


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _add_issue(
    issues: list[dict[str, Any]],
    code: str,
    category: str,
    ids: Iterable[str],
    message: str,
) -> None:
    issues.append(
        {
            "code": code,
            "category": category,
            "ids": sorted({str(item) for item in ids}),
            "message": message,
        }
    )


def _aggregate_issues(issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[str, dict[str, Any]] = {}
    for issue in issues:
        group = grouped.setdefault(
            issue["code"],
            {
                "code": issue["code"],
                "category": issue["category"],
                "ids": set(),
                "messages": set(),
                "occurrences": 0,
            },
        )
        group["ids"].update(issue["ids"])
        group["messages"].add(issue["message"])
        group["occurrences"] += 1
    result = []
    for code in sorted(grouped):
        group = grouped[code]
        result.append(
            {
                "type": group["code"],
                "category": group["category"],
                "occurrence_count": group["occurrences"],
                "ids": sorted(group["ids"]),
                "messages": sorted(group["messages"]),
            }
        )
    return result


def _has_cycle(nodes: list[dict[str, Any]], edges: list[dict[str, Any]]) -> list[str]:
    indegree = {node["id"]: 0 for node in nodes}
    adjacency: dict[str, list[str]] = {node["id"]: [] for node in nodes}
    for edge in edges:
        source, target = edge.get("source"), edge.get("target")
        if source in adjacency and target in indegree:
            adjacency[source].append(target)
            indegree[target] += 1
    queue = sorted(node_id for node_id, degree in indegree.items() if degree == 0)
    visited: list[str] = []
    while queue:
        current = queue.pop(0)
        visited.append(current)
        for target in sorted(adjacency[current]):
            indegree[target] -= 1
            if indegree[target] == 0:
                queue.append(target)
        queue.sort()
    cyclic = sorted(node_id for node_id, degree in indegree.items() if degree > 0)
    return cyclic if len(visited) != len(nodes) else []


def validate_scenario(raw: dict[str, Any]) -> dict[str, Any]:
    issues: list[dict[str, Any]] = []
    graph = raw.get("graph", {}) if isinstance(raw.get("graph", {}), dict) else {}
    ledger = raw.get("ledger", {}) if isinstance(raw.get("ledger", {}), dict) else {}
    config = raw.get("config", {}) if isinstance(raw.get("config", {}), dict) else {}
    nodes = graph.get("nodes", [])
    edges = graph.get("edges", [])
    sections_raw = ledger.get("sections", [])
    detections_raw = raw.get("detection_events", [])
    controls_raw = raw.get("control_events", [])

    for key, value in (
        ("graph.nodes", nodes),
        ("graph.edges", edges),
        ("ledger.sections", sections_raw),
        ("detection_events", detections_raw),
        ("control_events", controls_raw),
    ):
        if not isinstance(value, list):
            _add_issue(
                issues,
                "invalid_container",
                "schema",
                [key],
                f"{key} must be a list",
            )
    if not isinstance(nodes, list):
        nodes = []
    if not isinstance(edges, list):
        edges = []
    if not isinstance(sections_raw, list):
        sections_raw = []
    if not isinstance(detections_raw, list):
        detections_raw = []
    if not isinstance(controls_raw, list):
        controls_raw = []

    if not all(isinstance(item, dict) for item in nodes):
        _add_issue(issues, "invalid_node", "schema", ["graph.nodes"], "every node must be an object")
        nodes = [item for item in nodes if isinstance(item, dict)]
    if not all(isinstance(item, dict) for item in edges):
        _add_issue(issues, "invalid_edge", "schema", ["graph.edges"], "every edge must be an object")
        edges = [item for item in edges if isinstance(item, dict)]
    if not all(isinstance(item, dict) for item in sections_raw):
        _add_issue(
            issues,
            "invalid_section",
            "schema",
            ["ledger.sections"],
            "every ledger section must be an object",
        )
        sections_raw = [item for item in sections_raw if isinstance(item, dict)]

    node_by_id: dict[str, dict[str, Any]] = {}
    node_duplicates: set[str] = set()
    for index, node in enumerate(nodes):
        node_id = node.get("id")
        if not isinstance(node_id, str) or not node_id.strip():
            _add_issue(
                issues,
                "invalid_node_id",
                "schema",
                [str(node_id), f"node-index:{index}"],
                "node id must be a non-empty string",
            )
            continue
        if node_id in node_by_id:
            node_duplicates.add(node_id)
            continue
        if node.get("type") not in {"section", "service", "link"}:
            _add_issue(
                issues,
                "invalid_node_type",
                "schema",
                [node_id],
                "node type must be section, service or link",
            )
        node_by_id[node_id] = node
    if node_duplicates:
        _add_issue(
            issues,
            "duplicate_node_id",
            "uniqueness",
            node_duplicates,
            "node identifiers must be unique across the unified model",
        )

    edge_by_id: dict[str, dict[str, Any]] = {}
    edge_duplicates: set[str] = set()
    missing_endpoints: set[str] = set()
    for index, edge in enumerate(edges):
        edge_id = edge.get("id")
        if not isinstance(edge_id, str) or not edge_id.strip():
            _add_issue(
                issues,
                "invalid_edge_id",
                "schema",
                [str(edge_id), f"edge-index:{index}"],
                "edge id must be a non-empty string",
            )
            continue
        if edge_id in edge_by_id:
            edge_duplicates.add(edge_id)
            continue
        edge_by_id[edge_id] = edge
        source, target = edge.get("source"), edge.get("target")
        for endpoint in (source, target):
            if not isinstance(endpoint, str) or endpoint not in node_by_id:
                missing_endpoints.add(str(endpoint))
                _add_issue(
                    issues,
                    "missing_edge_endpoint",
                    "reference",
                    [edge_id, str(endpoint)],
                    "both endpoints of an dependency edge must exist",
                )
    if edge_duplicates:
        _add_issue(
            issues,
            "duplicate_edge_id",
            "uniqueness",
            edge_duplicates,
            "edge identifiers must be unique",
        )
    if missing_endpoints:
        _add_issue(
            issues,
            "missing_edge_endpoint",
            "reference",
            missing_endpoints,
            "dependency edges reference missing nodes",
        )

    if not missing_endpoints and not node_duplicates:
        cyclic = _has_cycle(list(node_by_id.values()), list(edge_by_id.values()))
        if cyclic:
            _add_issue(
                issues,
                "dependency_cycle",
                "graph",
                cyclic,
                "dependency graph must be acyclic for deterministic propagation and recovery",
            )

    section_nodes = {node_id for node_id, node in node_by_id.items() if node.get("type") == "section"}
    service_nodes = {node_id for node_id, node in node_by_id.items() if node.get("type") == "service"}
    link_nodes = {node_id for node_id, node in node_by_id.items() if node.get("type") == "link"}

    section_by_id: dict[str, dict[str, Any]] = {}
    section_duplicates: set[str] = set()
    for index, section in enumerate(sections_raw):
        section_id = section.get("id")
        if not isinstance(section_id, str) or not section_id.strip():
            _add_issue(
                issues,
                "invalid_section_id",
                "schema",
                [str(section_id), f"section-index:{index}"],
                "section ledger id must be a non-empty string",
            )
            continue
        if section_id in section_by_id:
            section_duplicates.add(section_id)
            continue
        section_by_id[section_id] = section
        if section_id not in section_nodes:
            _add_issue(
                issues,
                "unknown_section_ledger",
                "reference",
                [section_id],
                "ledger section has no matching section node",
            )
        declared = section.get("declared_capacity")
        capacity = section.get("capacity")
        rate_limit = section.get("rate_limit")
        weight = section.get("weight")
        for field, value, maximum in (
            ("declared_capacity", declared, None),
            ("capacity", capacity, declared),
            ("rate_limit", rate_limit, declared),
        ):
            if not _is_number(value) or value < 0:
                _add_issue(
                    issues,
                    "invalid_section_numeric",
                    "numeric",
                    [section_id, field],
                    f"{field} must be non-negative and finite",
                )
            elif maximum is not None and _is_number(maximum) and value > maximum:
                _add_issue(
                    issues,
                    "section_value_exceeds_declared_capacity",
                    "numeric",
                    [section_id, field],
                    f"{field} must not exceed declared_capacity",
                )
        if not _is_number(weight) or weight < 0:
            _add_issue(
                issues,
                "invalid_section_weight",
                "numeric",
                [section_id],
                "section business weight must be non-negative and finite",
            )
    if section_duplicates:
        _add_issue(
            issues,
            "duplicate_section_id",
            "uniqueness",
            section_duplicates,
            "section ledger identifiers must be unique",
        )
    missing_ledgers = sorted(section_nodes - set(section_by_id))
    if missing_ledgers:
        _add_issue(
            issues,
            "missing_section_ledger",
            "reference",
            missing_ledgers,
            "every section node needs one ledger entry",
        )

    rate_limits = config.get("rate_limits", {})
    if not isinstance(rate_limits, dict):
        _add_issue(
            issues,
            "invalid_rate_limit_config",
            "schema",
            ["config.rate_limits"],
            "config.rate_limits must be an object",
        )
        rate_limits = {}
    for section_id, limit in rate_limits.items():
        if section_id not in section_by_id:
            _add_issue(
                issues,
                "unknown_rate_limit_section",
                "reference",
                [section_id],
                "rate limit override references an unknown section",
            )
            continue
        section = section_by_id[section_id]
        declared = section.get("declared_capacity")
        if not _is_number(limit) or limit < 0:
            _add_issue(
                issues,
                "invalid_rate_limit",
                "numeric",
                [section_id],
                "rate limit must be non-negative and finite",
            )
        elif _is_number(declared) and limit > declared:
            _add_issue(
                issues,
                "rate_limit_exceeds_declared_capacity",
                "numeric",
                [section_id],
                "rate limit override must not exceed declared_capacity",
            )

    bypass = config.get("bypass", {})
    if not isinstance(bypass, dict):
        _add_issue(
            issues,
            "invalid_bypass_config",
            "schema",
            ["config.bypass"],
            "config.bypass must be an object mapping sections to backup links",
        )
        bypass = {}
    for section_id, routes in bypass.items():
        if section_id not in section_nodes:
            _add_issue(
                issues,
                "unknown_bypass_section",
                "reference",
                [section_id],
                "bypass configuration references an unknown section",
            )
        route_ids = routes if isinstance(routes, list) else [routes]
        if not route_ids or not all(isinstance(route, str) for route in route_ids):
            _add_issue(
                issues,
                "invalid_bypass_route",
                "schema",
                [section_id],
                "bypass routes must be a link id or a non-empty list of link ids",
            )
            continue
        for route in route_ids:
            if route not in link_nodes:
                _add_issue(
                    issues,
                    "unknown_bypass_link",
                    "reference",
                    [section_id, route],
                    "bypass route must reference an existing link node",
                )
            elif "capacity" not in node_by_id[route]:
                _add_issue(
                    issues,
                    "missing_backup_capacity",
                    "numeric",
                    [section_id, route],
                    "bypass link must declare a diversion capacity",
                )

    backup_links = {
        link_id: node_by_id[link_id]
        for link_id in link_nodes
        if "capacity" in node_by_id[link_id]
    }
    for link_id, node in backup_links.items():
        capacity = node.get("capacity")
        if not _is_number(capacity) or capacity < 0:
            _add_issue(
                issues,
                "invalid_backup_capacity",
                "numeric",
                [link_id],
                "link capacity must be non-negative and finite",
            )

    detection_by_id: dict[str, dict[str, Any]] = {}
    detection_duplicates: set[str] = set()
    for index, event in enumerate(detections_raw):
        if not isinstance(event, dict):
            _add_issue(
                issues,
                "invalid_detection_event",
                "schema",
                [f"detection-index:{index}"],
                "detection event must be an object",
            )
            continue
        event_id = event.get("id")
        if not isinstance(event_id, str) or not event_id.strip():
            _add_issue(
                issues,
                "invalid_detection_event_id",
                "schema",
                [str(event_id), f"detection-index:{index}"],
                "detection event id must be a non-empty string",
            )
            continue
        if event_id in detection_by_id:
            detection_duplicates.add(event_id)
            continue
        detection_by_id[event_id] = event
        section_id, service_id = event.get("section"), event.get("service")
        if not isinstance(section_id, str) or section_id not in section_nodes:
            _add_issue(
                issues,
                "unknown_detection_section",
                "reference",
                [event_id, str(section_id)],
                "detection event references an unknown section",
            )
        if not isinstance(service_id, str) or service_id not in service_nodes:
            _add_issue(
                issues,
                "unknown_detection_service",
                "reference",
                [event_id, str(service_id)],
                "detection event references an unknown service",
            )
        count = event.get("count", 1)
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            _add_issue(
                issues,
                "invalid_detection_count",
                "numeric",
                [event_id],
                "detection count must be a non-negative integer",
            )
        time = event.get("time")
        if not _is_number(time) or time < 0:
            _add_issue(
                issues,
                "invalid_detection_time",
                "numeric",
                [event_id],
                "detection time must be non-negative and finite",
            )
    if detection_duplicates:
        _add_issue(
            issues,
            "duplicate_detection_event_id",
            "uniqueness",
            detection_duplicates,
            "detection event identifiers must be unique",
        )

    control_by_id: dict[str, dict[str, Any]] = {}
    control_duplicates: set[str] = set()
    for index, event in enumerate(controls_raw):
        if not isinstance(event, dict):
            _add_issue(
                issues,
                "invalid_control_event",
                "schema",
                [f"control-index:{index}"],
                "control event must be an object",
            )
            continue
        event_id = event.get("id")
        if event_id is None:
            event_id = f"CE{index + 1:04d}"
        if not isinstance(event_id, str) or not event_id.strip():
            _add_issue(
                issues,
                "invalid_control_event_id",
                "schema",
                [str(event_id), f"control-index:{index}"],
                "control event id must be a non-empty string",
            )
            continue
        if event_id in control_by_id:
            control_duplicates.add(event_id)
            continue
        control_by_id[event_id] = event
        event_type = event.get("type", event.get("event_type"))
        if not isinstance(event_type, str) or event_type not in {"fault", "recovery"}:
            _add_issue(
                issues,
                "invalid_control_event_type",
                "schema",
                [event_id, str(event_type)],
                "control event type must be fault or recovery",
            )
        target = event.get("target", event.get("node"))
        if not isinstance(target, str) or target not in node_by_id:
            _add_issue(
                issues,
                "unknown_control_target",
                "reference",
                [event_id, str(target)],
                "control event target must reference an existing node",
            )
        time = event.get("time")
        if not _is_number(time) or time < 0:
            _add_issue(
                issues,
                "invalid_control_time",
                "numeric",
                [event_id],
                "control event time must be non-negative and finite",
            )
        if "cost" in event and (not _is_number(event["cost"]) or event["cost"] < 0):
            _add_issue(
                issues,
                "invalid_recovery_cost",
                "numeric",
                [event_id],
                "recovery cost must be non-negative and finite",
            )
    if control_duplicates:
        _add_issue(
            issues,
            "duplicate_control_event_id",
            "uniqueness",
            control_duplicates,
            "control event identifiers must be unique",
        )

    aggregated = _aggregate_issues(issues)
    return {
        "valid": not aggregated,
        "error_count": len(issues),
        "conflict_type_count": len(aggregated),
        "conflicts": aggregated,
    }


def effective_rate_limits(raw: dict[str, Any]) -> dict[str, float]:
    limits: dict[str, float] = {}
    for section in raw["ledger"]["sections"]:
        if isinstance(section.get("rate_limit"), (int, float)) and not isinstance(
            section.get("rate_limit"), bool
        ):
            limits[section["id"]] = float(section["rate_limit"])
    for section_id, limit in raw.get("config", {}).get("rate_limits", {}).items():
        if _is_number(limit):
            limits[section_id] = float(limit)
    return limits


def bypass_routes(raw: dict[str, Any]) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    for section_id, routes in raw.get("config", {}).get("bypass", {}).items():
        if isinstance(routes, str):
            result[section_id] = [routes]
        elif isinstance(routes, list):
            result[section_id] = [route for route in routes if isinstance(route, str)]
    return result


def scenario_digest(raw: dict[str, Any]) -> str:
    return digest_json(raw)


def load_and_validate(path: str | Path) -> tuple[dict[str, Any], dict[str, Any]]:
    raw = load_scenario(path)
    validation = validate_scenario(raw)
    return raw, validation
