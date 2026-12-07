"""Logical-time alignment, slot resolution, gaps, and task dependency graph."""

from __future__ import annotations

from collections import defaultdict, deque
from pathlib import Path
from typing import Any

from .common import (
    GateError,
    read_json,
    require_int,
    require_list,
    require_mapping,
    require_text,
    unique_preserving_order,
)


READY = "READY"
NOT_READY = "NOT_READY"
UNKNOWN = "UNKNOWN"

CONFIDENCE_ORDER = {"LOW": 0, "MEDIUM": 1, "HIGH": 2}

SLOT_UNOBSERVED = "UNOBSERVED"
SLOT_MISSING = "MISSING"
SLOT_COVERED_ONLY = "COVERED_ONLY"
SLOT_UPLOAD_INCOMPLETE = "UPLOAD_INCOMPLETE"
SLOT_CONFLICT = "CONFLICT"
SLOT_UPLOADED = "UPLOADED"

BLOCKING_SLOT_STATUSES = {
    SLOT_MISSING,
    SLOT_COVERED_ONLY,
    SLOT_UPLOAD_INCOMPLETE,
    SLOT_CONFLICT,
}
PROBE_GAP_SLOT_STATUSES = {
    SLOT_UNOBSERVED,
    SLOT_MISSING,
    SLOT_COVERED_ONLY,
}


def _load_doc(data_dir: Path, filename: str) -> dict[str, Any]:
    return require_mapping(read_json(data_dir / filename), filename)


def load_bundle(data_dir: str | Path = "data") -> dict[str, Any]:
    data_path = Path(data_dir)
    instruments_doc = _load_doc(data_path, "instruments.json")
    reservations_doc = _load_doc(data_path, "reservations.json")
    capabilities_doc = _load_doc(data_path, "capabilities.json")
    dependencies_doc = _load_doc(data_path, "dependencies.json")
    uploads_doc = _load_doc(data_path, "uploads.json")
    probes_doc = _load_doc(data_path, "probes.json")

    instruments = require_list(instruments_doc.get("instruments"), "instruments")
    reservations = require_list(
        reservations_doc.get("reservations"), "reservations"
    )
    relations = require_list(capabilities_doc.get("relations"), "relations")
    requirements = require_list(
        dependencies_doc.get("requirements"), "requirements"
    )
    task_edges_raw = require_list(
        dependencies_doc.get("task_edges", []), "task_edges"
    )
    uploads = require_list(uploads_doc.get("uploads"), "uploads")
    probes = require_list(probes_doc.get("probe_records"), "probe_records")

    step = require_int(instruments_doc.get("logic_step_ms"), "logic_step_ms")
    if step <= 0:
        raise GateError("logic_step_ms must be positive")
    near_admission_ms = require_int(
        capabilities_doc.get("near_admission_ms", 0), "near_admission_ms"
    )
    gate_inference = require_mapping(
        capabilities_doc.get("gate_inference", {}), "gate_inference"
    )
    min_confidence = gate_inference.get("min_confidence", "HIGH")
    if min_confidence not in CONFIDENCE_ORDER:
        raise GateError("gate_inference.min_confidence must be LOW, MEDIUM, or HIGH")

    instrument_by_id: dict[str, dict[str, Any]] = {}
    endpoint_by_id: dict[str, dict[str, Any]] = {}
    for raw in instruments:
        instrument = require_mapping(raw, "instrument")
        instrument_id = require_text(instrument.get("instrument_id"), "instrument_id")
        if instrument_id in instrument_by_id:
            raise GateError(f"Duplicate instrument {instrument_id}")
        endpoints = require_list(instrument.get("endpoints"), f"{instrument_id}.endpoints")
        normalized_endpoints = []
        for raw_endpoint in endpoints:
            endpoint = require_mapping(raw_endpoint, "endpoint")
            endpoint_id = require_text(endpoint.get("endpoint_id"), "endpoint_id")
            if endpoint_id in endpoint_by_id:
                raise GateError(f"Duplicate endpoint {endpoint_id}")
            endpoint_item = dict(endpoint)
            endpoint_item["instrument_id"] = instrument_id
            endpoint_by_id[endpoint_id] = endpoint_item
            normalized_endpoints.append(endpoint_item)
        instrument_item = dict(instrument)
        instrument_item["endpoints"] = normalized_endpoints
        instrument_by_id[instrument_id] = instrument_item

    reservations_by_task: dict[str, dict[str, Any]] = {}
    task_order: list[str] = []
    for raw in reservations:
        task = require_mapping(raw, "reservation")
        task_id = require_text(task.get("task_id"), "task_id")
        if task_id in reservations_by_task:
            raise GateError(f"Duplicate task {task_id}")
        instrument_id = require_text(task.get("instrument_id"), "instrument_id")
        if instrument_id not in instrument_by_id:
            raise GateError(f"{task_id} references unknown instrument {instrument_id}")
        admission = require_int(task.get("admission_ms"), f"{task_id}.admission_ms")
        window_start = require_int(
            task.get("window_start_ms"), f"{task_id}.window_start_ms"
        )
        window_end = require_int(task.get("window_end_ms"), f"{task_id}.window_end_ms")
        gate_wait = require_int(task.get("gate_wait_ms"), f"{task_id}.gate_wait_ms")
        if window_start > window_end:
            raise GateError(f"{task_id}: window_start_ms exceeds window_end_ms")
        if gate_wait < 0:
            raise GateError(f"{task_id}: gate_wait_ms must be non-negative")
        item = dict(task)
        item["deadline_ms"] = admission + gate_wait
        reservations_by_task[task_id] = item
        task_order.append(task_id)

    requirements_by_task: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for raw in requirements:
        requirement = require_mapping(raw, "requirement")
        task_id = require_text(requirement.get("task_id"), "requirement.task_id")
        if task_id not in reservations_by_task:
            raise GateError(f"Requirement references unknown task {task_id}")
        endpoint_id = require_text(
            requirement.get("endpoint_id"), "requirement.endpoint_id"
        )
        endpoint = endpoint_by_id.get(endpoint_id)
        if endpoint is None:
            raise GateError(f"Requirement references unknown endpoint {endpoint_id}")
        if endpoint["instrument_id"] != reservations_by_task[task_id]["instrument_id"]:
            raise GateError(
                f"{task_id} requires endpoint {endpoint_id} from another instrument"
            )
        item = dict(requirement)
        item.setdefault("dep_id", f"DEP-{task_id}-{endpoint_id}")
        item["kind"] = item.get("kind", "upload_complete")
        item["required"] = bool(item.get("required", True))
        requirements_by_task[task_id].append(item)

    edges: list[dict[str, Any]] = []
    for raw in task_edges_raw:
        edge = require_mapping(raw, "task_edge")
        task_id = require_text(edge.get("task_id"), "task_edge.task_id")
        depends_on = require_text(
            edge.get("depends_on_task_id"), "task_edge.depends_on_task_id"
        )
        if task_id not in reservations_by_task:
            raise GateError(f"Task edge references unknown task {task_id}")
        if depends_on not in reservations_by_task:
            raise GateError(f"Task edge references unknown task {depends_on}")
        item = dict(edge)
        item.setdefault("dep_id", f"DEP-{task_id}-TASK-{depends_on}")
        item["required"] = bool(item.get("required", True))
        edges.append(item)

    relations_by_target: dict[str, list[dict[str, Any]]] = defaultdict(list)
    normalized_relations = []
    for raw in relations:
        relation = require_mapping(raw, "relation")
        relation_id = require_text(relation.get("relation_id"), "relation.relation_id")
        instrument_id = require_text(
            relation.get("instrument_id"), "relation.instrument_id"
        )
        source = require_text(
            relation.get("source_endpoint_id"), "relation.source_endpoint_id"
        )
        target = require_text(
            relation.get("target_endpoint_id"), "relation.target_endpoint_id"
        )
        for endpoint_id in (source, target):
            endpoint = endpoint_by_id.get(endpoint_id)
            if endpoint is None:
                raise GateError(f"Relation references unknown endpoint {endpoint_id}")
            if endpoint["instrument_id"] != instrument_id:
                raise GateError(
                    f"Relation {relation_id} crosses instruments via {endpoint_id}"
                )
        if relation.get("type", "adjacent_endpoint") != "adjacent_endpoint":
            raise GateError(f"Unsupported relation type in {relation_id}")
        item = dict(relation)
        item["type"] = "adjacent_endpoint"
        item["max_offset_ms"] = require_int(
            item.get("max_offset_ms", 0), f"{relation_id}.max_offset_ms"
        )
        if item["max_offset_ms"] < 0:
            raise GateError(f"{relation_id}.max_offset_ms must be non-negative")
        item["supported_confidence"] = item.get("supported_confidence", "HIGH")
        item["fallback_confidence"] = item.get("fallback_confidence", "LOW")
        if item["supported_confidence"] not in CONFIDENCE_ORDER:
            raise GateError(f"Invalid confidence in {relation_id}")
        if item["fallback_confidence"] not in CONFIDENCE_ORDER:
            raise GateError(f"Invalid confidence in {relation_id}")
        normalized_relations.append(item)
        relations_by_target[target].append(item)

    uploads_by_endpoint_tick: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    normalized_uploads = []
    for raw in uploads:
        upload = require_mapping(raw, "upload")
        endpoint_id = require_text(upload.get("endpoint_id"), "upload.endpoint_id")
        if endpoint_id not in endpoint_by_id:
            raise GateError(f"Upload references unknown endpoint {endpoint_id}")
        item = dict(upload)
        item["logical_ms"] = require_int(item.get("logical_ms"), "upload.logical_ms")
        item["client_ms"] = require_int(item.get("client_ms"), "upload.client_ms")
        item["status"] = item.get("status", "complete")
        normalized_uploads.append(item)
        uploads_by_endpoint_tick[(endpoint_id, item["logical_ms"])].append(item)

    probes_by_endpoint_tick: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    normalized_probes = []
    for raw in probes:
        probe = require_mapping(raw, "probe")
        record_id = require_text(probe.get("record_id"), "probe.record_id")
        endpoint_id = require_text(probe.get("endpoint_id"), "probe.endpoint_id")
        if endpoint_id not in endpoint_by_id:
            raise GateError(f"Probe references unknown endpoint {endpoint_id}")
        status = probe.get("status")
        if status not in {"uploaded", "missing"}:
            raise GateError(f"Probe {record_id} has unsupported status {status!r}")
        item = dict(probe)
        item["record_id"] = record_id
        item["logical_ms"] = require_int(item.get("logical_ms"), "probe.logical_ms")
        item["client_ms"] = require_int(item.get("client_ms"), "probe.client_ms")
        normalized_probes.append(item)
        probes_by_endpoint_tick[(endpoint_id, item["logical_ms"])].append(item)

    bundle = {
        "data_dir": str(data_path),
        "instruments_doc": instruments_doc,
        "reservations_doc": reservations_doc,
        "capabilities_doc": capabilities_doc,
        "dependencies_doc": dependencies_doc,
        "uploads_doc": uploads_doc,
        "probes_doc": probes_doc,
        "logic_step_ms": step,
        "base_epoch_ms": require_int(
            instruments_doc.get("base_epoch_ms", 0), "base_epoch_ms"
        ),
        "near_admission_ms": near_admission_ms,
        "gate_min_confidence": min_confidence,
        "instruments": instruments,
        "instrument_by_id": instrument_by_id,
        "endpoint_by_id": endpoint_by_id,
        "reservations": reservations,
        "reservations_by_task": reservations_by_task,
        "task_order": task_order,
        "requirements_by_task": dict(requirements_by_task),
        "edges": edges,
        "relations": normalized_relations,
        "relations_by_target": dict(relations_by_target),
        "uploads": normalized_uploads,
        "uploads_by_endpoint_tick": dict(uploads_by_endpoint_tick),
        "probes": normalized_probes,
        "probes_by_endpoint_tick": dict(probes_by_endpoint_tick),
    }
    bundle["graph"] = build_task_graph(bundle)
    return bundle


def build_task_graph(bundle: dict[str, Any]) -> dict[str, Any]:
    task_ids = list(bundle["task_order"])
    adjacency: dict[str, list[str]] = {task_id: [] for task_id in task_ids}
    dependents: dict[str, list[str]] = {task_id: [] for task_id in task_ids}
    indegree = {task_id: 0 for task_id in task_ids}
    incoming_edges: dict[str, list[dict[str, Any]]] = {
        task_id: [] for task_id in task_ids
    }
    for edge in bundle["edges"]:
        task_id = edge["task_id"]
        dependency_task = edge["depends_on_task_id"]
        if dependency_task not in adjacency[task_id]:
            adjacency[task_id].append(dependency_task)
            indegree[task_id] += 1
            dependents[dependency_task].append(task_id)
        incoming_edges[task_id].append(edge)

    queue = deque(
        task_id for task_id in task_ids if indegree[task_id] == 0
    )
    topological: list[str] = []
    while queue:
        task_id = queue.popleft()
        topological.append(task_id)
        for dependent_task in dependents[task_id]:
            indegree[dependent_task] -= 1
            if indegree[dependent_task] == 0:
                queue.append(dependent_task)

    cyclic = [task_id for task_id in task_ids if task_id not in topological]
    nodes = []
    for task_id in task_ids:
        task = bundle["reservations_by_task"][task_id]
        requirement_ids = [
            requirement["dep_id"]
            for requirement in bundle["requirements_by_task"].get(task_id, [])
        ]
        edge_ids = [edge["dep_id"] for edge in incoming_edges[task_id]]
        nodes.append(
            {
                "task_id": task_id,
                "instrument_id": task["instrument_id"],
                "endpoint_dependencies": requirement_ids,
                "task_dependencies": [
                    edge["depends_on_task_id"] for edge in incoming_edges[task_id]
                ],
            }
        )
    edges = [
        {
            "dep_id": edge["dep_id"],
            "task_id": edge["task_id"],
            "depends_on_task_id": edge["depends_on_task_id"],
            "required": edge["required"],
        }
        for edge in bundle["edges"]
    ]
    return {
        "nodes": nodes,
        "edges": edges,
        "topological_order": topological,
        "cyclic_tasks": cyclic,
        "is_acyclic": not cyclic,
    }


def evaluation_horizon_ms(task: dict[str, Any], evaluation_ms: int) -> int:
    if evaluation_ms < task["window_start_ms"]:
        return task["window_start_ms"] - 1
    return min(evaluation_ms, task["window_end_ms"])


def expected_ticks(
    bundle: dict[str, Any], task: dict[str, Any], evaluation_ms: int
) -> list[int]:
    horizon = evaluation_horizon_ms(task, evaluation_ms)
    if horizon < task["window_start_ms"]:
        return []
    step = bundle["logic_step_ms"]
    return list(range(task["window_start_ms"], horizon + 1, step))


def _record_tuple(record: dict[str, Any]) -> tuple[int, str]:
    return (record["client_ms"], record["record_id"])


def _latest_upload(
    bundle: dict[str, Any],
    endpoint_id: str,
    logical_ms: int,
    evaluation_ms: int,
    preferred_file_id: str | None,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    candidates = [
        upload
        for upload in bundle["uploads_by_endpoint_tick"].get(
            (endpoint_id, logical_ms), []
        )
        if upload["client_ms"] <= evaluation_ms
    ]
    if not candidates:
        return None, []
    matching = [
        upload
        for upload in candidates
        if preferred_file_id is not None
        and upload.get("upload_id") == preferred_file_id
    ]
    pool = matching or candidates
    pool = sorted(
        pool,
        key=lambda upload: (
            upload["client_ms"],
            upload.get("upload_id", ""),
        ),
    )
    return pool[-1], pool[:-1]


def resolve_slot(
    bundle: dict[str, Any],
    endpoint_id: str,
    logical_ms: int,
    evaluation_ms: int,
) -> dict[str, Any]:
    candidates = [
        record
        for record in bundle["probes_by_endpoint_tick"].get(
            (endpoint_id, logical_ms), []
        )
        if record["client_ms"] <= evaluation_ms
    ]
    if not candidates:
        upload, overlooked = _latest_upload(
            bundle, endpoint_id, logical_ms, evaluation_ms, None
        )
        return {
            "logical_ms": logical_ms,
            "status": SLOT_UNOBSERVED,
            "winner_record_id": None,
            "winner_client_ms": None,
            "winner_status": None,
            "covered_record_ids": [],
            "upload_id": upload.get("upload_id") if upload else None,
            "overlooked_upload_ids": [item.get("upload_id") for item in overlooked],
        }

    candidates.sort(key=_record_tuple)
    winner = candidates[-1]
    covered = candidates[:-1]
    if winner["status"] == "missing":
        covered_uploaded = [
            record for record in covered if record["status"] == "uploaded"
        ]
        status = SLOT_COVERED_ONLY if covered_uploaded else SLOT_MISSING
        upload = None
        if covered_uploaded:
            upload, _ = _latest_upload(
                bundle,
                endpoint_id,
                logical_ms,
                evaluation_ms,
                covered_uploaded[-1].get("file_id"),
            )
        return {
            "logical_ms": logical_ms,
            "status": status,
            "winner_record_id": winner["record_id"],
            "winner_client_ms": winner["client_ms"],
            "winner_status": winner["status"],
            "covered_record_ids": [record["record_id"] for record in covered],
            "covered_records": [
                {
                    "record_id": record["record_id"],
                    "client_ms": record["client_ms"],
                    "status": record["status"],
                    "file_id": record.get("file_id"),
                }
                for record in covered
            ],
            "upload_id": upload.get("upload_id") if upload else None,
            "overlooked_upload_ids": [],
        }

    upload, overlooked_uploads = _latest_upload(
        bundle,
        endpoint_id,
        logical_ms,
        evaluation_ms,
        winner.get("file_id"),
    )
    covered_upload_conflicts = [
        record
        for record in covered
        if record["status"] == "uploaded"
        and record.get("file_id")
        and record.get("file_id") != winner.get("file_id")
    ]
    if upload is None:
        status = SLOT_UPLOAD_INCOMPLETE
    elif upload.get("status", "complete") != "complete":
        status = SLOT_UPLOAD_INCOMPLETE
    elif covered_upload_conflicts:
        status = SLOT_CONFLICT
    else:
        status = SLOT_UPLOADED
    return {
        "logical_ms": logical_ms,
        "status": status,
        "winner_record_id": winner["record_id"],
        "winner_client_ms": winner["client_ms"],
        "winner_status": winner["status"],
        "covered_record_ids": [record["record_id"] for record in covered],
        "covered_records": [
            {
                "record_id": record["record_id"],
                "client_ms": record["client_ms"],
                "status": record["status"],
                "file_id": record.get("file_id"),
            }
            for record in covered
        ],
        "upload_id": upload.get("upload_id") if upload else None,
        "overlooked_upload_ids": [
            item.get("upload_id") for item in overlooked_uploads
        ],
    }


def _merge_slot_gaps(
    slots: list[dict[str, Any]],
    step: int,
    instrument_id: str,
    endpoint_id: str,
) -> list[dict[str, Any]]:
    groups: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    for slot in slots:
        if slot["status"] in PROBE_GAP_SLOT_STATUSES:
            if current and slot["logical_ms"] != current[-1]["logical_ms"] + step:
                groups.append(current)
                current = []
            current.append(slot)
        else:
            if current:
                groups.append(current)
                current = []
    if current:
        groups.append(current)
    intervals = []
    for group in groups:
        statuses = {slot["status"] for slot in group}
        if statuses == {SLOT_UNOBSERVED}:
            kind = "NO_OBSERVATION"
        elif statuses <= {SLOT_MISSING}:
            kind = "MISSING_MARKER"
        else:
            kind = "PROBE_GAP"
        start = group[0]["logical_ms"]
        end_exclusive = group[-1]["logical_ms"] + step
        intervals.append(
            {
                "instrument_id": instrument_id,
                "endpoint_id": endpoint_id,
                "start_logical_ms": start,
                "end_logical_ms_exclusive": end_exclusive,
                "duration_ms": end_exclusive - start,
                "kind": kind,
                "slot_statuses": sorted(statuses),
            }
        )
    return intervals


def analyze_endpoint_dependency(
    bundle: dict[str, Any],
    task: dict[str, Any],
    requirement: dict[str, Any],
    evaluation_ms: int,
) -> dict[str, Any]:
    endpoint_id = requirement["endpoint_id"]
    endpoint = bundle["endpoint_by_id"][endpoint_id]
    ticks = expected_ticks(bundle, task, evaluation_ms)
    slots = [
        resolve_slot(bundle, endpoint_id, logical_ms, evaluation_ms)
        for logical_ms in ticks
    ]
    blockers = [
        slot for slot in slots if slot["status"] in BLOCKING_SLOT_STATUSES
    ]
    unobserved = [
        slot for slot in slots if slot["status"] == SLOT_UNOBSERVED
    ]
    uploaded = [
        slot for slot in slots if slot["status"] == SLOT_UPLOADED
    ]
    if not ticks:
        observed_status = UNKNOWN
    elif blockers:
        observed_status = NOT_READY
    elif unobserved:
        observed_status = UNKNOWN
    elif len(uploaded) == len(ticks):
        observed_status = READY
    else:
        observed_status = UNKNOWN

    missing_intervals = _merge_slot_gaps(
        slots,
        bundle["logic_step_ms"],
        endpoint["instrument_id"],
        endpoint_id,
    )
    covered_records = []
    for slot in slots:
        for record in slot.get("covered_records", []):
            item = dict(record)
            item["logical_ms"] = slot["logical_ms"]
            item["winner_record_id"] = slot["winner_record_id"]
            covered_records.append(item)

    winner_ids = [
        slot["winner_record_id"]
        for slot in slots
        if slot["winner_record_id"] is not None
    ]
    upload_ids = [
        slot["upload_id"]
        for slot in slots
        if slot["upload_id"] is not None
    ]
    source_summary = {
        "kind": "UPLOAD_PROBE_RECORDS",
        "endpoint_id": endpoint_id,
        "instrument_id": endpoint["instrument_id"],
        "expected_tick_count": len(ticks),
        "visible_winner_record_count": len(winner_ids),
        "visible_winner_record_ids": unique_preserving_order(winner_ids),
        "visible_upload_count": len(upload_ids),
        "visible_upload_ids": unique_preserving_order(upload_ids),
        "covered_record_count": len(covered_records),
        "covered_records": covered_records,
        "slot_status_counts": {
            status: sum(1 for slot in slots if slot["status"] == status)
            for status in sorted({slot["status"] for slot in slots})
        },
        "evaluation_ms": evaluation_ms,
        "horizon_ms": evaluation_horizon_ms(task, evaluation_ms),
    }
    return {
        "dep_id": requirement["dep_id"],
        "dep_kind": "ENDPOINT_UPLOAD_COMPLETE",
        "required": requirement["required"],
        "endpoint_id": endpoint_id,
        "instrument_id": endpoint["instrument_id"],
        "observed_status": observed_status,
        "effective_status": observed_status,
        "confidence": "HIGH" if observed_status in {READY, NOT_READY} else "LOW",
        "observation_source": source_summary,
        "inference": None,
        "missing_intervals": missing_intervals,
        "slots": slots,
    }


def endpoint_task_ranges(bundle: dict[str, Any]) -> dict[str, tuple[int, int]]:
    ranges: dict[str, tuple[int, int]] = {}
    for task in bundle["reservations"]:
        instrument = bundle["instrument_by_id"][task["instrument_id"]]
        for endpoint in instrument["endpoints"]:
            endpoint_id = endpoint["endpoint_id"]
            if endpoint_id not in ranges:
                ranges[endpoint_id] = (
                    task["window_start_ms"],
                    task["window_end_ms"],
                )
            else:
                old_start, old_end = ranges[endpoint_id]
                ranges[endpoint_id] = (
                    min(old_start, task["window_start_ms"]),
                    max(old_end, task["window_end_ms"]),
                )
    return ranges


def endpoint_task_ticks(bundle: dict[str, Any]) -> dict[str, list[int]]:
    """Return the union of task-window logical ticks for each endpoint.

    Using a union avoids inventing blindspots in gaps between two disjoint
    reservations for the same instrument.
    """
    step = bundle["logic_step_ms"]
    ticks_by_endpoint: dict[str, set[int]] = defaultdict(set)
    for task in bundle["reservations"]:
        instrument = bundle["instrument_by_id"][task["instrument_id"]]
        for endpoint in instrument["endpoints"]:
            endpoint_id = endpoint["endpoint_id"]
            ticks_by_endpoint[endpoint_id].update(
                range(task["window_start_ms"], task["window_end_ms"] + 1, step)
            )
    return {
        endpoint_id: sorted(ticks)
        for endpoint_id, ticks in ticks_by_endpoint.items()
    }


def all_probe_missing_intervals(
    bundle: dict[str, Any],
    evaluation_ms: int | None = None,
) -> list[dict[str, Any]]:
    ticks_by_endpoint = endpoint_task_ticks(bundle)
    if evaluation_ms is None:
        evaluation_ms = max(
            [task["window_end_ms"] for task in bundle["reservations"]],
            default=bundle["base_epoch_ms"],
        )
        # Include records whose client timestamp is later than the logical window;
        # the blindspot view describes the complete generated dataset.
        evaluation_ms = max(
            evaluation_ms,
            max(
                [record["client_ms"] for record in bundle["probes"]],
                default=evaluation_ms,
            ),
        )
    intervals: list[dict[str, Any]] = []
    step = bundle["logic_step_ms"]
    for endpoint_id in sorted(ticks_by_endpoint):
        ticks = ticks_by_endpoint[endpoint_id]
        slots = [
            resolve_slot(bundle, endpoint_id, logical_ms, evaluation_ms)
            for logical_ms in ticks
        ]
        intervals.extend(
            _merge_slot_gaps(
                slots,
                step,
                bundle["endpoint_by_id"][endpoint_id]["instrument_id"],
                endpoint_id,
            )
        )
    return intervals


def affected_tasks_for_endpoint(
    bundle: dict[str, Any], endpoint_id: str, include_downstream: bool = False
) -> list[str]:
    direct = [
        task_id
        for task_id in bundle["task_order"]
        if any(
            requirement["endpoint_id"] == endpoint_id
            for requirement in bundle["requirements_by_task"].get(task_id, [])
        )
    ]
    if not include_downstream:
        return direct
    reverse: dict[str, list[str]] = defaultdict(list)
    for edge in bundle["edges"]:
        reverse[edge["depends_on_task_id"]].append(edge["task_id"])
    result = list(direct)
    queue = deque(direct)
    seen = set(direct)
    while queue:
        task_id = queue.popleft()
        for downstream in reverse.get(task_id, []):
            if downstream not in seen:
                seen.add(downstream)
                result.append(downstream)
                queue.append(downstream)
    return result


def gap_crosses_admission(gap: dict[str, Any], task: dict[str, Any]) -> bool:
    return (
        gap["start_logical_ms"] <= task["admission_ms"]
        < gap["end_logical_ms_exclusive"]
    )
