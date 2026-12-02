"""固定整数种子的确定性样本与事件流生成器。

生成内容全部为本地数据：仪器能力声明（原始字段命名）、预约时段、
测量文件任务清单、三种 schema 方言的多版本配额声明、背景完成事件、
容量变化事件与按逻辑时刻排序的提交/完成事件流。

边界场景由显式脚本锚点保证（与种子无关的确定性结构），``random.Random(seed)``
只驱动填充任务的属性与数量，因此同一枚种子两次生成、或由独立参考排队器
重建，都得到完全相同的输入。
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Any

from .model import DEFAULT_SEED, event_phase


@dataclass
class RawBundle:
    seed: int
    instruments: list[dict[str, Any]]
    reservations: list[dict[str, Any]]
    tasks: list[dict[str, Any]]
    quota_docs: list[dict[str, Any]]
    baseline_jobs: list[dict[str, Any]]
    events: list[dict[str, Any]]
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "seed": self.seed,
            "meta": self.meta,
            "instrument_declarations": self.instruments,
            "reservations": self.reservations,
            "task_list": self.tasks,
            "quota_declarations": self.quota_docs,
            "baseline_jobs": self.baseline_jobs,
            "event_stream": self.events,
        }


# ---------------------------------------------------------------------------
# 脚本化锚点：时间、容量、优先级均为显式常量，保证验收边界必然出现
# ---------------------------------------------------------------------------

SCRIPTED_INSTRUMENTS: list[dict[str, Any]] = [
    {
        "declaration_id": "INST-MS-A",
        "device_name": "高分辨质谱仪 A",
        "capability_tags": ["MS", "LC-MS"],
        "parallel_slots": 2,
        "declaration_schema": "instrument-decl/v1",
    },
    {
        "declaration_id": "INST-MS-B",
        "device_name": "高分辨质谱仪 B",
        "capability_tags": ["MS"],
        "parallel_slots": 1,
        "declaration_schema": "instrument-decl/v1",
    },
    {
        "declaration_id": "INST-GC-A",
        "device_name": "气相色谱仪 A",
        "capability_tags": ["GC"],
        "parallel_slots": 2,
        "declaration_schema": "instrument-decl/v1",
    },
    {
        "declaration_id": "INST-GC-B",
        "device_name": "气相色谱仪 B",
        "capability_tags": ["GC"],
        "parallel_slots": 1,
        "declaration_schema": "instrument-decl/v1",
    },
    {
        "declaration_id": "INST-NMR-A",
        "device_name": "核磁共振波谱仪 A",
        "capability_tags": ["NMR"],
        "parallel_slots": 1,
        "declaration_schema": "instrument-decl/v1",
    },
    {
        "declaration_id": "INST-SEM-A",
        "device_name": "扫描电子显微镜 A",
        "capability_tags": ["SEM"],
        "parallel_slots": 2,
        "declaration_schema": "instrument-decl/v1",
    },
    {
        "declaration_id": "INST-MULTI",
        "device_name": "多模式表征平台",
        "capability_tags": ["NMR", "SEM"],
        "parallel_slots": 1,
        "declaration_schema": "instrument-decl/v1",
    },
]

SCRIPTED_RESERVATIONS: list[dict[str, Any]] = [
    {
        "reservation_id": "R-ANALYTICS",
        "owner": "PI_WANG",
        "owner_name": "王立新",
        "window_start": 0,
        "window_end": 240,
        "window_label": "全天综合分析窗口",
        "schema": "reservation/v1",
    },
    {
        "reservation_id": "R-CHEM",
        "owner": "PI_LI",
        "owner_name": "李韶涵",
        "window_start": 60,
        "window_end": 300,
        "window_label": "化学合成后表征窗口",
        "schema": "reservation/v1",
    },
    {
        "reservation_id": "R-BIO",
        "owner": "PI_ZHANG",
        "owner_name": "张沐阳",
        "window_start": 0,
        "window_end": 240,
        "window_label": "生物样本色谱核磁窗口",
        "schema": "reservation/v1",
    },
    {
        "reservation_id": "R-MATERIALS",
        "owner": "PI_CHEN",
        "owner_name": "陈屹",
        "window_start": 60,
        "window_end": 260,
        "window_label": "材料电镜表征窗口",
        "schema": "reservation/v1",
    },
]

SCRIPTED_BASELINE_JOBS: list[dict[str, Any]] = [
    {"job_id": "BASE-MS-A1", "instrument_id": "INST-MS-A", "slots": 1, "complete_time": 40},
    {"job_id": "BASE-MS-B1", "instrument_id": "INST-MS-B", "slots": 1, "complete_time": 55},
    {"job_id": "BASE-GC-A1", "instrument_id": "INST-GC-A", "slots": 1, "complete_time": 30},
    {"job_id": "BASE-GC-A2", "instrument_id": "INST-GC-A", "slots": 1, "complete_time": 70},
    {"job_id": "BASE-GC-B1", "instrument_id": "INST-GC-B", "slots": 1, "complete_time": 125},
    {"job_id": "BASE-NMR-A1", "instrument_id": "INST-NMR-A", "slots": 1, "complete_time": 25},
]

# 锚点任务：(id, 文件, 预约, 优先级原始值, 能力原始标签, 提交时刻, 时长)
SCRIPTED_TASKS: list[tuple[Any, ...]] = [
    # 边界一：t=45 三任务同批同时提交，MS 可用槽位恰好 2 -> 容量恰好不足
    ("T-A01", "MF-anchor-A01.raw", "R-ANALYTICS", "P2", "MS", 45, 30),
    ("T-A02", "MF-anchor-A02.raw", "R-ANALYTICS", "P2", "MS", 45, 30),
    ("T-A03", "MF-anchor-A03.raw", "R-ANALYTICS", "P2", "MS", 45, 30),
    # 容量扩容前后的同优先级等待竞争（等待差 1 分钟的近邻边界在 t=60 出现）
    ("T-B01", "MF-anchor-B01.raw", "R-ANALYTICS", "P2", "MS", 56, 20),
    ("T-B02", "MF-anchor-B02.raw", "R-ANALYTICS", "P2", "MS", 57, 20),
    # 配额版本变更锚点：R-CHEM/NMR，旧配额 180 分钟、新配额 360 分钟
    ("T-Q01", "MF-anchor-Q01.raw", "R-CHEM", "P1", "NMR", 88, 100),
    ("T-Q02", "MF-anchor-Q02.raw", "R-CHEM", "P1", "NMR", 96, 100),
    ("T-Q03", "MF-anchor-Q03.raw", "R-CHEM", "P2", "NMR", 97, 120),
    ("T-Q04", "MF-anchor-Q04.raw", "R-CHEM", "P2", "NMR", 160, 30),
    # GC 高峰批次：t=100 三任务争抢仅有的 2 个空闲 GC 槽
    ("T-G01", "MF-anchor-G01.raw", "R-BIO", "P3", "GC", 100, 80),
    ("T-G02", "MF-anchor-G02.raw", "R-BIO", "P3", "GC", 100, 80),
    ("T-G03", "MF-anchor-G03.raw", "R-BIO", "P3", "GC", 100, 80),
    # 边界二：同优先级、等待时长相差 1 分钟，t=125 一个释放槽位
    ("T-G04", "MF-anchor-G04.raw", "R-BIO", "P2", "GC", 118, 30),
    ("T-G05", "MF-anchor-G05.raw", "R-BIO", "P2", "GC", 119, 30),
    # 高优先级插入：P0 在 t=128 排队，t=130 扩容后凭优先级先准入
    ("T-P0", "MF-anchor-P0.raw", "R-BIO", "P0", "GC", 128, 20),
]

# 容量变化事件：time, instrument, 新槽位数, delta, 说明, 重算场景角色
SCRIPTED_CAPACITY_EVENTS: list[dict[str, Any]] = [
    {"time": 60, "instrument_id": "INST-MS-A", "slots": 3, "delta": 1,
     "reason": "高峰新增一个质谱并行通道", "recompute_scenario": "capacity_primary"},
    {"time": 130, "instrument_id": "INST-GC-A", "slots": 3, "delta": 1,
     "reason": "色谱仪 A 扩容至三通道", "recompute_scenario": "capacity_gc"},
    {"time": 170, "instrument_id": "INST-SEM-A", "slots": 4, "delta": 2,
     "reason": "电镜台增加并行工位", "recompute_scenario": None},
    {"time": 200, "instrument_id": "INST-NMR-A", "slots": 2, "delta": 1,
     "reason": "核磁共振仪增加一个采集通道", "recompute_scenario": None},
    {"time": 210, "instrument_id": "INST-MULTI", "slots": 2, "delta": 1,
     "reason": "多模式平台开放第二工位", "recompute_scenario": None},
]


def _quota_docs() -> list[dict[str, Any]]:
    """三种 schema 方言的多版本配额声明（每预约一条版本链）。"""
    return [
        # --- R-ANALYTICS：v1(小时/时钟/通配) -> v2(分钟/数组) -> v3(小时/统一能力)
        {
            "schema": "QUOTA/1.0-LEGACY", "schema_version": 1,
            "doc_id": "QD-RA-R1", "revision": 1,
            "owner_booking": "R-ANALYTICS", "effective_logical": 0,
            "time_range": {"begin_clock": "08:00", "end_clock": "12:00"},
            "budget_hours": 15.0, "unit": "hour", "cap_tag": "*",
        },
        {
            "$schema": "https://lab.local/schemas/quota-v2.json", "schema_version": 2,
            "declaration_id": "QD-RA-R2", "version": 2,
            "booking_id": "R-ANALYTICS", "effective_time": 80,
            "windows": [
                {"start_min": 0, "end_min": 240, "quota_min": 1200,
                 "uom": "minute", "capabilities": ["*"]},
            ],
        },
        {
            "schema": "quota/v3", "schema_version": 3,
            "doc_id": "QD-RA-R3", "revision": 3,
            "reservationId": "R-ANALYTICS", "effectiveAt": 160,
            "allocations": [
                {"window": ["08:00", "12:00"], "amount": 25.0,
                 "unit": "hour", "capabilityScope": ["*"]},
            ],
        },
        # --- R-CHEM：刻意收紧的配额链，r3 在 t=95 上调（增量核对主场景）
        {
            "schema": "QUOTA/1.0-LEGACY", "schema_version": 1,
            "doc_id": "QD-RC-R1", "revision": 1,
            "owner_booking": "R-CHEM", "effective_logical": 0,
            "time_range": {"begin_clock": "09:00", "end_clock": "13:00"},
            "budget_hours": 2.0, "unit": "hour", "cap_tag": "NMR",
        },
        {
            "$schema": "https://lab.local/schemas/quota-v2.json", "schema_version": 2,
            "declaration_id": "QD-RC-R2", "version": 2,
            "booking_id": "R-CHEM", "effective_time": 40,
            "windows": [
                {"start_min": 60, "end_min": 300, "quota_min": 180,
                 "uom": "minute", "capabilities": ["NMR"]},
            ],
        },
        {
            "schema": "quota/v3", "schema_version": 3,
            "doc_id": "QD-RC-R3", "revision": 3,
            "reservationId": "R-CHEM", "effectiveAt": 95,
            "allocations": [
                {"window": ["09:00", "13:00"], "amount": 6.0,
                 "unit": "hour", "capabilityScope": ["CAP-NMR"]},
            ],
        },
        # --- R-BIO：v1 单能力 -> v2 扩展能力范围 -> v3 统一能力标识
        {
            "schema": "QUOTA/1.0-LEGACY", "schema_version": 1,
            "doc_id": "QD-RB-R1", "revision": 1,
            "owner_booking": "R-BIO", "effective_logical": 0,
            "time_range": {"begin_clock": "08:00", "end_clock": "12:00"},
            "budget_hours": 10.0, "unit": "hour", "cap_tag": "GC",
        },
        {
            "$schema": "https://lab.local/schemas/quota-v2.json", "schema_version": 2,
            "declaration_id": "QD-RB-R2", "version": 2,
            "booking_id": "R-BIO", "effective_time": 70,
            "windows": [
                {"start_min": 0, "end_min": 240, "quota_min": 900,
                 "uom": "minute", "capabilities": ["GC", "NMR"]},
            ],
        },
        {
            "schema": "quota/v3", "schema_version": 3,
            "doc_id": "QD-RB-R3", "revision": 3,
            "reservationId": "R-BIO", "effectiveAt": 150,
            "allocations": [
                {"window": ["08:00", "12:00"], "amount": 15.0,
                 "unit": "hour", "capabilityScope": ["CAP-GC", "CAP-NMR"]},
            ],
        },
        # --- R-MATERIALS：schema 顺序刻意交错（v2 -> v1 -> v3）
        {
            "$schema": "https://lab.local/schemas/quota-v2.json", "schema_version": 2,
            "declaration_id": "QD-RM-R1", "version": 1,
            "booking_id": "R-MATERIALS", "effective_time": 0,
            "windows": [
                {"start_min": 60, "end_min": 260, "quota_min": 720,
                 "uom": "min", "capabilities": ["SEM"]},
            ],
        },
        {
            "schema": "QUOTA/1.0-LEGACY", "schema_version": 1,
            "doc_id": "QD-RM-R2", "revision": 2,
            "owner_booking": "R-MATERIALS", "effective_logical": 110,
            "time_range": {"begin_clock": "09:00", "end_clock": "13:00"},
            "budget_hours": 12.0, "unit": "hour", "cap_tag": "SEM",
        },
        {
            "schema": "quota/v3", "schema_version": 3,
            "doc_id": "QD-RM-R3", "revision": 3,
            "reservationId": "R-MATERIALS", "effectiveAt": 180,
            "allocations": [
                {"window": ["09:00", "13:00"], "amount": 15.0,
                 "unit": "hour", "capabilityScope": ["CAP-SEM"]},
            ],
        },
    ]


def _doc_effective_time(doc: dict[str, Any]) -> int:
    if "effective_logical" in doc:
        return int(doc["effective_logical"])
    if "effective_time" in doc:
        return int(doc["effective_time"])
    if "effectiveAt" in doc:
        return int(doc["effectiveAt"])
    raise ValueError(f"配额声明缺少生效时刻: {doc.get('doc_id') or doc.get('declaration_id')}")


def _doc_reservation(doc: dict[str, Any]) -> str:
    return str(doc.get("owner_booking") or doc.get("booking_id") or doc.get("reservationId"))


_FILLER_CAPS = ["MS", "GC", "NMR", "SEM"]
_FILLER_WEIGHTS = [0.28, 0.24, 0.24, 0.24]
_FILLER_PRIORITIES = ["P0", "P1", "P2", "P3"]
_FILLER_PRIORITY_WEIGHTS = [1, 3, 5, 3]
_CAP_TO_RESERVATION = {
    "MS": "R-ANALYTICS",
    "GC": "R-BIO",
    "NMR": "R-BIO",
    "SEM": "R-MATERIALS",
}


def _build_filler_tasks(rng: random.Random, seed: int) -> list[dict[str, Any]]:
    """RNG 驱动的填充任务：只在 t>=140 的晚段生成，避免扰动脚本锚点边界。"""
    count = rng.randint(22, 28)
    tasks: list[dict[str, Any]] = []
    for idx in range(1, count + 1):
        cap = rng.choices(_FILLER_CAPS, weights=_FILLER_WEIGHTS, k=1)[0]
        priority = rng.choices(_FILLER_PRIORITIES, weights=_FILLER_PRIORITY_WEIGHTS, k=1)[0]
        submit_time = rng.randint(140, 232)
        duration = rng.randint(15, 75)
        tasks.append({
            "task_id": f"T-F{idx:03d}",
            "measurement_file": f"MF-seed{seed}-F{idx:03d}.raw",
            "booking_id": _CAP_TO_RESERVATION[cap],
            "priority": priority,
            "capability_needed": cap,
            "submitted_at": submit_time,
            "estimated_minutes": duration,
            "source": "rng_filler",
            "rng_index": idx,
        })
    tasks.sort(key=lambda item: (item["submitted_at"], item["task_id"]))
    return tasks


def generate(seed: int = DEFAULT_SEED) -> RawBundle:
    """生成一枚确定性的原始样本包。同一 seed 任意次调用结果完全一致。"""
    seed = int(seed)
    rng = random.Random(seed)

    tasks: list[dict[str, Any]] = []
    for task_id, file_name, reservation, priority, cap, submit_at, duration in SCRIPTED_TASKS:
        tasks.append({
            "task_id": task_id,
            "measurement_file": file_name,
            "booking_id": reservation,
            "priority": priority,
            "capability_needed": cap,
            "submitted_at": submit_at,
            "estimated_minutes": duration,
            "source": "scripted_anchor",
        })
    filler = _build_filler_tasks(rng, seed)
    tasks.extend(filler)
    tasks.sort(key=lambda item: (item["submitted_at"], item["task_id"]))

    quota_docs = _quota_docs()

    # 组装事件流（插入顺序固定；随后按 时刻/相位/稳定顺序 排序并编号 seq）
    events: list[dict[str, Any]] = []
    for doc in quota_docs:
        events.append({
            "time": _doc_effective_time(doc),
            "kind": "quota_decl",
            "data": {
                "doc_id": doc.get("doc_id") or doc.get("declaration_id"),
                "reservation_id": _doc_reservation(doc),
                "schema_version": int(doc.get("schema_version", 1)),
                "revision": int(doc.get("revision", doc.get("version", 1))),
            },
        })
    for change in SCRIPTED_CAPACITY_EVENTS:
        events.append({
            "time": change["time"],
            "kind": "capacity_change",
            "data": {
                "instrument_id": change["instrument_id"],
                "slots": change["slots"],
                "delta": change["delta"],
                "reason": change["reason"],
                "recompute_scenario": change["recompute_scenario"],
            },
        })
    for job in SCRIPTED_BASELINE_JOBS:
        events.append({
            "time": job["complete_time"],
            "kind": "complete",
            "data": {
                "job_id": job["job_id"],
                "instrument_id": job["instrument_id"],
                "slots": job["slots"],
                "source": "baseline_occupancy",
            },
        })
    for task in tasks:
        events.append({
            "time": int(task["submitted_at"]),
            "kind": "submit",
            "data": {"task_id": task["task_id"]},
        })

    events.sort(key=lambda ev: (int(ev["time"]), event_phase(ev["kind"])))
    for seq, ev in enumerate(events):
        ev["seq"] = seq

    meta = {
        "seed": seed,
        "generator": "lab_sched.generator.generate",
        "deterministic": True,
        "logical_origin_clock": "08:00",
        "time_unit": "logical_minute",
        "instrument_count": len(SCRIPTED_INSTRUMENTS),
        "reservation_count": len(SCRIPTED_RESERVATIONS),
        "task_count": len(tasks),
        "scripted_anchor_count": len(SCRIPTED_TASKS),
        "filler_count": len(filler),
        "quota_doc_count": len(quota_docs),
        "baseline_job_count": len(SCRIPTED_BASELINE_JOBS),
        "event_count": len(events),
        "boundary_anchors": [
            {"name": "capacity_exact_shortage", "time": 45, "tasks": ["T-A01", "T-A02", "T-A03"],
             "free_ms_slots": 2, "expect_admitted": ["T-A01", "T-A02"], "expect_queued": ["T-A03"]},
            {"name": "same_priority_close_wait", "time": 125, "tasks": ["T-G04", "T-G05"],
             "wait_minutes": {"T-G04": 7, "T-G05": 6}, "free_gc_slot": 1,
             "expect_admitted": ["T-G04"], "expect_queued": ["T-G05"]},
            {"name": "quota_version_change", "time": 95, "doc_id": "QD-RC-R3",
             "reservation": "R-CHEM", "old_limit_min": 180, "new_limit_min": 360},
            {"name": "capacity_primary_change", "time": 60, "instrument": "INST-MS-A",
             "old_slots": 2, "new_slots": 3},
        ],
    }

    return RawBundle(
        seed=seed,
        instruments=[dict(item) for item in SCRIPTED_INSTRUMENTS],
        reservations=[dict(item) for item in SCRIPTED_RESERVATIONS],
        tasks=tasks,
        quota_docs=quota_docs,
        baseline_jobs=[dict(item) for item in SCRIPTED_BASELINE_JOBS],
        events=events,
        meta=meta,
    )
