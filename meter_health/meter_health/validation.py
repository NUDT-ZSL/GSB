"""统一采集模型归一化与结构化异常识别（业务要求 1）。"""
from __future__ import annotations

from collections import defaultdict
from typing import Any

from .common import (
    ABSENT,
    ANOM_DANGLING,
    ANOM_DUP_METER,
    ANOM_DUP_SLOT,
    ANOM_OFF_SLOT,
    ANOM_PROTOCOL,
    ANOM_UNKNOWN_MP,
)
from .model import (
    CollectionTask,
    HealthSample,
    MeterPoint,
    NormalizedModel,
    Policy,
    RawRecord,
)


def _anomaly(kind: str, detail: str, meter_ids: list[str]) -> dict[str, Any]:
    return {
        "type": kind,
        "detail": detail,
        "meter_ids": sorted(set(meter_ids)),
    }


def normalize(
    raw_meters: list[MeterPoint],
    raw_records: list[RawRecord],
    tasks: list[CollectionTask],
    health: list[HealthSample],
    horizon: int,
) -> NormalizedModel:
    """把台账、上报记录、任务定义归一为逐计量点逐周期的统一模型。

    异常不阻断主流程：重复台账保留首条，非法记录剔除并登记，
    缺失周期补 ABSENT，保证后续窗口与缺口计算可复算。
    """
    anomalies: list[dict[str, Any]] = []

    # 1) 台账去重，登记重复计量点标识
    meters: dict[str, MeterPoint] = {}
    dup_seen: set[str] = set()
    for meter in raw_meters:
        if meter.meter_id in meters:
            dup_seen.add(meter.meter_id)
            continue
        meters[meter.meter_id] = meter
    if dup_seen:
        anomalies.append(
            _anomaly(
                ANOM_DUP_METER,
                "台账中存在重复计量点标识，保留首条声明",
                sorted(dup_seen),
            )
        )

    # 2) 记录按计量点与时刻分组，识别悬空引用、时刻越界、规约冲突与重复周期
    grouped: dict[str, dict[int, list[RawRecord]]] = defaultdict(lambda: defaultdict(list))
    unknown_refs: set[str] = set()
    off_slot: dict[str, set[int]] = defaultdict(set)
    protocol_conflict: set[str] = set()
    dup_slot: set[str] = set()

    for record in raw_records:
        meter = meters.get(record.meter_id)
        if meter is None:
            unknown_refs.add(record.meter_id)
            continue
        slot_index = (record.tick - meter.phase) / meter.period
        on_slot = (
            record.tick >= meter.phase
            and record.tick < horizon
            and abs(slot_index - int(slot_index)) < 1e-9
        )
        if not on_slot:
            off_slot[record.meter_id].add(record.tick)
            continue
        if record.protocol != meter.protocol or record.terminal != meter.terminal:
            protocol_conflict.add(record.meter_id)
        grouped[record.meter_id][record.tick].append(record)

    if unknown_refs:
        anomalies.append(
            _anomaly(
                ANOM_UNKNOWN_MP,
                "上报记录引用了台账中不存在的计量点，相关记录已剔除",
                sorted(unknown_refs),
            )
        )
    for meter_id, ticks in sorted(off_slot.items()):
        anomalies.append(
            _anomaly(
                ANOM_OFF_SLOT,
                f"{len(ticks)} 条记录的时刻不落在任何声明周期内: "
                f"{sorted(ticks)[:10]}{' ...' if len(ticks) > 10 else ''}",
                [meter_id],
            )
        )
    if protocol_conflict:
        anomalies.append(
            _anomaly(
                ANOM_PROTOCOL,
                "记录携带的规约或终端标识与台账声明冲突",
                sorted(protocol_conflict),
            )
        )

    # 3) 任务引用悬空检查
    dangling: dict[str, set[str]] = defaultdict(set)
    valid_tasks: list[CollectionTask] = []
    for task in tasks:
        missing = {mid for mid in task.meter_ids if mid not in meters}
        if missing:
            dangling[task.task_id].update(missing)
        valid_tasks.append(
            CollectionTask(
                task_id=task.task_id,
                meter_ids=tuple(mid for mid in task.meter_ids if mid in meters),
            )
        )
    for task_id, missing in sorted(dangling.items()):
        anomalies.append(
            _anomaly(
                ANOM_DANGLING,
                f"任务 {task_id} 引用了不存在的计量点，悬空引用已剔除",
                sorted(missing),
            )
        )

    # 4) 生成逐计量点的规整周期序列，缺周期补 ABSENT，重复周期保留首条
    series: dict[str, list[dict[str, Any]]] = {}
    for meter_id, meter in sorted(meters.items()):
        slots: list[dict[str, Any]] = []
        slot_index = 0
        tick = meter.phase
        while tick < horizon:
            records = grouped.get(meter_id, {}).get(tick, [])
            if len(records) > 1:
                dup_slot.add(meter_id)
            if records:
                chosen = sorted(records, key=lambda r: (r.tick, r.data_status, r.latency_ms))[0]
                slots.append(
                    {
                        "slot_index": slot_index,
                        "tick": tick,
                        "status": chosen.data_status,
                        "latency_ms": int(chosen.latency_ms),
                        "recorded": True,
                    }
                )
            else:
                slots.append(
                    {
                        "slot_index": slot_index,
                        "tick": tick,
                        "status": ABSENT,
                        "latency_ms": 0,
                        "recorded": False,
                    }
                )
            slot_index += 1
            tick = meter.phase + slot_index * meter.period
        series[meter_id] = slots

    if dup_slot:
        anomalies.append(
            _anomaly(
                ANOM_DUP_SLOT,
                "同一声明周期内存在多条上报记录，保留确定性排序后的首条",
                sorted(dup_slot),
            )
        )

    return NormalizedModel(
        meters=meters,
        series=series,
        tasks=valid_tasks,
        health=sorted(health, key=lambda h: (h.tick, h.segment, h.score)),
        horizon=horizon,
        anomalies=anomalies,
    )


def validate_policy(policy: Policy, meters: dict[str, MeterPoint]) -> list[str]:
    """策略参数与台账的一致性校验，返回错误信息列表（空列表表示通过）。"""
    errors: list[str] = []
    levels = {meter.service_level for meter in meters.values()}
    for level in sorted(levels):
        if level not in policy.allowed_gap_ticks:
            errors.append(f"业务等级 {level} 缺少允许缺口时长上限配置")
    if not (0 <= policy.grade_degrade_permille <= policy.grade_interrupt_permille <= 1000):
        errors.append("分级阈值需满足 0 <= 降级 <= 中断 <= 1000")
    if not (0 <= policy.recall_base_success_permille <= 1000):
        errors.append("补采基础成功概率超出千分比范围")
    return errors
