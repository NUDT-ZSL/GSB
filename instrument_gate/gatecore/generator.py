"""Deterministic sample and truth generation.

The generator deliberately uses no wall clock, timezone, UUID, or hash-randomised
values.  Re-running with the same seed, preset, and injections produces the same
bytes for all sample and truth files.
"""

from __future__ import annotations

import copy
import hashlib
import random
import re
from pathlib import Path
from typing import Any

from .common import (
    SCHEMA_VERSION,
    GateError,
    canonical_json,
    require_int,
    require_list,
    require_mapping,
    require_text,
    sha256_file,
    write_json,
)


PRESETS = (
    "mixed",
    "full_missing",
    "full_missing_markers",
    "deadline_boundary",
    "cross_admission",
    "neighbor_inference",
    "duplicates",
)

SAMPLE_FILES = (
    "instruments.json",
    "reservations.json",
    "capabilities.json",
    "dependencies.json",
    "uploads.json",
    "probes.json",
)


def _endpoint(instrument_id: str, role: str) -> str:
    return f"{instrument_id}:{role}"


def _instrument(
    instrument_id: str,
    display_name: str,
    roles: list[tuple[str, str]],
) -> dict[str, Any]:
    endpoints = []
    for order, (role, endpoint_name) in enumerate(roles, start=1):
        endpoints.append(
            {
                "endpoint_id": _endpoint(instrument_id, role),
                "role": role,
                "name": endpoint_name,
                "order": order,
            }
        )
    return {
        "instrument_id": instrument_id,
        "display_name": display_name,
        "endpoints": endpoints,
    }


def _reservation(
    task_id: str,
    instrument_id: str,
    admission_ms: int,
    window_start_ms: int,
    window_end_ms: int,
    gate_wait_ms: int,
) -> dict[str, Any]:
    if window_start_ms > window_end_ms:
        raise GateError(f"{task_id}: window_start_ms must not exceed window_end_ms")
    return {
        "task_id": task_id,
        "instrument_id": instrument_id,
        "admission_ms": admission_ms,
        "window_start_ms": window_start_ms,
        "window_end_ms": window_end_ms,
        "gate_wait_ms": gate_wait_ms,
    }


def _requirement(task_id: str, dep_id: str, endpoint_id: str) -> dict[str, Any]:
    return {
        "task_id": task_id,
        "dep_id": dep_id,
        "endpoint_id": endpoint_id,
        "kind": "upload_complete",
        "required": True,
    }


def _edge(
    task_id: str,
    depends_on_task_id: str,
    dep_id: str,
    required: bool = True,
) -> dict[str, Any]:
    return {
        "task_id": task_id,
        "dep_id": dep_id,
        "depends_on_task_id": depends_on_task_id,
        "required": required,
    }


def _relation(
    relation_id: str,
    instrument_id: str,
    source_endpoint_id: str,
    target_endpoint_id: str,
    max_offset_ms: int = 0,
) -> dict[str, Any]:
    return {
        "relation_id": relation_id,
        "instrument_id": instrument_id,
        "type": "adjacent_endpoint",
        "source_endpoint_id": source_endpoint_id,
        "target_endpoint_id": target_endpoint_id,
        "max_offset_ms": max_offset_ms,
        "supported_confidence": "HIGH",
        "fallback_confidence": "LOW",
    }


def _scenario_base(seed: int, preset: str) -> dict[str, Any]:
    rng = random.Random(seed)
    base: dict[str, Any] = {
        "preset": preset,
        "logic_step_ms": 1000,
        "base_epoch_ms": 0,
        "near_admission_ms": 2000,
        "instruments": [],
        "reservations": [],
        "requirements": [],
        "task_edges": [],
        "relations": [],
        "missing_segments": [],
        "duplicates": [],
        "clock_skews": [],
        "client_overrides": {},
        "expected_gate": {},
        "seed_order": rng.random(),
    }
    return base


def _mixed(seed: int) -> dict[str, Any]:
    scenario = _scenario_base(seed, "mixed")
    scenario["instruments"] = [
        _instrument(
            "INS-A",
            "光谱仪 A",
            [("PRIMARY", "主上传探针"), ("AUX", "辅助上传探针"), ("ARCHIVE", "归档上传探针")],
        ),
        _instrument(
            "INS-B",
            "质谱仪 B",
            [("PRIMARY", "主上传探针"), ("AUX", "辅助上传探针"), ("BACKUP", "备份上传探针")],
        ),
        _instrument(
            "INS-C",
            "成像仪 C",
            [("PRIMARY", "主上传探针"), ("REPLICA", "副本上传探针")],
        ),
    ]
    scenario["reservations"] = [
        _reservation("TASK-A1", "INS-A", 12000, 8000, 26000, 4000),
        _reservation("TASK-A2", "INS-A", 20000, 18000, 32000, 2500),
        _reservation("TASK-B1", "INS-B", 15000, 10000, 28000, 3000),
        _reservation("TASK-C1", "INS-C", 18000, 14000, 30000, 2000),
    ]
    scenario["requirements"] = [
        _requirement("TASK-A1", "DEP-A1-PRIMARY", _endpoint("INS-A", "PRIMARY")),
        _requirement("TASK-A1", "DEP-A1-AUX", _endpoint("INS-A", "AUX")),
        _requirement("TASK-A2", "DEP-A2-ARCHIVE", _endpoint("INS-A", "ARCHIVE")),
        _requirement("TASK-B1", "DEP-B1-PRIMARY", _endpoint("INS-B", "PRIMARY")),
        _requirement("TASK-C1", "DEP-C1-PRIMARY", _endpoint("INS-C", "PRIMARY")),
    ]
    scenario["task_edges"] = [
        _edge("TASK-A2", "TASK-A1", "DEP-A2-TASK-A1", required=True)
    ]
    scenario["relations"] = [
        _relation("REL-A-AUX-TO-PRIMARY", "INS-A", _endpoint("INS-A", "AUX"), _endpoint("INS-A", "PRIMARY")),
        _relation("REL-A-PRIMARY-TO-AUX", "INS-A", _endpoint("INS-A", "PRIMARY"), _endpoint("INS-A", "AUX")),
        _relation("REL-B-AUX-TO-PRIMARY", "INS-B", _endpoint("INS-B", "AUX"), _endpoint("INS-B", "PRIMARY")),
        _relation("REL-B-PRIMARY-TO-AUX", "INS-B", _endpoint("INS-B", "PRIMARY"), _endpoint("INS-B", "AUX")),
    ]
    scenario["missing_segments"] = [
        {
            "segment_id": "MIX-A-PRIMARY-NO-RECORD",
            "endpoint_id": _endpoint("INS-A", "PRIMARY"),
            "start_ms": 10500,
            "end_ms_exclusive": 13500,
            "kind": "no_records",
            "uploads_complete": True,
        },
        {
            "segment_id": "MIX-B-PRIMARY-MISSING-MARKER",
            "endpoint_id": _endpoint("INS-B", "PRIMARY"),
            "start_ms": 14000,
            "end_ms_exclusive": 16500,
            "kind": "missing_markers",
            "uploads_complete": False,
        },
        {
            "segment_id": "MIX-B-AUX-NO-RECORD",
            "endpoint_id": _endpoint("INS-B", "AUX"),
            "start_ms": 14000,
            "end_ms_exclusive": 16500,
            "kind": "no_records",
            "uploads_complete": False,
        },
        {
            "segment_id": "MIX-C-PRIMARY-NO-RECORD",
            "endpoint_id": _endpoint("INS-C", "PRIMARY"),
            "start_ms": 17000,
            "end_ms_exclusive": 21000,
            "kind": "no_records",
            "uploads_complete": False,
        },
    ]
    scenario["duplicates"] = [
        {
            "endpoint_id": _endpoint("INS-B", "AUX"),
            "logical_ms": 20000,
            "winner_status": "uploaded",
            "winner_delay_ms": 900,
            "covered_status": "missing",
            "covered_delay_ms": 400,
        },
        {
            "endpoint_id": _endpoint("INS-C", "REPLICA"),
            "logical_ms": 22000,
            "winner_status": "uploaded",
            "winner_delay_ms": 850,
            "covered_status": "missing",
            "covered_delay_ms": 250,
        },
    ]
    scenario["clock_skews"] = [
        {
            "endpoint_id": _endpoint("INS-A", "PRIMARY"),
            "start_ms": 16000,
            "end_ms_exclusive": 18000,
            "offset_ms": 1400,
        }
    ]
    scenario["expected_gate"] = {
        "TASK-A1": {"result": "ALLOWED", "reason_code": "READY", "may_use_inference": True},
        "TASK-A2": {"result": "ALLOWED", "reason_code": "READY"},
        "TASK-B1": {"result": "BLOCKED", "reason_code": "DEPENDENCY_NOT_READY"},
        "TASK-C1": {"result": "BLOCKED", "reason_code": "INSUFFICIENT_EVIDENCE"},
    }
    return scenario


def _simple(
    seed: int,
    preset: str,
    instrument_id: str,
    roles: list[tuple[str, str]],
    reservations: list[dict[str, Any]],
    requirements: list[dict[str, Any]],
    missing_segments: list[dict[str, Any]],
    expected_gate: dict[str, Any],
    relations: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    scenario = _scenario_base(seed, preset)
    scenario["instruments"] = [_instrument(instrument_id, f"仪器 {instrument_id}", roles)]
    scenario["reservations"] = reservations
    scenario["requirements"] = requirements
    scenario["missing_segments"] = missing_segments
    scenario["relations"] = relations or []
    scenario["expected_gate"] = expected_gate
    return scenario


def _full_missing(seed: int) -> dict[str, Any]:
    endpoint = _endpoint("INS-FM", "PRIMARY")
    return _simple(
        seed,
        "full_missing",
        "INS-FM",
        [("PRIMARY", "主上传探针"), ("AUX", "辅助上传探针")],
        [_reservation("TASK-FM", "INS-FM", 10000, 8000, 12000, 2000)],
        [_requirement("TASK-FM", "DEP-FM-PRIMARY", endpoint)],
        [
            {
                "segment_id": "FULL-MISSING-PRIMARY",
                "endpoint_id": endpoint,
                "start_ms": 8000,
                "end_ms_exclusive": 13000,
                "kind": "no_records",
                "uploads_complete": False,
            },
            {
                "segment_id": "FULL-MISSING-AUX",
                "endpoint_id": _endpoint("INS-FM", "AUX"),
                "start_ms": 8000,
                "end_ms_exclusive": 13000,
                "kind": "no_records",
                "uploads_complete": False,
            },
        ],
        {"TASK-FM": {"result": "BLOCKED", "reason_code": "INSUFFICIENT_EVIDENCE", "decided_at_ms": 12000}},
        [
            _relation(
                "REL-FM-AUX-TO-PRIMARY",
                "INS-FM",
                _endpoint("INS-FM", "AUX"),
                endpoint,
            )
        ],
    )


def _full_missing_markers(seed: int) -> dict[str, Any]:
    endpoint = _endpoint("INS-FMM", "PRIMARY")
    return _simple(
        seed,
        "full_missing_markers",
        "INS-FMM",
        [("PRIMARY", "主上传探针"), ("AUX", "辅助上传探针")],
        [_reservation("TASK-FMM", "INS-FMM", 10000, 8000, 12000, 2000)],
        [_requirement("TASK-FMM", "DEP-FMM-PRIMARY", endpoint)],
        [
            {
                "segment_id": "FULL-MARKER-PRIMARY",
                "endpoint_id": endpoint,
                "start_ms": 8000,
                "end_ms_exclusive": 13000,
                "kind": "missing_markers",
                "uploads_complete": False,
            },
            {
                "segment_id": "FULL-MARKER-AUX",
                "endpoint_id": _endpoint("INS-FMM", "AUX"),
                "start_ms": 8000,
                "end_ms_exclusive": 13000,
                "kind": "missing_markers",
                "uploads_complete": False,
            },
        ],
        {"TASK-FMM": {"result": "BLOCKED", "reason_code": "DEPENDENCY_NOT_READY", "decided_at_ms": 12000}},
        [
            _relation(
                "REL-FMM-AUX-TO-PRIMARY",
                "INS-FMM",
                _endpoint("INS-FMM", "AUX"),
                endpoint,
            )
        ],
    )


def _deadline_boundary(seed: int) -> dict[str, Any]:
    scenario = _simple(
        seed,
        "deadline_boundary",
        "INS-DL",
        [
            ("READY", "边界就绪探针"),
            ("BLOCK", "边界阻塞探针"),
            ("ZERO", "零等待探针"),
        ],
        [
            _reservation("TASK-DL-READY", "INS-DL", 10000, 10000, 16000, 3000),
            _reservation("TASK-DL-BLOCK", "INS-DL", 20000, 20000, 23000, 1000),
            _reservation("TASK-DL-ZERO", "INS-DL", 30000, 30000, 30000, 0),
        ],
        [
            _requirement("TASK-DL-READY", "DEP-DL-READY", _endpoint("INS-DL", "READY")),
            _requirement("TASK-DL-BLOCK", "DEP-DL-BLOCK", _endpoint("INS-DL", "BLOCK")),
            _requirement("TASK-DL-ZERO", "DEP-DL-ZERO", _endpoint("INS-DL", "ZERO")),
        ],
        [
            {
                "segment_id": "DL-BLOCK-MARKER",
                "endpoint_id": _endpoint("INS-DL", "BLOCK"),
                "start_ms": 20000,
                "end_ms_exclusive": 21000,
                "kind": "missing_markers",
                "uploads_complete": False,
            }
        ],
        {
            "TASK-DL-READY": {"result": "ALLOWED", "reason_code": "READY", "decided_at_ms": 13000},
            "TASK-DL-BLOCK": {
                "result": "BLOCKED",
                "reason_code": "DEPENDENCY_NOT_READY",
                "decided_at_ms": 21000,
            },
            "TASK-DL-ZERO": {"result": "ALLOWED", "reason_code": "READY", "decided_at_ms": 30000},
        },
    )
    # A deliberately late, but complete drain: all records become visible at the
    # inclusive deadline (10,000 + 3,000 ms).  This exercises the <= boundary.
    scenario["client_overrides"] = {
        f"{_endpoint('INS-DL', 'READY')}|{logical}": client
        for logical, client in (
            (10000, 12500),
            (11000, 12800),
            (12000, 13000),
            (13000, 13000),
            (14000, 14500),
            (15000, 14900),
            (16000, 15500),
        )
    }
    scenario["client_overrides"].update(
        {
            f"{_endpoint('INS-DL', 'ZERO')}|30000": 29900,
        }
    )
    scenario["duplicates"] = [
        {
            "endpoint_id": _endpoint("INS-DL", "READY"),
            "logical_ms": 11000,
            "winner_status": "uploaded",
            "winner_delay_ms": 1800,
            "covered_status": "missing",
            "covered_delay_ms": 1200,
        }
    ]
    return scenario


def _cross_admission(seed: int) -> dict[str, Any]:
    return _simple(
        seed,
        "cross_admission",
        "INS-X",
        [("PRIMARY", "主上传探针"), ("AUX", "辅助上传探针")],
        [_reservation("TASK-X-CROSS", "INS-X", 10000, 6000, 18000, 3000)],
        [_requirement("TASK-X-CROSS", "DEP-X-PRIMARY", _endpoint("INS-X", "PRIMARY"))],
        [
            {
                "segment_id": "CROSS-PRIMARY",
                "endpoint_id": _endpoint("INS-X", "PRIMARY"),
                "start_ms": 8000,
                "end_ms_exclusive": 14000,
                "kind": "no_records",
                "uploads_complete": False,
            },
            {
                "segment_id": "CROSS-AUX",
                "endpoint_id": _endpoint("INS-X", "AUX"),
                "start_ms": 8000,
                "end_ms_exclusive": 14000,
                "kind": "no_records",
                "uploads_complete": False,
            },
        ],
        {
            "TASK-X-CROSS": {
                "result": "BLOCKED",
                "reason_code": "INSUFFICIENT_EVIDENCE",
                "decided_at_ms": 13000,
            }
        },
        [
            _relation(
                "REL-X-AUX-TO-PRIMARY",
                "INS-X",
                _endpoint("INS-X", "AUX"),
                _endpoint("INS-X", "PRIMARY"),
            )
        ],
    )


def _neighbor_inference(seed: int) -> dict[str, Any]:
    return _simple(
        seed,
        "neighbor_inference",
        "INS-Y",
        [("PRIMARY", "主上传探针"), ("AUX", "辅助上传探针")],
        [_reservation("TASK-Y-INFER", "INS-Y", 12000, 10000, 14000, 3000)],
        [_requirement("TASK-Y-INFER", "DEP-Y-PRIMARY", _endpoint("INS-Y", "PRIMARY"))],
        [
            {
                "segment_id": "INFER-PRIMARY-NO-RECORD",
                "endpoint_id": _endpoint("INS-Y", "PRIMARY"),
                "start_ms": 10000,
                "end_ms_exclusive": 14000,
                "kind": "no_records",
                "uploads_complete": True,
            }
        ],
        {
            "TASK-Y-INFER": {
                "result": "ALLOWED",
                "reason_code": "READY",
                "may_use_inference": True,
                "inference_mode": "NEIGHBOR_MEASURED",
                "confidence": "HIGH",
            }
        },
        [
            _relation(
                "REL-Y-AUX-TO-PRIMARY",
                "INS-Y",
                _endpoint("INS-Y", "AUX"),
                _endpoint("INS-Y", "PRIMARY"),
            )
        ],
    )


def _duplicates(seed: int) -> dict[str, Any]:
    scenario = _simple(
        seed,
        "duplicates",
        "INS-DUP",
        [("WIN", "较晚到达者胜出"), ("COVERED", "仅被覆盖上传")],
        [
            _reservation("TASK-DUP-WIN", "INS-DUP", 12000, 10000, 10000, 0),
            _reservation("TASK-DUP-COVERED", "INS-DUP", 12000, 10000, 10000, 0),
        ],
        [
            _requirement("TASK-DUP-WIN", "DEP-DUP-WIN", _endpoint("INS-DUP", "WIN")),
            _requirement("TASK-DUP-COVERED", "DEP-DUP-COVERED", _endpoint("INS-DUP", "COVERED")),
        ],
        [],
        {
            "TASK-DUP-WIN": {"result": "ALLOWED", "reason_code": "READY", "decided_at_ms": 12000},
            "TASK-DUP-COVERED": {
                "result": "BLOCKED",
                "reason_code": "DEPENDENCY_NOT_READY",
                "decided_at_ms": 12000,
            },
        },
    )
    scenario["duplicates"] = [
        {
            "endpoint_id": _endpoint("INS-DUP", "WIN"),
            "logical_ms": 10000,
            "winner_status": "uploaded",
            "winner_delay_ms": 1500,
            "covered_status": "missing",
            "covered_delay_ms": 1000,
        },
        {
            "endpoint_id": _endpoint("INS-DUP", "COVERED"),
            "logical_ms": 10000,
            "winner_status": "missing",
            "winner_delay_ms": 1500,
            "covered_status": "uploaded",
            "covered_delay_ms": 1000,
        },
    ]
    return scenario


def scenario_for(seed: int, preset: str) -> dict[str, Any]:
    if preset == "mixed":
        return _mixed(seed)
    if preset == "full_missing":
        return _full_missing(seed)
    if preset == "full_missing_markers":
        return _full_missing_markers(seed)
    if preset == "deadline_boundary":
        return _deadline_boundary(seed)
    if preset == "cross_admission":
        return _cross_admission(seed)
    if preset == "neighbor_inference":
        return _neighbor_inference(seed)
    if preset == "duplicates":
        return _duplicates(seed)
    raise GateError(f"Unknown preset {preset!r}; choose one of {', '.join(PRESETS)}")


def _parse_missing(value: str) -> dict[str, Any]:
    match = re.match(
        r"^(?P<endpoint>.+):(?P<start>-?\d+):(?P<end>-?\d+)"
        r"(?::(?P<kind>[^:]+))?(?::(?P<uploads>[^:]+))?$",
        value,
    )
    if not match:
        raise GateError(
            "--missing expects ENDPOINT:START:END[:no_records|missing_markers[:uploads_true|uploads_false]]"
        )
    endpoint_id = match.group("endpoint")
    start = int(match.group("start"))
    end = int(match.group("end"))
    kind = match.group("kind") or "no_records"
    if kind not in {"no_records", "missing_markers"}:
        raise GateError(f"Unknown missing kind {kind!r}")
    uploads_flag = match.group("uploads")
    if uploads_flag not in {None, "uploads_true", "uploads_false"}:
        raise GateError("missing upload flag must be uploads_true or uploads_false")
    uploads = uploads_flag == "uploads_true"
    return {
        "segment_id": f"INJECT-MISSING-{endpoint_id}-{start}-{end}",
        "endpoint_id": endpoint_id,
        "start_ms": start,
        "end_ms_exclusive": end,
        "kind": kind,
        "uploads_complete": uploads,
    }


def _parse_duplicate(value: str) -> dict[str, Any]:
    match = re.match(
        r"^(?P<endpoint>.+):(?P<logical>-?\d+):"
        r"(?P<winner_status>uploaded|missing):(?P<winner_delay>-?\d+):"
        r"(?P<covered_status>uploaded|missing):(?P<covered_delay>-?\d+)$",
        value,
    )
    if not match:
        raise GateError(
            "--duplicate expects ENDPOINT:LOGICAL:WINNER_STATUS:WINNER_DELAY:COVERED_STATUS:COVERED_DELAY"
        )
    endpoint_id = match.group("endpoint")
    logical = int(match.group("logical"))
    winner_status = match.group("winner_status")
    winner = int(match.group("winner_delay"))
    covered_status = match.group("covered_status")
    covered = int(match.group("covered_delay"))
    if winner <= covered:
        raise GateError("duplicate winner delay must be greater than covered delay")
    return {
        "endpoint_id": endpoint_id,
        "logical_ms": logical,
        "winner_status": winner_status,
        "winner_delay_ms": winner,
        "covered_status": covered_status,
        "covered_delay_ms": covered,
    }


def _parse_skew(value: str) -> dict[str, Any]:
    match = re.match(
        r"^(?P<endpoint>.+):(?P<start>-?\d+):(?P<end>-?\d+):(?P<offset>-?\d+)$",
        value,
    )
    if not match:
        raise GateError("--skew expects ENDPOINT:START:END:OFFSET_MS")
    return {
        "endpoint_id": match.group("endpoint"),
        "start_ms": int(match.group("start")),
        "end_ms_exclusive": int(match.group("end")),
        "offset_ms": int(match.group("offset")),
    }


def apply_injections(
    scenario: dict[str, Any],
    missing: list[str] | None = None,
    duplicates: list[str] | None = None,
    skews: list[str] | None = None,
) -> dict[str, Any]:
    result = copy.deepcopy(scenario)
    for item in missing or []:
        result["missing_segments"].append(_parse_missing(item))
    for item in duplicates or []:
        result["duplicates"].append(_parse_duplicate(item))
    for item in skews or []:
        result["clock_skews"].append(_parse_skew(item))
    return result


def _validate_scenario(scenario: dict[str, Any]) -> None:
    instruments = require_list(scenario["instruments"], "instruments")
    reservations = require_list(scenario["reservations"], "reservations")
    requirements = require_list(scenario["requirements"], "requirements")
    task_ids = set()
    endpoints = set()
    for instrument in instruments:
        item = require_mapping(instrument, "instrument")
        instrument_id = require_text(item.get("instrument_id"), "instrument_id")
        for endpoint in require_list(item.get("endpoints"), f"{instrument_id}.endpoints"):
            endpoint_item = require_mapping(endpoint, "endpoint")
            endpoint_id = require_text(endpoint_item.get("endpoint_id"), "endpoint_id")
            if endpoint_id in endpoints:
                raise GateError(f"Duplicate endpoint {endpoint_id}")
            endpoints.add(endpoint_id)
    for reservation in reservations:
        item = require_mapping(reservation, "reservation")
        task_id = require_text(item.get("task_id"), "task_id")
        if task_id in task_ids:
            raise GateError(f"Duplicate task {task_id}")
        task_ids.add(task_id)
        require_int(item.get("admission_ms"), f"{task_id}.admission_ms")
        require_int(item.get("window_start_ms"), f"{task_id}.window_start_ms")
        require_int(item.get("window_end_ms"), f"{task_id}.window_end_ms")
        require_int(item.get("gate_wait_ms"), f"{task_id}.gate_wait_ms")
    for requirement in requirements:
        item = require_mapping(requirement, "requirement")
        if require_text(item.get("task_id"), "requirement.task_id") not in task_ids:
            raise GateError(f"Requirement references unknown task {item.get('task_id')}")
        endpoint_id = require_text(item.get("endpoint_id"), "requirement.endpoint_id")
        if endpoint_id not in endpoints:
            raise GateError(f"Requirement references unknown endpoint {endpoint_id}")
    for segment in require_list(scenario["missing_segments"], "missing_segments"):
        item = require_mapping(segment, "missing segment")
        if require_text(item.get("endpoint_id"), "missing.endpoint_id") not in endpoints:
            raise GateError(f"Missing segment references unknown endpoint {item.get('endpoint_id')}")
        start = require_int(item.get("start_ms"), "missing.start_ms")
        end = require_int(item.get("end_ms_exclusive"), "missing.end_ms_exclusive")
        if end <= start:
            raise GateError("Missing segment end must exceed start")
        if item.get("kind") not in {"no_records", "missing_markers"}:
            raise GateError(f"Unsupported missing kind {item.get('kind')!r}")
    duplicate_keys: set[tuple[str, int]] = set()
    for duplicate in require_list(scenario["duplicates"], "duplicates"):
        item = require_mapping(duplicate, "duplicate")
        endpoint_id = require_text(item.get("endpoint_id"), "duplicate.endpoint_id")
        if endpoint_id not in endpoints:
            raise GateError(f"Duplicate references unknown endpoint {endpoint_id}")
        logical = require_int(item.get("logical_ms"), "duplicate.logical_ms")
        key = (endpoint_id, logical)
        if key in duplicate_keys:
            raise GateError(f"Multiple duplicate controls for {endpoint_id}@{logical}")
        duplicate_keys.add(key)
        if item.get("winner_status") not in {"uploaded", "missing"}:
            raise GateError("duplicate winner_status must be uploaded or missing")
        if item.get("covered_status") not in {"uploaded", "missing"}:
            raise GateError("duplicate covered_status must be uploaded or missing")


def _endpoint_ranges(scenario: dict[str, Any]) -> dict[str, tuple[int, int]]:
    instruments_by_id = {
        item["instrument_id"]: item for item in scenario["instruments"]
    }
    ranges: dict[str, tuple[int, int]] = {}
    for reservation in scenario["reservations"]:
        instrument = instruments_by_id[reservation["instrument_id"]]
        for endpoint in instrument["endpoints"]:
            endpoint_id = endpoint["endpoint_id"]
            if endpoint_id not in ranges:
                ranges[endpoint_id] = (
                    reservation["window_start_ms"],
                    reservation["window_end_ms"],
                )
            else:
                old_start, old_end = ranges[endpoint_id]
                ranges[endpoint_id] = (
                    min(old_start, reservation["window_start_ms"]),
                    max(old_end, reservation["window_end_ms"]),
                )
    return ranges


def _segment_at(
    segments: list[dict[str, Any]], endpoint_id: str, logical_ms: int
) -> dict[str, Any] | None:
    matches = [
        item
        for item in segments
        if item["endpoint_id"] == endpoint_id
        and item["start_ms"] <= logical_ms < item["end_ms_exclusive"]
    ]
    if not matches:
        return None
    if len(matches) > 1:
        # Deterministic precedence: explicit marker outranks an unobserved gap.
        matches.sort(key=lambda item: (item["kind"] != "missing_markers", item["segment_id"]))
    return matches[0]


def _skew_at(
    skews: list[dict[str, Any]], endpoint_id: str, logical_ms: int
) -> tuple[int, str | None]:
    matches = [
        item
        for item in skews
        if item["endpoint_id"] == endpoint_id
        and item["start_ms"] <= logical_ms < item["end_ms_exclusive"]
    ]
    if not matches:
        return 0, None
    total = sum(item["offset_ms"] for item in matches)
    ids = [item.get("injection_id") or f"SKEW-{item['endpoint_id']}-{item['start_ms']}-{item['end_ms_exclusive']}" for item in matches]
    return total, ",".join(ids)


def _client_time(
    scenario: dict[str, Any],
    rng: random.Random,
    endpoint_id: str,
    logical_ms: int,
    explicit_delay_ms: int | None = None,
    allow_override: bool = True,
) -> tuple[int, dict[str, Any] | None]:
    key = f"{endpoint_id}|{logical_ms}"
    override = scenario["client_overrides"].get(key) if allow_override else None
    if override is not None:
        client = int(override)
    else:
        delay = explicit_delay_ms if explicit_delay_ms is not None else rng.randint(40, 350)
        skew, skew_id = _skew_at(scenario["clock_skews"], endpoint_id, logical_ms)
        client = logical_ms + delay + skew
    if explicit_delay_ms is not None:
        # Duplicate controls own their delay; injected range skew still applies.
        skew, skew_id = _skew_at(scenario["clock_skews"], endpoint_id, logical_ms)
        if override is None:
            client = logical_ms + explicit_delay_ms + skew
    else:
        skew, skew_id = _skew_at(scenario["clock_skews"], endpoint_id, logical_ms)
    truth = None
    if skew_id:
        truth = {
            "endpoint_id": endpoint_id,
            "logical_ms": logical_ms,
            "skew_ms": skew,
            "source": skew_id,
        }
    return client, truth


def _file_for(endpoint_id: str, logical_ms: int) -> str:
    safe = endpoint_id.replace(":", "_").replace("-", "_").lower()
    return f"{safe}_{logical_ms}.bin"


def build_dataset(
    seed: int,
    preset: str = "mixed",
    missing: list[str] | None = None,
    duplicates: list[str] | None = None,
    skews: list[str] | None = None,
) -> dict[str, Any]:
    seed = require_int(seed, "seed")
    scenario = apply_injections(scenario_for(seed, preset), missing, duplicates, skews)
    _validate_scenario(scenario)

    step = scenario["logic_step_ms"]
    ranges = _endpoint_ranges(scenario)
    rng = random.Random(seed)
    uploads: list[dict[str, Any]] = []
    probes: list[dict[str, Any]] = []
    upload_truth: list[dict[str, Any]] = []
    duplicate_truth: list[dict[str, Any]] = []
    skew_truth: list[dict[str, Any]] = []
    upload_counter = 0
    probe_counter = 0

    duplicates_by_key = {
        (item["endpoint_id"], item["logical_ms"]): item
        for item in scenario["duplicates"]
    }
    instruments_by_id = {
        item["instrument_id"]: item for item in scenario["instruments"]
    }
    endpoint_order: list[str] = []
    for instrument in scenario["instruments"]:
        for endpoint in instrument["endpoints"]:
            endpoint_order.append(endpoint["endpoint_id"])

    for endpoint_id in sorted(endpoint_order, key=lambda eid: endpoint_order.index(eid)):
        if endpoint_id not in ranges:
            continue
        start, end = ranges[endpoint_id]
        ticks = list(range(start, end + 1, step))
        for logical_ms in ticks:
            segment = _segment_at(scenario["missing_segments"], endpoint_id, logical_ms)
            duplicate = duplicates_by_key.get((endpoint_id, logical_ms))
            probe_ids: list[str] = []
            complete = False
            upload_id: str | None = None
            upload_client: int | None = None

            if duplicate:
                covered_status = duplicate["covered_status"]
                winner_status = duplicate["winner_status"]
                covered_client, covered_skew = _client_time(
                    scenario,
                    rng,
                    endpoint_id,
                    logical_ms,
                    int(duplicate["covered_delay_ms"]),
                    allow_override=False,
                )
                winner_client, winner_skew = _client_time(
                    scenario,
                    rng,
                    endpoint_id,
                    logical_ms,
                    int(duplicate["winner_delay_ms"]),
                    allow_override=False,
                )
                if winner_client <= covered_client:
                    raise GateError("Duplicate winner must have a strictly later client time")
                if covered_status == "uploaded" or winner_status == "uploaded":
                    complete = True
                if complete:
                    upload_counter += 1
                    upload_id = f"UPLOAD-{upload_counter:05d}"
                    upload_client = (
                        winner_client if winner_status == "uploaded" else covered_client
                    )
                    uploads.append(
                        {
                            "upload_id": upload_id,
                            "endpoint_id": endpoint_id,
                            "logical_ms": logical_ms,
                            "client_ms": upload_client,
                            "status": "complete",
                            "file": _file_for(endpoint_id, logical_ms),
                        }
                    )

                covered_state = covered_status
                probe_counter += 1
                covered_id = f"PROBE-{probe_counter:05d}"
                probes.append(
                    {
                        "record_id": covered_id,
                        "endpoint_id": endpoint_id,
                        "logical_ms": logical_ms,
                        "client_ms": covered_client,
                        "status": covered_state,
                        "file_id": upload_id if covered_state == "uploaded" else None,
                    }
                )
                probe_counter += 1
                winner_id = f"PROBE-{probe_counter:05d}"
                probes.append(
                    {
                        "record_id": winner_id,
                        "endpoint_id": endpoint_id,
                        "logical_ms": logical_ms,
                        "client_ms": winner_client,
                        "status": winner_status,
                        "file_id": upload_id if winner_status == "uploaded" else None,
                    }
                )
                probe_ids = [covered_id, winner_id]
                duplicate_truth.append(
                    {
                        "endpoint_id": endpoint_id,
                        "logical_ms": logical_ms,
                        "winner_record_id": winner_id,
                        "winner_status": winner_status,
                        "winner_client_ms": winner_client,
                        "covered_record_ids": [covered_id],
                        "covered_status": covered_status,
                        "covered_client_ms": covered_client,
                    }
                )
                for skew_event in (covered_skew, winner_skew):
                    if skew_event:
                        skew_truth.append(skew_event)
            elif segment and segment["kind"] == "missing_markers":
                probe_counter += 1
                missing_client, missing_skew = _client_time(
                    scenario, rng, endpoint_id, logical_ms
                )
                probe_id = f"PROBE-{probe_counter:05d}"
                probes.append(
                    {
                        "record_id": probe_id,
                        "endpoint_id": endpoint_id,
                        "logical_ms": logical_ms,
                        "client_ms": missing_client,
                        "status": "missing",
                        "file_id": None,
                    }
                )
                probe_ids = [probe_id]
                if missing_skew:
                    skew_truth.append(missing_skew)
            elif segment and segment["kind"] == "no_records":
                complete = bool(segment.get("uploads_complete", False))
                if complete:
                    upload_counter += 1
                    upload_id = f"UPLOAD-{upload_counter:05d}"
                    upload_client, upload_skew = _client_time(
                        scenario, rng, endpoint_id, logical_ms
                    )
                    uploads.append(
                        {
                            "upload_id": upload_id,
                            "endpoint_id": endpoint_id,
                            "logical_ms": logical_ms,
                            "client_ms": upload_client,
                            "status": "complete",
                            "file": _file_for(endpoint_id, logical_ms),
                        }
                    )
                    if upload_skew:
                        skew_truth.append(upload_skew)
            else:
                complete = True
                upload_counter += 1
                upload_id = f"UPLOAD-{upload_counter:05d}"
                upload_client, upload_skew = _client_time(
                    scenario, rng, endpoint_id, logical_ms
                )
                uploads.append(
                    {
                        "upload_id": upload_id,
                        "endpoint_id": endpoint_id,
                        "logical_ms": logical_ms,
                        "client_ms": upload_client,
                        "status": "complete",
                        "file": _file_for(endpoint_id, logical_ms),
                    }
                )
                if upload_skew:
                    skew_truth.append(upload_skew)
                probe_counter += 1
                probe_id = f"PROBE-{probe_counter:05d}"
                probes.append(
                    {
                        "record_id": probe_id,
                        "endpoint_id": endpoint_id,
                        "logical_ms": logical_ms,
                        "client_ms": upload_client,
                        "status": "uploaded",
                        "file_id": upload_id,
                    }
                )
                probe_ids = [probe_id]

            if complete and not upload_id:
                raise GateError("Internal error: complete upload has no upload_id")
            upload_truth.append(
                {
                    "endpoint_id": endpoint_id,
                    "logical_ms": logical_ms,
                    "complete": complete,
                    "upload_id": upload_id,
                    "probe_record_ids": probe_ids,
                    "observability": (
                        "NO_RECORD"
                        if segment and segment["kind"] == "no_records" and not duplicate
                        else "MISSING_MARKER"
                        if segment and segment["kind"] == "missing_markers"
                        else "VISIBLE"
                    ),
                }
            )

    instruments_doc = {
        "schema_version": SCHEMA_VERSION,
        "generated_seed": seed,
        "preset": preset,
        "logic_step_ms": step,
        "base_epoch_ms": scenario["base_epoch_ms"],
        "instruments": scenario["instruments"],
    }
    reservations_doc = {
        "schema_version": SCHEMA_VERSION,
        "reservations": scenario["reservations"],
    }
    capabilities_doc = {
        "schema_version": SCHEMA_VERSION,
        "logic_step_ms": step,
        "near_admission_ms": scenario["near_admission_ms"],
        "gate_inference": {
            "min_confidence": "HIGH",
            "confidence_rank": {"LOW": 0, "MEDIUM": 1, "HIGH": 2},
        },
        "relations": scenario["relations"],
    }
    dependencies_doc = {
        "schema_version": SCHEMA_VERSION,
        "requirements": scenario["requirements"],
        "task_edges": scenario["task_edges"],
    }
    uploads_doc = {
        "schema_version": SCHEMA_VERSION,
        "generated_seed": seed,
        "uploads": uploads,
    }
    probes_doc = {
        "schema_version": SCHEMA_VERSION,
        "generated_seed": seed,
        "probe_records": probes,
    }

    missing_truth = []
    for segment in scenario["missing_segments"]:
        duration = segment["end_ms_exclusive"] - segment["start_ms"]
        missing_truth.append(dict(segment, duration_ms=duration))
    skew_truth = sorted(
        skew_truth,
        key=lambda item: (item["endpoint_id"], item["logical_ms"], item["source"]),
    )

    task_by_id = {item["task_id"]: item for item in scenario["reservations"]}
    probes_by_endpoint_tick: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for record in probes:
        key = (record["endpoint_id"], record["logical_ms"])
        probes_by_endpoint_tick.setdefault(key, []).append(record)
    expected_dependencies: dict[str, dict[str, Any]] = {}
    for requirement in scenario["requirements"]:
        task = task_by_id[requirement["task_id"]]
        deadline = task["admission_ms"] + task["gate_wait_ms"]
        visible = [
            item
            for item in upload_truth
            if item["endpoint_id"] == requirement["endpoint_id"]
            and task["window_start_ms"] <= item["logical_ms"] <= min(deadline, task["window_end_ms"])
        ]
        no_probe = False
        blocking = False
        for item in visible:
            candidates = [
                record
                for record in probes_by_endpoint_tick.get(
                    (item["endpoint_id"], item["logical_ms"]), []
                )
                if record["client_ms"] <= deadline
            ]
            if not candidates:
                no_probe = True
                continue
            winner = max(candidates, key=lambda record: (record["client_ms"], record["record_id"]))
            if winner["status"] == "missing":
                blocking = True
            elif not item["complete"]:
                blocking = True
        if blocking:
            status = "NOT_READY"
        elif no_probe or not visible:
            status = "UNKNOWN"
        else:
            status = "READY"
        expected_dependencies.setdefault(requirement["task_id"], {})[requirement["dep_id"]] = {
            "endpoint_id": requirement["endpoint_id"],
            "expected_observed_status_without_inference_at_deadline": status,
        }

    truth_doc = {
        "schema_version": SCHEMA_VERSION,
        "seed": seed,
        "preset": preset,
        "logic_step_ms": step,
        "controls": {
            "missing_segments": missing_truth,
            "duplicates": duplicate_truth,
            "clock_skew": skew_truth,
        },
        "upload_completion": upload_truth,
        "expected_dependency_observation": expected_dependencies,
        "expected_gate": scenario["expected_gate"],
    }
    return {
        "instruments.json": instruments_doc,
        "reservations.json": reservations_doc,
        "capabilities.json": capabilities_doc,
        "dependencies.json": dependencies_doc,
        "uploads.json": uploads_doc,
        "probes.json": probes_doc,
        "truth": truth_doc,
    }


def write_dataset(
    dataset: dict[str, Any],
    data_dir: str | Path,
    truth_dir: str | Path,
) -> dict[str, Any]:
    data_path = Path(data_dir)
    truth_path = Path(truth_dir)
    data_path.mkdir(parents=True, exist_ok=True)
    truth_path.mkdir(parents=True, exist_ok=True)
    for filename in SAMPLE_FILES:
        write_json(data_path / filename, dataset[filename])
    truth_file = truth_path / "truth.json"
    write_json(truth_file, dataset["truth"])

    manifest = {
        "schema_version": SCHEMA_VERSION,
        "files": {},
    }
    for filename in SAMPLE_FILES:
        manifest["files"][f"data/{filename}"] = sha256_file(data_path / filename)
    manifest["files"]["truth/truth.json"] = sha256_file(truth_file)
    manifest_file = truth_path / "manifest.json"
    write_json(manifest_file, manifest)
    return {
        "data_dir": str(data_path),
        "truth_dir": str(truth_path),
        "manifest": manifest,
    }


def generate(
    seed: int,
    preset: str,
    data_dir: str | Path,
    truth_dir: str | Path,
    missing: list[str] | None = None,
    duplicates: list[str] | None = None,
    skews: list[str] | None = None,
) -> dict[str, Any]:
    dataset = build_dataset(seed, preset, missing, duplicates, skews)
    return write_dataset(dataset, data_dir, truth_dir)


def dataset_fingerprint(dataset: dict[str, Any]) -> str:
    digest = hashlib.sha256()
    for filename in SAMPLE_FILES:
        digest.update(filename.encode("utf-8"))
        digest.update(canonical_json(dataset[filename]).encode("utf-8"))
    digest.update(canonical_json(dataset["truth"]).encode("utf-8"))
    return digest.hexdigest()
