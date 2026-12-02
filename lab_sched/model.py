"""统一任务模型与领域常量。

所有模块只依赖这里的归一化数据结构；原始 dict 由 generator 产出、
normalize 解析为下列 dataclass。逻辑时刻一律为整数分钟，以场景时钟
``08:00`` 为原点（``t=0`` 对应 08:00），保证确定性与可复现。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Iterable

DEFAULT_SEED = 20261203

# ---------------------------------------------------------------------------
# 逻辑时钟
# ---------------------------------------------------------------------------

CLOCK_ORIGIN_MINUTES = 8 * 60  # 08:00 => 逻辑时刻 0
MINUTES_PER_HOUR = 60


def clock_to_logical(clock: str) -> int:
    """把 ``"HH:MM"`` 时钟字符串换算为相对 08:00 的整数逻辑分钟。"""
    text = str(clock).strip()
    hour_str, minute_str = text.split(":")[:2]
    return int(hour_str) * 60 + int(minute_str) - CLOCK_ORIGIN_MINUTES


def logical_to_clock(t: int) -> str:
    """逻辑分钟还原为 ``"HH:MM"`` 时钟字符串。"""
    total = CLOCK_ORIGIN_MINUTES + int(t)
    return f"{total // 60:02d}:{total % 60:02d}"


# ---------------------------------------------------------------------------
# 统一能力目录：原始别名 -> 统一能力标识
# ---------------------------------------------------------------------------

CAPABILITY_CATALOG: dict[str, dict[str, Any]] = {
    "CAP-MS": {
        "name_zh": "质谱分析",
        "aliases": ["MS", "MASS_SPEC", "MASS-SPEC", "LC-MS", "LCMS", "质谱", "质谱分析"],
    },
    "CAP-GC": {
        "name_zh": "气相色谱",
        "aliases": ["GC", "GAS_CHROMATOGRAPHY", "GAS-CHROMATOGRAPHY", "GC-MS", "气相色谱", "色谱"],
    },
    "CAP-NMR": {
        "name_zh": "核磁共振",
        "aliases": ["NMR", "NMR_SPECT", "NMR-SPECT", "核磁共振", "核磁"],
    },
    "CAP-SEM": {
        "name_zh": "扫描电镜",
        "aliases": ["SEM", "ELECTRON_MICROSCOPY", "ELECTRON-MICROSCOPY", "TEM", "电镜", "扫描电镜", "电子显微"],
    },
}

_ALIAS_INDEX: dict[str, str] = {}
for _cap_id, _info in CAPABILITY_CATALOG.items():
    _ALIAS_INDEX[_cap_id.upper()] = _cap_id
    for _alias in _info["aliases"]:
        _ALIAS_INDEX[_alias.strip().upper().replace(" ", "_").replace("-", "_")] = _cap_id


def resolve_capability(raw: str) -> str:
    """把任意 schema 中的能力标签归一为 ``CAP-*`` 标识；未知标签直接报错。"""
    if raw is None:
        raise ValueError("能力标签为空")
    key = str(raw).strip().upper().replace(" ", "_").replace("-", "_")
    if key in _ALIAS_INDEX:
        return _ALIAS_INDEX[key]
    if str(raw).strip() in CAPABILITY_CATALOG:
        return str(raw).strip()
    raise ValueError(f"未知仪器能力标签: {raw!r}")


def capability_name(cap_id: str) -> str:
    return CAPABILITY_CATALOG.get(cap_id, {}).get("name_zh", cap_id)


# ---------------------------------------------------------------------------
# 优先级归一：原始等级 -> 整数等级（越大越优先）
# ---------------------------------------------------------------------------

PRIORITY_LEVELS: dict[str, int] = {
    "P0": 4,
    "CRITICAL": 4,
    "URGENT": 4,
    "EMERGENCY": 4,
    "4": 4,
    "P1": 3,
    "HIGH": 3,
    "IMPORTANT": 3,
    "3": 3,
    "P2": 2,
    "NORMAL": 2,
    "MEDIUM": 2,
    "ROUTINE": 2,
    "2": 2,
    "P3": 1,
    "LOW": 1,
    "ORDINARY": 1,
    "1": 1,
    "P4": 0,
    "LOWEST": 0,
    "0": 0,
}


def resolve_priority(raw: Any) -> int:
    """把 ``P0/P1/...``、``high/normal/low`` 或数字字符串归一为 0..4 等级。"""
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        level = int(raw)
        if 0 <= level <= 4:
            return level
        raise ValueError(f"优先级数值越界: {raw!r}")
    key = str(raw).strip().upper()
    if key in PRIORITY_LEVELS:
        return PRIORITY_LEVELS[key]
    raise ValueError(f"未知优先级取值: {raw!r}")


PRIORITY_LABELS = {4: "P0/critical", 3: "P1/high", 2: "P2/normal", 1: "P3/low", 0: "P4/lowest"}


# ---------------------------------------------------------------------------
# 统一数据结构
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Instrument:
    """归一后的仪器能力声明。"""
    instrument_id: str
    name: str
    capabilities: tuple[str, ...]
    slots: int
    initial_busy: int
    raw_capability_tags: tuple[str, ...]
    source_schema: str

    def covers(self, cap_id: str) -> bool:
        return cap_id in self.capabilities

    def to_dict(self) -> dict[str, Any]:
        return {
            "instrument_id": self.instrument_id,
            "name": self.name,
            "capabilities": list(self.capabilities),
            "capability_names": [capability_name(c) for c in self.capabilities],
            "slots": self.slots,
            "initial_busy": self.initial_busy,
            "raw_capability_tags": list(self.raw_capability_tags),
            "source_schema": self.source_schema,
        }


@dataclass(frozen=True)
class Reservation:
    """归一后的预约时段归属。"""
    reservation_id: str
    owner_id: str
    owner_name: str
    window_start: int
    window_end: int
    window_label: str
    source_schema: str

    def contains(self, t: int) -> bool:
        return self.window_start <= t < self.window_end

    def to_dict(self) -> dict[str, Any]:
        return {
            "reservation_id": self.reservation_id,
            "owner_id": self.owner_id,
            "owner_name": self.owner_name,
            "window_start": self.window_start,
            "window_end": self.window_end,
            "window_clock": f"{logical_to_clock(self.window_start)}-{logical_to_clock(self.window_end)}",
            "window_label": self.window_label,
            "source_schema": self.source_schema,
        }


@dataclass(frozen=True)
class Task:
    """归一后的测量文件任务（单一任务模型）。"""
    task_id: str
    file_name: str
    reservation_id: str
    priority_raw: str
    priority_level: int
    cap_raw: str
    required_cap: str
    submit_time: int
    duration_min: int
    source_schema: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "file_name": self.file_name,
            "reservation_id": self.reservation_id,
            "priority_raw": self.priority_raw,
            "priority_level": self.priority_level,
            "priority_label": PRIORITY_LABELS.get(self.priority_level, str(self.priority_level)),
            "cap_raw": self.cap_raw,
            "required_cap": self.required_cap,
            "capability_name": capability_name(self.required_cap),
            "submit_time": self.submit_time,
            "submit_clock": logical_to_clock(self.submit_time),
            "duration_min": self.duration_min,
            "source_schema": self.source_schema,
        }


@dataclass(frozen=True)
class QuotaSpec:
    """归一后的配额声明条目：统一计量单位为占用分钟，能力为 CAP-* 描述。"""
    spec_id: str
    doc_id: str
    reservation_id: str
    window_id: str
    window_start: int
    window_end: int
    limit_min: int
    uom: str
    cap_scope: tuple[str, ...]
    schema_version: int
    schema_marker: str
    revision: int
    effective_time: int
    raw_amount: float
    raw_unit: str
    raw_paths: dict[str, str] = field(default_factory=dict)

    @property
    def spec_key(self) -> tuple[str, str]:
        """同一预约同一时间窗的版本链键。"""
        return (self.reservation_id, self.window_id)

    def covers_task(self, task: Task, at_time: int) -> bool:
        if not (self.window_start <= task.submit_time < self.window_end):
            return False
        if self.cap_scope and task.required_cap not in self.cap_scope:
            return False
        return True

    def to_dict(self) -> dict[str, Any]:
        return {
            "spec_id": self.spec_id,
            "doc_id": self.doc_id,
            "reservation_id": self.reservation_id,
            "window_id": self.window_id,
            "window_start": self.window_start,
            "window_end": self.window_end,
            "window_clock": f"{logical_to_clock(self.window_start)}-{logical_to_clock(self.window_end)}",
            "limit_min": self.limit_min,
            "limit_hours_equiv": round(self.limit_min / MINUTES_PER_HOUR, 3),
            "uom": self.uom,
            "cap_scope": list(self.cap_scope),
            "cap_scope_names": [capability_name(c) for c in self.cap_scope],
            "schema_version": self.schema_version,
            "schema_marker": self.schema_marker,
            "revision": self.revision,
            "effective_time": self.effective_time,
            "effective_clock": logical_to_clock(self.effective_time),
            "raw_amount": self.raw_amount,
            "raw_unit": self.raw_unit,
            "raw_paths": dict(self.raw_paths),
        }


@dataclass(frozen=True)
class Event:
    """按逻辑时刻排列的统一事件（seq 为规范流中的 0 基序号）。"""
    seq: int
    time: int
    kind: str  # submit | complete | capacity_change | quota_decl
    data: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {"seq": self.seq, "time": self.time, "kind": self.kind, "data": self.data}


@dataclass
class BaselineJob:
    """t=0 时已占用仪器槽位的背景测量任务，其完成事件在流中释放容量。"""
    job_id: str
    instrument_id: str
    slots: int
    complete_time: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "instrument_id": self.instrument_id,
            "slots": self.slots,
            "complete_time": self.complete_time,
            "complete_clock": logical_to_clock(self.complete_time),
        }


@dataclass
class UnifiedBundle:
    """归一后的完整输入：统一模型 + 规范事件流。"""
    seed: int
    instruments: list[Instrument]
    reservations: list[Reservation]
    tasks: list[Task]
    quota_specs: list[QuotaSpec]
    events: list[Event]
    baseline_jobs: list[BaselineJob]
    raw_docs: list[dict[str, Any]]
    generator_meta: dict[str, Any] = field(default_factory=dict)

    def task_map(self) -> dict[str, Task]:
        return {t.task_id: t for t in self.tasks}

    def instrument_map(self) -> dict[str, Instrument]:
        return {i.instrument_id: i for i in self.instruments}

    def reservation_map(self) -> dict[str, Reservation]:
        return {r.reservation_id: r for r in self.reservations}

    def specs_by_doc(self) -> dict[str, list[QuotaSpec]]:
        out: dict[str, list[QuotaSpec]] = {}
        for spec in self.quota_specs:
            out.setdefault(spec.doc_id, []).append(spec)
        return out


def canonical_json(obj: Any) -> str:
    """确定性 JSON 序列化（排序键、紧凑分隔、ensure_ascii=False）。"""
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=_json_default)


def _json_default(obj: Any) -> Any:
    if hasattr(obj, "to_dict"):
        return obj.to_dict()
    if isinstance(obj, (set, tuple)):
        return list(obj)
    raise TypeError(f"不可序列化对象: {type(obj)!r}")


def write_json(path: str, obj: Any) -> None:
    import pathlib
    pathlib.Path(path).write_text(
        json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=False, default=_json_default) + "\n",
        encoding="utf-8",
    )


def event_phase(kind: str) -> int:
    """同一逻辑时刻内的处理相位：配额声明 -> 容量变化 -> 完成释放 -> 提交。"""
    return {
        "quota_decl": 0,
        "capacity_change": 1,
        "complete": 2,
        "submit": 3,
    }.get(kind, 9)


def event_sort_key(ev: Event) -> tuple[int, int, int]:
    return (ev.time, event_phase(ev.kind), ev.seq)
