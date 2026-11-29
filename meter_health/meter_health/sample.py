"""确定性样本生成入口（业务要求 8）。

固定整数种子，生成台账、逐时刻上报记录、链路健康采样、采集任务、
两个策略版本与调整声明。上报记录覆盖五类边界形态：
整段连续成功、整段全失败、单点交替失败成功、跨窗口边界缺口、超长中断。
"""
from __future__ import annotations

import random
from typing import Any

from .common import (
    ABSENT,
    CHECKSUM,
    NULL,
    SUCCESS,
    TIMEOUT,
)
from .model import Adjustment, CollectionTask, HealthSample, MeterPoint, Policy, RawRecord

SEED = 20261130
HORIZON = 144
STATIONS = ("STATION_A", "STATION_B", "STATION_C", "STATION_D")

# 五个带人工标注语义的边界形态计量点
PATTERN_METERS = (
    ("MP-ALL-OK", "all_success"),
    ("MP-ALL-FAIL", "all_failure"),
    ("MP-ALT", "alternating"),
    ("MP-CROSS", "cross_window_gap"),
    ("MP-LONG", "long_interruption"),
)


def build_policies() -> tuple[Policy, Policy, Adjustment]:
    common = dict(
        grade_degrade_permille=400,
        grade_interrupt_permille=700,
        unhealthy_score_max=59,
        recall_base_success_permille=550,
        recall_retry_gain_permille=120,
        bypass_cost=4,
        recall_cost_per_retry=2,
        degrade_cost=1,
        service_value={1: 10, 2: 5, 3: 2},
    )
    v1 = Policy(
        version="POLICY-V1",
        allowed_gap_ticks={1: 8, 2: 16, 3: 32},
        recall_max_retries=2,
        bypass_switch_score_permille=300,
        degrade_tier_drop_allowance={1: 1, 2: 2, 3: 4},
        degrade_default_tier=2,
        **common,
    )
    v2 = Policy(
        version="POLICY-V2",
        allowed_gap_ticks={1: 6, 2: 12, 3: 24},
        recall_max_retries=3,
        bypass_switch_score_permille=250,
        degrade_tier_drop_allowance={1: 1, 2: 3, 3: 6},
        degrade_default_tier=2,
        **common,
    )
    adjustment = Adjustment(
        from_version="POLICY-V1",
        to_version="POLICY-V2",
        changes={
            "allowed_gap_ticks": {1: {"old": 8, "new": 6}, "2": {"old": 16, "new": 12}, "3": {"old": 32, "new": 24}},
            "recall_max_retries": {"old": 2, "new": 3},
            "bypass_switch_score_permille": {"old": 300, "new": 250},
            "degrade_tier_drop_allowance": {"old": {1: 1, "2": 2, "3": 4}, "new": {1: 1, "2": 3, "3": 6}},
        },
        reason="收紧缺口容忍上限并提高补采重试次数",
    )
    return v1, v2, adjustment


def _pattern_statuses(pattern: str, slot_count: int, rng: random.Random) -> list[str]:
    failure_cycle = (TIMEOUT, CHECKSUM, NULL, ABSENT)
    if pattern == "all_success":
        return [SUCCESS] * slot_count
    if pattern == "all_failure":
        return [failure_cycle[i % 4] for i in range(slot_count)]
    if pattern == "alternating":
        return [TIMEOUT if i % 2 == 0 else SUCCESS for i in range(slot_count)]
    if pattern == "cross_window_gap":
        statuses = [SUCCESS] * slot_count
        # 落在窗口边界附近的 12 个连续失败周期
        gap_start = max(1, slot_count // 2 - 6)
        for index in range(gap_start, min(slot_count, gap_start + 12)):
            statuses[index] = failure_cycle[index % 4]
        return statuses
    if pattern == "long_interruption":
        statuses = [SUCCESS] * slot_count
        gap_start = min(6, slot_count // 4)
        gap_len = min(18, slot_count - gap_start)
        for index in range(gap_start, gap_start + gap_len):
            statuses[index] = TIMEOUT
        return statuses
    raise ValueError(pattern)


def generate(seed: int = SEED) -> dict[str, Any]:
    rng = random.Random(seed)

    meters: list[MeterPoint] = []
    pattern_map = dict(PATTERN_METERS)
    periods = (1, 2, 3, 5, 10)
    levels = (1, 2, 3)

    # 五个边界形态计量点
    pattern_specs = [
        # meter_id, station, service_level, period
        ("MP-ALL-OK", 0, 1, 1),
        ("MP-ALL-FAIL", 0, 2, 1),
        ("MP-ALT", 1, 1, 2),
        ("MP-CROSS", 2, 1, 2),
        ("MP-LONG", 3, 1, 1),
    ]
    for meter_id, station_idx, service_level, period in pattern_specs:
        meters.append(
            MeterPoint(
                meter_id=meter_id,
                station=STATIONS[station_idx],
                service_level=service_level,
                period=period,
                phase=0,
                protocol=f"PROTO-{meter_id[-3:]}",
                terminal=f"TERM-{meter_id}",
            )
        )

    # 随机填充计量点
    random_count = 11
    for index in range(random_count):
        meter_id = f"MP-R{index:02d}"
        meters.append(
            MeterPoint(
                meter_id=meter_id,
                station=STATIONS[rng.randrange(len(STATIONS))],
                service_level=levels[rng.randrange(len(levels))],
                period=periods[rng.randrange(len(periods))],
                phase=rng.randrange(2),
                protocol="PROTO-R",
                terminal=f"TERM-R{index:02d}",
            )
        )

    # 注入异常：重复台账条目
    duplicate_meter = MeterPoint(
        meter_id="MP-R00",
        station="STATION_Z",
        service_level=1,
        period=99,
        phase=0,
        protocol="PROTO-DUP",
        terminal="TERM-DUP",
    )
    meters.append(duplicate_meter)

    records: list[RawRecord] = []
    # 确定性故障编排：每个形态计量点的失败时刻对应固定根因环节
    # TERMINAL 单独故障 / CONCENTRATOR 连带终端 / MASTER_CHANNEL 连带全链 / 多环节并存
    fault_plan: dict[str, str] = {
        "MP-ALL-FAIL": "MASTER_CHANNEL",
        "MP-CROSS": "CONCENTRATOR",
        "MP-LONG": "TERMINAL",
        "MP-ALT": "TERMINAL",
    }
    failed_ticks_by_meter: dict[str, list[int]] = {}
    for meter in meters:
        if meter.meter_id == duplicate_meter.meter_id and meter.protocol == "PROTO-DUP":
            continue
        ticks = list(range(meter.phase, HORIZON, meter.period))
        pattern = pattern_map.get(meter.meter_id)
        if pattern is not None:
            statuses = _pattern_statuses(pattern, len(ticks), rng)
        else:
            statuses = _random_statuses(len(ticks), rng)
        failed_ticks: list[int] = []
        for index, (tick, status) in enumerate(zip(ticks, statuses)):
            latency = rng.randrange(20, 400) if status == SUCCESS else rng.randrange(400, 2000)
            records.append(
                RawRecord(
                    meter_id=meter.meter_id,
                    tick=tick,
                    data_status=status,
                    latency_ms=latency,
                    protocol=meter.protocol,
                    terminal=meter.terminal,
                )
            )
            if status != SUCCESS:
                failed_ticks.append(tick)
        if failed_ticks:
            failed_ticks_by_meter[meter.meter_id] = failed_ticks

    # 逐计量点独立编排故障，避免不同计量点在同一 tick 互相污染健康采样
    # 结构: meter_id -> segment -> 该环节不健康的 tick 集合
    meter_faults: dict[str, dict[str, set[int]]] = {}
    for meter_id, failed_ticks in failed_ticks_by_meter.items():
        root_segment = fault_plan.get(meter_id) or _pick_fault_segment(rng)
        for tick in failed_ticks:
            for segment in _cascade_segments(root_segment):
                meter_faults.setdefault(meter_id, {}).setdefault(segment, set()).add(tick)

    # MP-ALL-FAIL：主站通道全程不健康（根因，占比 1000‰），
    # 集中器与终端仅部分时刻连带异常，使置信度按不健康占比差异化分配
    all_fail_ticks = failed_ticks_by_meter["MP-ALL-FAIL"]
    meter_faults["MP-ALL-FAIL"]["CONCENTRATOR"] = {
        tick for index, tick in enumerate(all_fail_ticks) if index % 2 == 0
    }
    meter_faults["MP-ALL-FAIL"]["TERMINAL"] = {
        tick for index, tick in enumerate(all_fail_ticks) if index % 3 == 0
    }

    # 确定性多候选场景：MP-CROSS 缺口前半段（60..70）让终端也独立故障，
    # 形成终端+集中器同时不健康、置信度按占比分配的多候选归因；
    # 后半段（72..82）仅集中器故障，保持集中器为唯一根因的对照
    cross_meter = next(meter for meter in meters if meter.meter_id == "MP-CROSS")
    for tick in range(cross_meter.phase, HORIZON, cross_meter.period):
        if 60 <= tick < 72:
            meter_faults["MP-CROSS"].setdefault("TERMINAL", set()).add(tick)

    # 注入异常：越界时刻、规约冲突、未知计量点、重复周期
    records.append(
        RawRecord("MP-ALL-OK", HORIZON + 7, TIMEOUT, 900, meters[0].protocol, meters[0].terminal)
    )
    # 规约/终端冲突注入到随机计量点，保持 MP-ALL-OK 的整段连续成功形态不被破坏
    conflict_meter = next(meter for meter in meters if meter.meter_id == "MP-R01")
    conflict_tick = conflict_meter.phase + 2 * conflict_meter.period
    records.append(
        RawRecord(
            "MP-R01", conflict_tick, SUCCESS, 120, "PROTO-WRONG", "TERM-WRONG"
        )
    )
    records.append(
        RawRecord("MP-GHOST", 10, TIMEOUT, 800, "PROTO-G", "TERM-G")
    )
    dup_meter = next(meter for meter in meters if meter.meter_id == "MP-R01")
    target_tick = dup_meter.phase + dup_meter.period
    records.append(
        RawRecord(
            dup_meter.meter_id,
            target_tick,
            CHECKSUM,
            1500,
            dup_meter.protocol,
            dup_meter.terminal,
        )
    )

    tasks = [
        CollectionTask("TASK-A", tuple(meter.meter_id for meter in meters[:6] if meter.protocol != "PROTO-DUP")),
        CollectionTask("TASK-B", tuple(meter.meter_id for meter in meters[6:12] if meter.protocol != "PROTO-DUP")),
        CollectionTask(
            "TASK-C",
            tuple(meter.meter_id for meter in meters[12:16] if meter.protocol != "PROTO-DUP")
            + ("MP-DANGLING-1", "MP-DANGLING-2"),
        ),
    ]

    health = _generate_health(rng, meter_faults)
    policy_v1, policy_v2, adjustment = build_policies()

    return {
        "seed": seed,
        "horizon": HORIZON,
        "meters": meters,
        "records": records,
        "tasks": tasks,
        "health": health,
        "policy_v1": policy_v1,
        "policy_v2": policy_v2,
        "adjustment": adjustment,
        "annotations": _annotations(),
    }


def _random_statuses(slot_count: int, rng: random.Random) -> list[str]:
    statuses: list[str] = []
    failure_cycle = (TIMEOUT, CHECKSUM, NULL, ABSENT)
    index = 0
    while index < slot_count:
        roll = rng.random()
        if roll < 0.78:
            statuses.append(SUCCESS)
            index += 1
        else:
            run = rng.randrange(1, 5)
            for offset in range(run):
                if index >= slot_count:
                    break
                statuses.append(failure_cycle[(index + offset) % 4])
                index += 1
    return statuses


def _pick_fault_segment(rng: random.Random) -> str:
    return rng.choice(("TERMINAL", "CONCENTRATOR", "MASTER_CHANNEL"))


_CASCADE = {
    "TERMINAL": ("TERMINAL",),
    "CONCENTRATOR": ("CONCENTRATOR", "TERMINAL"),
    "MASTER_CHANNEL": ("MASTER_CHANNEL", "CONCENTRATOR", "TERMINAL"),
}


def _cascade_segments(root_segment: str) -> tuple[str, ...]:
    """上游环节故障沿依赖边连带下游采样异常。"""
    return _CASCADE[root_segment]


def _generate_health(
    rng: random.Random,
    meter_faults: dict[str, dict[str, set[int]]],
) -> list[HealthSample]:
    health: list[HealthSample] = []
    for meter_id in sorted(meter_faults):
        segment_ticks = meter_faults[meter_id]
        all_fault_ticks = sorted(set().union(*segment_ticks.values()))
        for tick in all_fault_ticks:
            for segment in ("TERMINAL", "CONCENTRATOR", "MASTER_CHANNEL"):
                if tick in segment_ticks.get(segment, set()):
                    score = rng.randrange(10, 55)
                else:
                    score = rng.randrange(65, 99)
                health.append(
                    HealthSample(
                        meter_id=meter_id, tick=tick, segment=segment, score=score
                    )
                )
    health.sort(key=lambda item: (item.meter_id, item.tick, item.segment))
    return health


def _annotations() -> dict[str, Any]:
    """人工标注真值，供 tests/test_truth.py 核验。"""
    return {
        "patterns": {
            "MP-ALL-OK": "整段连续成功，无缺口",
            "MP-ALL-FAIL": "整段全失败，单个缺口覆盖全部周期且超限",
            "MP-ALT": "单点交替失败成功，缺口长度均为 1，不超限",
            "MP-CROSS": "跨窗口边界的 12 周期连续缺口",
            "MP-LONG": "超过允许上限的长时间中断",
        },
        "injected_anomalies": {
            "DUPLICATE_METER_ID": ["MP-R00"],
            "RECORD_OFF_SLOT": ["MP-ALL-OK"],
            "PROTOCOL_TERMINAL_CONFLICT": ["MP-R01"],
            "DANGLING_TASK_METER_REF": ["MP-DANGLING-1", "MP-DANGLING-2"],
            "UNKNOWN_METER_RECORD": ["MP-GHOST"],
            "DUPLICATE_SLOT_RECORD": ["MP-R01"],
        },
    }
