"""缺陷演化倾向权重计算。

对每只轮对的主缺陷类型，使用其历史检修记录中同类型缺陷的
严重程度变化速率（等级 / 每万 km）与发生里程间隔：
- 自身同类型历史观测 >= 2 条且存在正里程间隔时，取相邻区间速率中位数；
- 否则回退到同类缺陷在全部轮对历史上的总体中位速率；
- 同类总体也没有样本时使用配置的缺省速率；
- 自身历史不足两条标记低置信度；
- 演化权重 = clip(1 + 速率 * 增益, 下限 0.5, 上限 3.0)，恒为正。
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass
from typing import Optional

from .extract import DefectEvent
from .model import ResourceModel, WheelJob


@dataclass
class Tendency:
    wheel_id: str
    defect_type: str
    rate_per_10k: float
    evolution_weight: float
    confidence: str  # high / low
    rate_source: str  # own_median / type_median / catalog_default
    own_history_count: int
    interval_count: int


def _interval_rates(events: list[DefectEvent]) -> list[float]:
    """按里程排序后计算相邻同类型事件的严重程度变化速率（级/万km）。"""
    valid = [
        e for e in events
        if e.severity is not None and e.mileage_km is not None
    ]
    valid.sort(key=lambda e: (e.mileage_km or 0, e.date or ""))
    rates: list[float] = []
    for prev, cur in zip(valid, valid[1:]):
        dm_km = (cur.mileage_km or 0) - (prev.mileage_km or 0)
        if dm_km <= 0:
            continue
        d_sev = int(cur.severity) - int(prev.severity)
        rates.append(d_sev / (dm_km / 10000.0))
    return rates


def compute_type_median_rates(events: list[DefectEvent]) -> dict[str, float]:
    """汇总所有历史事件，按缺陷类型计算总体相邻区间速率中位数。"""
    by_type_wheel: dict[tuple[str, str], list[DefectEvent]] = {}
    for event in events:
        if event.phase != "history":
            continue
        key = (event.defect_type, event.wheel_id)
        by_type_wheel.setdefault(key, []).append(event)

    type_rates: dict[str, list[float]] = {}
    for (defect_type, _wheel_id), hist in by_type_wheel.items():
        for rate in _interval_rates(hist):
            type_rates.setdefault(defect_type, []).append(rate)
    return {
        defect_type: float(statistics.median(rates))
        for defect_type, rates in type_rates.items()
        if rates
    }


def compute_tendencies(
    jobs: list[WheelJob],
    events: list[DefectEvent],
    res: ResourceModel,
) -> dict[str, Tendency]:
    """为每个待优化轮对计算演化倾向。"""
    type_medians = compute_type_median_rates(events)
    history_by_wheel_type: dict[tuple[str, str], list[DefectEvent]] = {}
    for event in events:
        if event.phase == "history":
            history_by_wheel_type.setdefault(
                (event.wheel_id, event.defect_type), []
            ).append(event)

    result: dict[str, Tendency] = {}
    for job in jobs:
        hist = history_by_wheel_type.get((job.wheel_id, job.primary_type), [])
        own_rates = _interval_rates(hist)
        own_count = len(
            {e.record_id for e in hist if e.severity is not None and e.mileage_km is not None}
        )
        low_confidence = own_count < 2

        if own_rates:
            rate = float(statistics.median(own_rates))
            source = "own_median"
        elif job.primary_type in type_medians:
            rate = type_medians[job.primary_type]
            source = "type_median"
        else:
            rate = res.default_rate
            source = "catalog_default"

        weight = max(0.5, min(3.0, 1.0 + rate * res.tendency_gain))
        result[job.wheel_id] = Tendency(
            wheel_id=job.wheel_id,
            defect_type=job.primary_type,
            rate_per_10k=round(rate, 6),
            evolution_weight=round(weight, 6),
            confidence="low" if low_confidence else "high",
            rate_source=source,
            own_history_count=own_count,
            interval_count=len(own_rates),
        )
    return result


def apply_tendency_to_jobs(
    jobs: list[WheelJob], tendencies: dict[str, Tendency], res: ResourceModel
) -> list[WheelJob]:
    """用倾向权重刷新作业的综合优先级权重（保留不可变 dataclass 重建）。"""
    updated: list[WheelJob] = []
    for job in jobs:
        tendency = tendencies[job.wheel_id]
        priority_weight = round(
            job.severity_coef * tendency.evolution_weight, 6
        )
        updated.append(
            WheelJob(
                wheel_id=job.wheel_id,
                record_id=job.record_id,
                defect_types=job.defect_types,
                primary_type=job.primary_type,
                severity=job.severity,
                severity_coef=job.severity_coef,
                duration_min=job.duration_min,
                evolution_rate=tendency.rate_per_10k,
                evolution_weight=tendency.evolution_weight,
                confidence=tendency.confidence,
                priority_weight=priority_weight,
                profile=job.profile,
                profile_alert=job.profile_alert,
                curve_max_mileage=job.curve_max_mileage,
            )
        )
    return updated
