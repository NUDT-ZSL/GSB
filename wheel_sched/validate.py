"""方案独立校验与目标重算。

不使用解码器内部状态，仅根据最终计划行与资源数据重新检查：
- 同一工位时间区间不得重叠（工位容量）；
- 作业不得超出检修窗口；
- 工位承接、人员归属、缺陷资质、人员可用时段与人员独占；
- 重算等待分量、切换分量与总目标，供验收反推核对。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from .model import PlanRow, ResourceModel, WheelJob


@dataclass
class Violation:
    key: str
    category: str  # station_capability / personnel_qualification / window_capacity / overlap_conflict / window_overrun / data_anomaly / person_overlap
    severity: str  # blocker / warning
    wheel_id: Optional[str] = None
    station_id: Optional[str] = None
    person_id: Optional[str] = None
    start_iso: Optional[str] = None
    end_iso: Optional[str] = None
    time_range: Optional[str] = None
    detail: str = ""
    suggestion: str = ""
    source: str = "plan_validation"

    def to_dict(self) -> dict[str, Any]:
        return {
            "violation_key": self.key,
            "category": self.category,
            "severity": self.severity,
            "wheel_id": self.wheel_id,
            "station_id": self.station_id,
            "person_id": self.person_id,
            "start_iso": self.start_iso,
            "end_iso": self.end_iso,
            "time_range": self.time_range,
            "detail": self.detail,
            "suggestion": self.suggestion,
            "source": self.source,
        }


def _iso(res: ResourceModel, offset: int) -> str:
    from .timeutil import iso_at

    return iso_at(res.window_start, offset)


def validate_plan(
    rows: list[PlanRow],
    jobs: dict[str, WheelJob],
    res: ResourceModel,
) -> list[Violation]:
    """对最终计划做独立约束校验，返回违规列表（严格可行方案应为空）。"""
    violations: list[Violation] = []

    # 按工位分组检查重叠与窗口。
    by_station: dict[str, list[PlanRow]] = {}
    for row in rows:
        by_station.setdefault(row.station_id, []).append(row)

    for station_id, station_rows in by_station.items():
        station = res.station_by_id(station_id)
        ordered = sorted(station_rows, key=lambda r: (r.start_min, r.end_min))
        for idx, row in enumerate(ordered):
            job = jobs.get(row.wheel_id)
            if station is None:
                violations.append(
                    Violation(
                        key=f"unknown_station:{row.station_id}:{row.wheel_id}",
                        category="station_capability",
                        severity="blocker",
                        wheel_id=row.wheel_id,
                        station_id=station_id,
                        detail=f"计划引用了不存在的工位 {station_id}",
                        suggestion="核对 resources.json 工位定义后重新求解",
                    )
                )
                continue
            if job is not None and not all(t in station.accepts for t in job.defect_types):
                violations.append(
                    Violation(
                        key=f"station_accept:{row.wheel_id}:{station_id}",
                        category="station_capability",
                        severity="blocker",
                        wheel_id=row.wheel_id,
                        station_id=station_id,
                        start_iso=_iso(res, row.start_min),
                        end_iso=_iso(res, row.end_min),
                        detail=f"工位 {station_id} 不承接轮对 {row.wheel_id} 的缺陷类型 {job.defect_types}",
                        suggestion="改派至承接全部缺陷类型的工位",
                    )
                )
            if row.start_min < 0 or row.end_min > res.window_len:
                violations.append(
                    Violation(
                        key=f"window_overrun:{row.wheel_id}",
                        category="window_overrun",
                        severity="blocker",
                        wheel_id=row.wheel_id,
                        station_id=station_id,
                        start_iso=_iso(res, row.start_min),
                        end_iso=_iso(res, row.end_min),
                        time_range=f"窗口 [0, {res.window_len}] 分钟",
                        detail=f"作业区间 [{row.start_min}, {row.end_min}) 超出检修窗口",
                        suggestion="延长检修窗口或前移该作业/增加工位",
                    )
                )
            if idx > 0:
                prev = ordered[idx - 1]
                if row.start_min < prev.end_min:
                    violations.append(
                        Violation(
                            key=f"overlap:{station_id}:{prev.wheel_id}:{row.wheel_id}",
                            category="overlap_conflict",
                            severity="blocker",
                            wheel_id=row.wheel_id,
                            station_id=station_id,
                            start_iso=_iso(res, max(row.start_min, prev.start_min)),
                            end_iso=_iso(res, min(row.end_min, prev.end_min)),
                            time_range=f"重叠 {prev.end_min - row.start_min} 分钟",
                            detail=(
                                f"工位 {station_id} 上 {prev.wheel_id} 与 {row.wheel_id} "
                                f"时段重叠：[{prev.start_min},{prev.end_min}) vs "
                                f"[{row.start_min},{row.end_min})"
                            ),
                            suggestion=f"将 {row.wheel_id} 顺延至 {prev.end_min} 之后或改派其他工位",
                        )
                    )

    # 人员资质、时段覆盖与人员独占。
    person_intervals: dict[str, list[tuple[PlanRow, int, int]]] = {}
    for row in rows:
        person = res.person_by_id(row.person_id)
        job = jobs.get(row.wheel_id)
        if person is None:
            violations.append(
                Violation(
                    key=f"unknown_person:{row.wheel_id}:{row.person_id}",
                    category="personnel_qualification",
                    severity="blocker",
                    wheel_id=row.wheel_id,
                    person_id=row.person_id,
                    detail=f"计划引用了不存在的人员 {row.person_id}",
                    suggestion="核对人员时段与资质配置",
                )
            )
            continue
        if row.station_id not in person.station_ids:
            violations.append(
                Violation(
                    key=f"person_station:{row.wheel_id}:{row.person_id}:{row.station_id}",
                    category="personnel_qualification",
                    severity="blocker",
                    wheel_id=row.wheel_id,
                    station_id=row.station_id,
                    person_id=row.person_id,
                    detail=f"人员 {person.name}({row.person_id}) 不属于工位 {row.station_id}",
                    suggestion="调整人员归属或改派工位",
                )
            )
        if job is not None and not all(t in person.qualifies for t in job.defect_types):
            violations.append(
                Violation(
                    key=f"person_qual:{row.wheel_id}:{row.person_id}",
                    category="personnel_qualification",
                    severity="blocker",
                    wheel_id=row.wheel_id,
                    station_id=row.station_id,
                    person_id=row.person_id,
                    start_iso=_iso(res, row.start_min),
                    end_iso=_iso(res, row.end_min),
                    detail=(
                        f"人员 {person.name}({row.person_id}) 资质 {person.qualifies} "
                        f"不覆盖轮对 {row.wheel_id} 缺陷 {job.defect_types}"
                    ),
                    suggestion="改派具备相应缺陷检修资质的人员，或安排资质培训/增援",
                )
            )
        covered = any(
            ws <= row.start_min and row.end_min <= we for ws, we in person.intervals
        )
        if not covered:
            violations.append(
                Violation(
                    key=f"person_window:{row.wheel_id}:{row.person_id}",
                    category="personnel_qualification",
                    severity="blocker",
                    wheel_id=row.wheel_id,
                    station_id=row.station_id,
                    person_id=row.person_id,
                    start_iso=_iso(res, row.start_min),
                    end_iso=_iso(res, row.end_min),
                    time_range=str(person.intervals),
                    detail=f"作业 [{row.start_min},{row.end_min}) 不在人员 {person.name} 可用时段 {person.intervals} 内",
                    suggestion="调整作业时刻至人员可用时段，或扩展人员值班时段",
                )
            )
        person_intervals.setdefault(row.person_id, []).append(
            (row, row.start_min, row.end_min)
        )

    for person_id, intervals in person_intervals.items():
        intervals.sort(key=lambda item: item[1])
        for idx in range(1, len(intervals)):
            prev_row, prev_s, prev_e = intervals[idx - 1]
            row, start, end = intervals[idx]
            if start < prev_e:
                violations.append(
                    Violation(
                        key=f"person_overlap:{person_id}:{prev_row.wheel_id}:{row.wheel_id}",
                        category="person_overlap",
                        severity="blocker",
                        wheel_id=row.wheel_id,
                        person_id=person_id,
                        start_iso=_iso(res, max(start, prev_s)),
                        end_iso=_iso(res, min(end, prev_e)),
                        detail=f"人员 {person_id} 同时被分配 {prev_row.wheel_id} 与 {row.wheel_id}",
                        suggestion="错开两项作业或为其中一项更换人员",
                    )
                )
    return violations


def recompute_objective(
    rows: list[PlanRow],
    jobs: dict[str, WheelJob],
    res: ResourceModel,
) -> tuple[float, float, float]:
    """从计划行独立重算 (总目标, 等待分量, 切换分量)。"""
    wait_component = 0.0
    switch_component = 0.0
    by_station: dict[str, list[PlanRow]] = {}
    for row in rows:
        by_station.setdefault(row.station_id, []).append(row)
    for station_id, station_rows in by_station.items():
        ordered = sorted(station_rows, key=lambda r: r.order_index)
        prev_type: Optional[str] = None
        for idx, row in enumerate(ordered):
            job = jobs[row.wheel_id]
            wait_component += job.priority_weight * row.wait_min
            if idx > 0 and prev_type is not None:
                switch_component += (
                    res.switch_same if prev_type == job.primary_type else res.switch_diff
                )
            prev_type = job.primary_type
    return wait_component + switch_component, wait_component, switch_component
