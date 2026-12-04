"""Input normalization, topology-domain snapshots, and exact balance accounting."""

from __future__ import annotations

import copy
import json
from typing import Any, Iterable

FORMAT_VERSION = 1
MISSING_RACK_REASON = "missing_rack_label"


class InputError(ValueError):
    """Raised when the normalized input cannot be adjudicated unambiguously."""


class _Missing:
    pass


_MISSING = _Missing()


def canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def pretty_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        indent=2,
        allow_nan=False,
    )


def _pick(mapping: dict[str, Any], *keys: str, default: Any = _MISSING) -> Any:
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    if default is not _MISSING:
        return default
    raise InputError(f"missing required field: {keys[0]}")


def _as_bool(value: Any, *, field: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "yes", "1", "online", "ready"}:
            return True
        if lowered in {"false", "no", "0", "offline", "notready", "not-ready"}:
            return False
    raise InputError(f"{field} must be a boolean, got {value!r}")


def _as_non_negative_int(value: Any, *, field: str) -> int:
    if isinstance(value, bool):
        raise InputError(f"{field} must be an integer, got boolean")
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise InputError(f"{field} must be an integer, got {value!r}") from exc
    if number < 0:
        raise InputError(f"{field} must be >= 0, got {number}")
    return number


def _normalize_capacity(value: Any, domains: Iterable[str], *, field: str) -> Any:
    if value is None:
        return None
    if isinstance(value, dict):
        result: dict[str, int] = {}
        for domain, cap in value.items():
            result[str(domain)] = _as_non_negative_int(
                cap, field=f"{field}[{domain!r}]"
            )
        return result
    return _as_non_negative_int(value, field=field)


def _normalize_nodes(raw: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], list[str]]:
    nodes: dict[str, dict[str, Any]] = {}
    declared_racks: set[str] = set()

    def add_node(node_id: Any, rack: Any = None, online: Any = True, source: Any = None) -> None:
        node_id = str(node_id)
        rack_value = None if rack is None or str(rack).strip() == "" else str(rack)
        record = {
            "node_id": node_id,
            "rack": rack_value,
            "online": _as_bool(online, field=f"nodes[{node_id}].online"),
        }
        if source is not None:
            record["source"] = source
        if node_id in nodes and nodes[node_id]["rack"] != rack_value:
            raise InputError(f"node {node_id!r} has conflicting rack labels")
        nodes[node_id] = record
        if rack_value:
            declared_racks.add(rack_value)

    raw_nodes = raw.get("nodes")
    if isinstance(raw_nodes, dict):
        for node_id, payload in raw_nodes.items():
            if isinstance(payload, str):
                add_node(node_id, payload)
            elif isinstance(payload, dict):
                rack = _pick(
                    payload,
                    "rack",
                    "rack_label",
                    "rackLabel",
                    "domain",
                    "topology_domain",
                    "topologyDomain",
                    default=None,
                )
                online = _pick(
                    payload,
                    "online",
                    "ready",
                    "status",
                    default=True,
                )
                if isinstance(online, str) and online.lower() == "offline":
                    online = False
                add_node(
                    _pick(payload, "node_id", "nodeId", "id", "name", default=node_id),
                    rack,
                    online,
                )
            else:
                raise InputError(f"invalid node entry for {node_id!r}")
    elif isinstance(raw_nodes, list):
        for index, payload in enumerate(raw_nodes):
            if isinstance(payload, str):
                add_node(payload, None)
            elif isinstance(payload, dict):
                online = _pick(
                    payload,
                    "online",
                    "ready",
                    "status",
                    default=True,
                )
                if isinstance(online, str) and online.lower() == "offline":
                    online = False
                add_node(
                    _pick(payload, "node_id", "nodeId", "id", "name", default=f"node-{index}"),
                    _pick(
                        payload,
                        "rack",
                        "rack_label",
                        "rackLabel",
                        "domain",
                        "topology_domain",
                        "topologyDomain",
                        default=None,
                    ),
                    online,
                )
            else:
                raise InputError(f"invalid node entry at index {index}")

    for key in ("rack_assignments", "rackAssignments", "node_racks", "nodeRacks"):
        assignments = raw.get(key)
        if assignments is None:
            continue
        if not isinstance(assignments, dict):
            raise InputError(f"{key} must be an object mapping node id to rack")
        for node_id, rack in assignments.items():
            if isinstance(rack, dict):
                add_node(
                    node_id,
                    _pick(rack, "rack", "domain", default=None),
                    _pick(rack, "online", "ready", default=True),
                )
            else:
                add_node(node_id, rack)

    raw_racks = raw.get("racks")
    if isinstance(raw_racks, list):
        for index, rack in enumerate(raw_racks):
            if isinstance(rack, str):
                declared_racks.add(rack)
            elif isinstance(rack, dict):
                rack_name = _pick(
                    rack,
                    "rack",
                    "rack_label",
                    "rackLabel",
                    "domain",
                    "id",
                    "name",
                    default=f"rack-{index}",
                )
                declared_racks.add(str(rack_name))
                for node_payload in rack.get("nodes", []):
                    if isinstance(node_payload, str):
                        add_node(node_payload, rack_name)
                    elif isinstance(node_payload, dict):
                        add_node(
                            _pick(
                                node_payload,
                                "node_id",
                                "nodeId",
                                "id",
                                "name",
                                default=f"{rack_name}-node-{len(nodes)}",
                            ),
                            _pick(node_payload, "rack", "domain", default=rack_name),
                            _pick(node_payload, "online", "ready", default=True),
                        )
                    else:
                        raise InputError(f"invalid node in rack {rack_name!r}")
            else:
                raise InputError(f"invalid racks entry at index {index}")
    elif isinstance(raw_racks, dict):
        for rack_name, payload in raw_racks.items():
            declared_racks.add(str(rack_name))
            if isinstance(payload, list):
                for node_payload in payload:
                    if isinstance(node_payload, str):
                        add_node(node_payload, rack_name)
                    elif isinstance(node_payload, dict):
                        add_node(
                            _pick(
                                node_payload,
                                "node_id",
                                "nodeId",
                                "id",
                                "name",
                                default=f"{rack_name}-node-{len(nodes)}",
                            ),
                            _pick(node_payload, "rack", "domain", default=rack_name),
                            _pick(node_payload, "online", "ready", default=True),
                        )

    return nodes, sorted(declared_racks)


def _normalize_config(
    payload: dict[str, Any],
    defaults: dict[str, Any],
    *,
    initial_replica_count: int,
    declared_domains: list[str],
) -> dict[str, Any]:
    merged = dict(defaults)
    merged.update(payload)
    nested_config: dict[str, Any] = {}
    for nested_key in (
        "topology",
        "topology_spread",
        "topologySpread",
        "batch",
        "rollout",
    ):
        nested_value = merged.get(nested_key)
        if isinstance(nested_value, dict):
            nested_config.update(nested_value)
    merged = {**nested_config, **merged}

    max_unavailable = _as_non_negative_int(
        _pick(
            merged,
            "max_unavailable",
            "maxUnavailable",
            "batch_size",
            "batchSize",
            default=1,
        ),
        field="config.max_unavailable",
    )
    if max_unavailable < 1:
        raise InputError("config.max_unavailable must be at least 1 for an eviction batch")

    min_per_domain = _as_non_negative_int(
        _pick(
            merged,
            "min_replicas_per_domain",
            "minReplicasPerDomain",
            "min_replicas_per_topology_domain",
            "minReplicasPerTopologyDomain",
            "min_available_per_domain",
            "minAvailablePerDomain",
            "topology_min",
            "topologyMin",
            "domain_min",
            default=1,
        ),
        field="config.min_replicas_per_domain",
    )

    capacity_raw = _pick(
        merged,
        "max_pods_per_rack",
        "maxPodsPerRack",
        "max_replicas_per_rack",
        "maxReplicasPerRack",
        "per_rack_cap",
        "perRackCap",
        default=None,
    )
    capacity = _normalize_capacity(
        capacity_raw, declared_domains, field="config.max_pods_per_rack"
    )

    min_available = _pick(
        merged,
        "min_available_replicas",
        "minAvailableReplicas",
        "min_available",
        "minAvailable",
        default=initial_replica_count,
    )
    min_available = _as_non_negative_int(
        min_available, field="config.min_available_replicas"
    )

    enforce_available = _pick(
        merged,
        "enforce_available_lower_bound",
        "enforceAvailableLowerBound",
        "enforce_ready_floor",
        default=True,
    )
    enforce_available = _as_bool(
        enforce_available, field="config.enforce_available_lower_bound"
    )

    explicit_domains = _pick(
        merged,
        "domains",
        "topology_domains",
        "topologyDomains",
        default=None,
    )
    if explicit_domains is not None:
        if not isinstance(explicit_domains, list) or not all(
            isinstance(item, str) for item in explicit_domains
        ):
            raise InputError("config.domains must be a list of rack/domain labels")
        domains = sorted(set(explicit_domains))
    else:
        domains = sorted(set(declared_domains))

    max_evictions_per_domain = _pick(
        merged,
        "max_evictions_per_domain",
        "maxEvictionsPerDomain",
        "per_domain_batch_cap",
        "perDomainBatchCap",
        default=None,
    )
    if max_evictions_per_domain is not None:
        max_evictions_per_domain = _as_non_negative_int(
            max_evictions_per_domain,
            field="config.max_evictions_per_domain",
        )

    return {
        "max_unavailable": max_unavailable,
        "min_replicas_per_domain": min_per_domain,
        "max_pods_per_rack": capacity,
        "min_available_replicas": min_available,
        "enforce_available_lower_bound": enforce_available,
        "max_evictions_per_domain": max_evictions_per_domain,
        "domains": domains,
    }


def _normalize_one_service(
    payload: dict[str, Any],
    defaults: dict[str, Any],
    nodes: dict[str, dict[str, Any]],
    global_domains: list[str],
) -> dict[str, Any]:
    service_id = str(
        _pick(payload, "service_id", "serviceId", "id", "name", default="scan-service")
    )
    old_version = str(
        _pick(payload, "old_version", "oldVersion", "current_version", default="v1")
    )
    new_version = str(
        _pick(payload, "new_version", "newVersion", "target_version", default="v2")
    )
    if old_version == new_version:
        raise InputError(
            f"service {service_id!r}: old_version and new_version must differ"
        )

    raw_replicas = _pick(payload, "replicas", "pods", default=[])
    if not isinstance(raw_replicas, list):
        raise InputError(f"service {service_id!r}: replicas must be a list")

    replicas: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for index, item in enumerate(raw_replicas):
        if not isinstance(item, dict):
            raise InputError(
                f"service {service_id!r}: replica entry {index} must be an object"
            )
        replica_id = str(
            _pick(
                item,
                "replica_id",
                "replicaId",
                "pod_id",
                "podId",
                "id",
                "name",
                default=f"{service_id}-pod-{index + 1}",
            )
        )
        if replica_id in seen_ids:
            raise InputError(
                f"service {service_id!r}: duplicate replica id {replica_id!r}"
            )
        seen_ids.add(replica_id)

        node_id = _pick(item, "node_id", "nodeId", "node", default=None)
        node_id = None if node_id is None else str(node_id)
        node_record = nodes.get(node_id, {}) if node_id is not None else {}

        explicit_rack = _pick(
            item,
            "rack",
            "rack_label",
            "rackLabel",
            "domain",
            "topology_domain",
            "topologyDomain",
            default=None,
        )
        if explicit_rack is None or str(explicit_rack).strip() == "":
            rack = node_record.get("rack")
        else:
            rack = str(explicit_rack)
        domain = rack if rack is not None else None

        version = str(
            _pick(item, "version", "replica_version", "replicaVersion", default=old_version)
        )
        ready_raw = _pick(
            item, "ready", "is_ready", "isReady", "status", default=True
        )
        if isinstance(ready_raw, str):
            ready_raw = ready_raw.strip().lower() in {
                "true",
                "yes",
                "1",
                "ready",
                "online",
            }
        ready = _as_bool(
            ready_raw, field=f"service {service_id!r} replica {replica_id!r}.ready"
        )

        replicas.append(
            {
                "replica_id": replica_id,
                "service_id": service_id,
                "node_id": node_id,
                "rack": rack,
                "domain": domain,
                "version": version,
                "ready": ready,
                "created_batch": item.get("created_batch"),
            }
        )
    replicas.sort(key=lambda repl: repl["replica_id"])

    config = _normalize_config(
        payload.get("config", {}) if isinstance(payload.get("config", {}), dict) else {},
        defaults,
        initial_replica_count=len(replicas),
        declared_domains=global_domains,
    )

    replica_domains = sorted(
        {repl["domain"] for repl in replicas if repl["domain"] is not None}
    )
    if config["domains"]:
        domains = sorted(set(config["domains"]) | set(replica_domains))
    else:
        domains = sorted(set(global_domains) | set(replica_domains))
    config["domains"] = domains

    warnings: list[str] = []
    capacity = config["max_pods_per_rack"]
    if isinstance(capacity, int):
        for domain in domains:
            count = sum(1 for repl in replicas if repl["domain"] == domain)
            if count > capacity:
                warnings.append(
                    f"service {service_id!r}: domain {domain!r} starts at {count} "
                    f"replicas above max_pods_per_rack={capacity}"
                )
    elif isinstance(capacity, dict):
        for domain in domains:
            count = sum(1 for repl in replicas if repl["domain"] == domain)
            cap = capacity.get(domain)
            if cap is not None and count > cap:
                warnings.append(
                    f"service {service_id!r}: domain {domain!r} starts at {count} "
                    f"replicas above max_pods_per_rack={cap}"
                )

    return {
        "service_id": service_id,
        "old_version": old_version,
        "new_version": new_version,
        "config": config,
        "domains": domains,
        "replicas": replicas,
        "warnings": warnings,
    }


def normalize_input(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize a user-supplied input document into the kernel state model."""

    if not isinstance(raw, dict):
        raise InputError("input root must be an object")

    nodes, declared_racks = _normalize_nodes(raw)

    defaults: dict[str, Any] = {}
    for key in ("defaults", "config"):
        value = raw.get(key)
        if isinstance(value, dict):
            defaults.update(value)
    for key in (
        "maxUnavailable",
        "max_unavailable",
        "minReplicasPerDomain",
        "min_replicas_per_domain",
        "maxPodsPerRack",
        "max_pods_per_rack",
    ):
        if key in raw:
            defaults[key] = raw[key]

    raw_services = raw.get("services")
    if raw_services is None:
        if "replicas" not in raw and "pods" not in raw:
            raise InputError("input must contain services or a top-level replicas list")
        service_payload = {
            "service_id": _pick(
                raw, "service_id", "serviceId", default="scan-service"
            ),
            "old_version": _pick(raw, "old_version", "oldVersion", default="v1"),
            "new_version": _pick(raw, "new_version", "newVersion", default="v2"),
            "config": raw.get("service_config", {}),
            "replicas": _pick(raw, "replicas", "pods"),
        }
        raw_services = [service_payload]
    if not isinstance(raw_services, list):
        raise InputError("services must be a list")

    services: dict[str, dict[str, Any]] = {}
    all_replica_domains: list[str] = []
    warnings: list[str] = []
    for index, payload in enumerate(raw_services):
        if not isinstance(payload, dict):
            raise InputError(f"services[{index}] must be an object")
        service = _normalize_one_service(payload, defaults, nodes, declared_racks)
        service_id = service["service_id"]
        if service_id in services:
            raise InputError(f"duplicate service id {service_id!r}")
        services[service_id] = service
        all_replica_domains.extend(service["domains"])
        warnings.extend(service["warnings"])

    domains = sorted(
        set(declared_racks)
        | set(all_replica_domains)
        | {
            repl["domain"]
            for service in services.values()
            for repl in service["replicas"]
            if repl["domain"] is not None
        }
    )
    for service in services.values():
        if not service["domains"]:
            service["domains"] = list(domains)

    state = {
        "format_version": FORMAT_VERSION,
        "seed": raw.get("seed"),
        "nodes": dict(sorted(nodes.items())),
        "domains": domains,
        "services": dict(sorted(services.items())),
        "warnings": warnings,
    }
    return state


def clone_state(state: dict[str, Any]) -> dict[str, Any]:
    return copy.deepcopy(state)


def node_online(state: dict[str, Any], node_id: str | None) -> bool:
    if node_id is None:
        return True
    return bool(state.get("nodes", {}).get(str(node_id), {}).get("online", True))


def replica_available(state: dict[str, Any], replica: dict[str, Any]) -> bool:
    return bool(replica.get("ready", False)) and node_online(
        state, replica.get("node_id")
    )


def domain_capacity(service: dict[str, Any], domain: str) -> int | None:
    capacity = service["config"].get("max_pods_per_rack")
    if isinstance(capacity, dict):
        value = capacity.get(domain)
        return None if value is None else int(value)
    if isinstance(capacity, int):
        return capacity
    return None


def _balance(
    domains: list[str],
    counts: dict[str, int],
) -> dict[str, Any]:
    domain_count = len(domains)
    total = sum(counts.values()) if domain_count else 0
    if domain_count == 0:
        ideal = 0.0
        sum_abs_scaled = 0
        max_skew = 0
    else:
        ideal = round(total / domain_count, 6)
        sum_abs_scaled = sum(abs(counts.get(domain, 0) * domain_count - total) for domain in domains)
        max_skew = max(counts.get(domain, 0) for domain in domains) - min(
            counts.get(domain, 0) for domain in domains
        )
    return {
        "total_assignable": total,
        "domain_count": domain_count,
        "ideal_per_domain": ideal,
        "sum_absolute_deviation": (
            round(sum_abs_scaled / domain_count, 6) if domain_count else 0.0
        ),
        "sum_absolute_deviation_scaled": sum_abs_scaled,
        "scaled_denominator": domain_count,
        "max_skew": max_skew,
    }


def service_snapshot(
    state: dict[str, Any], service: dict[str, Any]
) -> dict[str, Any]:
    """Return one service's domain distribution and exact balance deviation."""

    domains = sorted(service["domains"])
    counts = {domain: 0 for domain in domains}
    available_counts = {domain: 0 for domain in domains}
    old_counts = {domain: 0 for domain in domains}
    new_counts = {domain: 0 for domain in domains}
    other_counts = {domain: 0 for domain in domains}
    unready_counts = {domain: 0 for domain in domains}
    offline_counts = {domain: 0 for domain in domains}

    unassignable: list[dict[str, Any]] = []
    for replica in service["replicas"]:
        domain = replica.get("domain")
        if domain is None:
            unassignable.append(
                {
                    "replica_id": replica["replica_id"],
                    "version": replica["version"],
                    "ready": bool(replica["ready"]),
                    "node_id": replica.get("node_id"),
                    "reason": MISSING_RACK_REASON,
                }
            )
            continue
        if domain not in counts:
            counts[domain] = 0
            available_counts[domain] = 0
            old_counts[domain] = 0
            new_counts[domain] = 0
            other_counts[domain] = 0
            unready_counts[domain] = 0
            offline_counts[domain] = 0
        counts[domain] += 1
        if replica_available(state, replica):
            available_counts[domain] += 1
        if replica["version"] == service["old_version"]:
            old_counts[domain] += 1
        elif replica["version"] == service["new_version"]:
            new_counts[domain] += 1
        else:
            other_counts[domain] += 1
        if not replica.get("ready", False):
            unready_counts[domain] += 1
        if not node_online(state, replica.get("node_id")):
            offline_counts[domain] += 1

    domains = sorted(counts)
    if not domains:
        domains = sorted(service["domains"])
    balance = _balance(domains, counts)
    target_denominator = balance["scaled_denominator"]
    target_total = balance["total_assignable"]
    domain_rows: list[dict[str, Any]] = []
    capacity_violations: list[dict[str, Any]] = []
    for domain in domains:
        count = counts.get(domain, 0)
        capacity = domain_capacity(service, domain)
        numerator = (
            count * target_denominator - target_total
            if target_denominator
            else 0
        )
        deviation = (
            round(numerator / target_denominator, 6) if target_denominator else 0.0
        )
        row = {
            "domain": domain,
            "rack": domain,
            "total": count,
            "available": available_counts.get(domain, 0),
            "old": old_counts.get(domain, 0),
            "new": new_counts.get(domain, 0),
            "other_version": other_counts.get(domain, 0),
            "unready": unready_counts.get(domain, 0),
            "node_offline": offline_counts.get(domain, 0),
            "capacity": capacity,
            "balance_numerator": numerator,
            "balance_denominator": target_denominator,
            "target_deviation": deviation,
            "over_capacity": capacity is not None and count > capacity,
        }
        domain_rows.append(row)
        if capacity is not None and count > capacity:
            capacity_violations.append(
                {
                    "domain": domain,
                    "total": count,
                    "capacity": capacity,
                    "excess": count - capacity,
                }
            )

    return {
        "service_id": service["service_id"],
        "old_version": service["old_version"],
        "new_version": service["new_version"],
        "replica_total": len(service["replicas"]),
        "assignable": target_total,
        "unassignable": sorted(unassignable, key=lambda item: item["replica_id"]),
        "unassignable_count": len(unassignable),
        "domains": domain_rows,
        "balance": balance,
        "capacity_violations": capacity_violations,
    }


def snapshot_state(state: dict[str, Any]) -> dict[str, Any]:
    """Return deterministic per-service topology snapshots for the whole state."""

    services = [
        service_snapshot(state, state["services"][service_id])
        for service_id in sorted(state["services"])
    ]
    return {
        "format_version": FORMAT_VERSION,
        "services": services,
        "summary": {
            "service_count": len(services),
            "replica_total": sum(item["replica_total"] for item in services),
            "assignable": sum(item["assignable"] for item in services),
            "unassignable": sum(item["unassignable_count"] for item in services),
            "capacity_violations": sum(
                len(item["capacity_violations"]) for item in services
            ),
        },
    }


def snapshot_for_service(state: dict[str, Any], service_id: str) -> dict[str, Any]:
    service = state["services"][service_id]
    return service_snapshot(state, service)

