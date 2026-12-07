"""Deterministic, in-process approval schedule generator with embedded truth."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from .model import Sample, Schedule
from .parser import parse_operations


DEFAULT_PARAMETER_PATHS = (
    Path("seed_params.json"),
    Path(__file__).resolve().parent.parent / "seed_params.json",
)


def load_seed_parameters(path: str | Path | None = None) -> dict[str, Any]:
    candidates = (Path(path),) if path is not None else DEFAULT_PARAMETER_PATHS
    for candidate in candidates:
        if candidate.is_file():
            return json.loads(candidate.read_text(encoding="utf-8"))
    raise FileNotFoundError("seed_params.json was not found")


def _ids(seed: int) -> dict[str, str]:
    suffix = f"{seed:04d}"
    return {
        "app": f"APP-2026Q4-{suffix}",
        "app_alt": f"APP-2026Q4-{suffix}-B",
        "budget_x": f"BUD-EQUIP-{suffix}-X",
        "budget_y": f"BUD-TRAVEL-{suffix}-Y",
        "budget_z": f"BUD-MATERIAL-{suffix}-Z",
        "budget_w": f"BUD-SERVICE-{suffix}-W",
        "output_y": f"OUT-PAPER-{suffix}-Y",
        "output_x": f"OUT-PATENT-{suffix}-X",
    }


def _tx(
    tx_id: str,
    timestamp: int,
    role: str,
    application_id: str,
    operations: list[tuple[str, str]],
) -> dict[str, Any]:
    return {
        "tx_id": tx_id,
        "timestamp": timestamp,
        "role": role,
        "application_id": application_id,
        "operations": [{"type": op_type, "object_key": key} for op_type, key in operations],
    }


def _definition(
    scenario: str,
    transactions: list[dict[str, Any]],
    schedule: list[str],
    truth: dict[str, Any],
    notes: list[str],
) -> dict[str, Any]:
    return {
        "scenario": scenario,
        "transactions": transactions,
        "schedule": schedule,
        "truth": truth,
        "notes": notes,
    }


def _no_conflict(seed: int) -> dict[str, Any]:
    keys = _ids(seed)
    base = 1000 + seed * 10
    txs = [
        _tx("T1", base + 10, "PROJECT_MANAGER", keys["app"], [("WRITE", keys["app"]), ("READ", keys["app"])]),
        _tx("T2", base + 20, "FINANCE_APPROVER", keys["app"], [("WRITE", keys["budget_x"]), ("READ", keys["budget_x"])]),
        _tx("T3", base + 30, "RECORDER", keys["app"], [("WRITE", keys["output_x"]), ("READ", keys["output_x"])]),
    ]
    schedule = ["T1:1", "T1:2", "T2:1", "T2:2", "T3:1", "T3:2"]
    truth = {
        "expected_cycles": [],
        "expected_rollbacks": [],
        "expected_rounds": [],
        "final_serializable": True,
        "description": "三个事务只读写各自对象，依赖图无环。",
    }
    return _definition("no_conflict", txs, schedule, truth, ["每笔事务读取自己的版本，跨事务边为空。"])


def _cross_subject(seed: int) -> dict[str, Any]:
    keys = _ids(seed)
    base = 1000 + seed * 10
    txs = [
        _tx("T1", base + 10, "PROJECT_APPROVER", keys["app"], [("WRITE", keys["app"]), ("READ", keys["budget_x"])]),
        _tx("T2", base + 20, "FINANCE_APPROVER", keys["app"], [("WRITE", keys["budget_x"]), ("READ", keys["output_y"])]),
        _tx("T3", base + 30, "RECORDER", keys["app"], [("WRITE", keys["output_y"]), ("READ", keys["app"])]),
    ]
    schedule = ["T1:1", "T2:1", "T3:1", "T1:2", "T2:2", "T3:2"]
    truth = {
        "expected_cycles": [
            {
                "transactions": ["T1", "T3", "T2"],
                "edge_types": ["WR", "WR", "WR"],
                "objects": [keys["app"], keys["output_y"], keys["budget_x"]],
            }
        ],
        "expected_rollbacks": ["T3"],
        "expected_rounds": [["T3"]],
        "final_serializable": True,
        "description": "项目申请、经费科目、成果记录跨三类对象形成单一冲突环。",
    }
    return _definition(
        "cross_subject",
        txs,
        schedule,
        truth,
        ["T3 时间戳最晚，在环内优先级最低，因此回滚 T3。"],
    )


def _multi_version(seed: int) -> dict[str, Any]:
    keys = _ids(seed)
    base = 1000 + seed * 10
    x = keys["budget_x"]
    txs = [
        _tx("T1", base + 10, "PROJECT_MANAGER", keys["app"], [("WRITE", x)]),
        _tx("T2", base + 20, "FINANCE_APPROVER", keys["app"], [("WRITE", x), ("READ", x), ("WRITE", x)]),
        _tx("T3", base + 30, "PROJECT_APPROVER", keys["app"], [("READ", x), ("READ", x)]),
        _tx("T4", base + 40, "DATA_ADMIN", keys["app"], [("WRITE", x)]),
        _tx("T5", base + 50, "RECORDER", keys["app"], [("READ", x)]),
    ]
    schedule = ["T1:1", "T2:1", "T2:2", "T2:3", "T3:1", "T3:2", "T4:1", "T5:1"]
    truth = {
        "expected_cycles": [],
        "expected_rollbacks": [],
        "expected_rounds": [],
        "final_serializable": True,
        "expected_versions": [x, x, x],
        "expected_direct_and_indirect": True,
        "description": "同一经费科目覆盖三个版本，保留 WW 直接边与经由中间版本的间接边。",
    }
    return _definition(
        "multi_version",
        txs,
        schedule,
        truth,
        ["T2 两次写同一对象被合并为一个版本；T3 两次读同一对象使用同一个可见版本。"],
    )


def _single_cycle(seed: int) -> dict[str, Any]:
    keys = _ids(seed)
    base = 1000 + seed * 10
    txs = [
        _tx("T1", base + 10, "PROJECT_APPROVER", keys["app"], [("WRITE", keys["budget_x"]), ("READ", keys["output_y"])]),
        _tx("T2", base + 20, "RECORDER", keys["app"], [("WRITE", keys["output_y"]), ("READ", keys["budget_x"])]),
    ]
    schedule = ["T1:1", "T2:1", "T1:2", "T2:2"]
    truth = {
        "expected_cycles": [
            {
                "transactions": ["T1", "T2"],
                "edge_types": ["WR", "WR"],
                "objects": [keys["budget_x"], keys["output_y"]],
            }
        ],
        "expected_rollbacks": ["T2"],
        "expected_rounds": [["T2"]],
        "final_serializable": True,
        "description": "T1 写经费后被 T2 读取，T2 写成果后被 T1 读取，形成二元读-写环。",
    }
    return _definition("single_cycle", txs, schedule, truth, ["同一环只报告一次，不因旋转起点重复。"])


def _multi_cycle(seed: int) -> dict[str, Any]:
    keys = _ids(seed)
    base = 1000 + seed * 10
    txs = [
        _tx("T1", base + 10, "FINANCE_APPROVER", keys["app"], [("WRITE", keys["budget_x"]), ("READ", keys["budget_y"])]),
        _tx("T2", base + 20, "RECORDER", keys["app"], [("WRITE", keys["budget_y"]), ("READ", keys["budget_x"])]),
        _tx("T3", base + 30, "PROJECT_APPROVER", keys["app"], [("WRITE", keys["budget_z"]), ("READ", keys["budget_w"])]),
        _tx("T4", base + 40, "DATA_ADMIN", keys["app"], [("WRITE", keys["budget_w"]), ("READ", keys["budget_z"])]),
    ]
    schedule = ["T1:1", "T2:1", "T3:1", "T4:1", "T1:2", "T2:2", "T3:2", "T4:2"]
    truth = {
        "expected_cycles": [
            {
                "transactions": ["T1", "T2"],
                "edge_types": ["WR", "WR"],
                "objects": [keys["budget_x"], keys["budget_y"]],
            },
            {
                "transactions": ["T3", "T4"],
                "edge_types": ["WR", "WR"],
                "objects": [keys["budget_z"], keys["budget_w"]],
            },
        ],
        "expected_rollbacks": ["T2", "T4"],
        "expected_rounds": [["T2", "T4"]],
        "final_serializable": True,
        "description": "两个互不相同的二元环按环上最早时间戳排序并全部列出。",
    }
    return _definition(
        "multi_cycle",
        txs,
        schedule,
        truth,
        ["首轮分别回滚两个环的最小优先级事务 T2、T4，随后图无环。"],
    )


def _role_tie(seed: int) -> dict[str, Any]:
    keys = _ids(seed)
    timestamp = 1000 + seed * 10 + 20
    txs = [
        _tx("T1", timestamp, "PROJECT_APPROVER", keys["app"], [("WRITE", keys["budget_x"]), ("READ", keys["output_y"])]),
        _tx("T2", timestamp, "RECORDER", keys["app"], [("WRITE", keys["output_y"]), ("READ", keys["budget_x"])]),
    ]
    schedule = ["T1:1", "T2:1", "T1:2", "T2:2"]
    truth = {
        "expected_cycles": [
            {
                "transactions": ["T1", "T2"],
                "edge_types": ["WR", "WR"],
                "objects": [keys["budget_x"], keys["output_y"]],
            }
        ],
        "expected_rollbacks": ["T2"],
        "expected_rounds": [["T2"]],
        "final_serializable": True,
        "description": "T1 与 T2 时间戳相同，按审批角色等级保留等级更高的 T1。",
    }
    return _definition("role_tie", txs, schedule, truth, ["同时间戳时，RECORDER 等级低于 PROJECT_APPROVER。"])


BUILDERS = {
    "no_conflict": _no_conflict,
    "cross_subject": _cross_subject,
    "multi_version": _multi_version,
    "single_cycle": _single_cycle,
    "multi_cycle": _multi_cycle,
    "role_tie": _role_tie,
}


def generate_sample(seed: int, scenario: str | None = None) -> Sample:
    """Generate one deterministic sample and attach its independent truth."""

    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError("seed must be a non-negative integer")
    params = load_seed_parameters()
    mapped = params.get("seed_samples", {}).get(str(seed))
    selected = scenario or mapped
    if selected is None:
        cycle = params.get("scenario_cycle", list(BUILDERS))
        selected = cycle[seed % len(cycle)]
    if selected not in BUILDERS:
        raise ValueError(f"unknown scenario {selected!r}; choose from {sorted(BUILDERS)}")
    raw = BUILDERS[selected](seed)
    schedule = parse_operations({"transactions": raw["transactions"], "schedule": raw["schedule"]})
    schedule = replace(schedule, seed=seed, scenario=selected, notes=tuple(raw["notes"]))
    truth = json.loads(json.dumps(raw["truth"], ensure_ascii=False, sort_keys=True))
    return Sample(schedule=schedule, truth=truth, definition=raw)


def manual_comparison_samples() -> dict[str, Sample]:
    """Hand-built no-cycle, one-cycle, and multi-cycle samples for cross-checks."""

    return {
        "manual_no_conflict": generate_sample(101, "no_conflict"),
        "manual_single_cycle": generate_sample(102, "single_cycle"),
        "manual_multi_cycle": generate_sample(103, "multi_cycle"),
    }
