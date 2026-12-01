"""资源模型、候选工位/时段构建、计划解码器与目标函数。

时间一律使用相对窗口起点的整数分钟偏移。解码器按工位顺序串行放置作业，
天然显式保证“同一工位同一时段不重叠”；人员资质与可用时段在放置时校验。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from .timeutil import parse_dt, to_offset, iso_at


# 目标函数中未排轮对的搜索惩罚（远大于任何真实目标分量，仅用于搜索引导）。
UNASSIGNED_PENALTY = 1.0e6


@dataclass(frozen=True)
class WheelJob:
    """进入优化器的轮对作业（异常/硬不可行轮对不进入）。"""

    wheel_id: str
    record_id: str
    defect_types: tuple[str, ...]
    primary_type: str
    severity: int
    severity_coef: float
    duration_min: int
    evolution_rate: float
    evolution_weight: float
    confidence: str  # high / low
    priority_weight: float
    profile: dict[str, Optional[float]] = field(default_factory=dict)
    profile_alert: bool = False
    curve_max_mileage: Optional[int] = None


@dataclass
class Station:
    station_id: str
    name: str
    accepts: tuple[str, ...]
    capacity: int = 1


@dataclass
class Person:
    person_id: str
    name: str
    station_ids: tuple[str, ...]
    qualifies: tuple[str, ...]
    intervals: list[tuple[int, int]]  # 相对窗口起点的 [start, end) 分钟


@dataclass
class ResourceModel:
    window_start: Any  # datetime
    window_end: Any
    window_len: int
    stations: dict[str, Station]
    persons: list[Person]
    catalog: dict[str, dict[str, Any]]
    switch_same: float
    switch_diff: float
    severity_weights: dict[int, float]
    tendency_gain: float
    default_rate: float
    review_top_n: int
    risk_speed_limit: float
    long_wait_min: int
    safety_types: frozenset[str]

    def person_by_id(self, person_id: str) -> Optional[Person]:
        for person in self.persons:
            if person.person_id == person_id:
                return person
        return None

    def station_by_id(self, station_id: str) -> Optional[Station]:
        return self.stations.get(station_id)


def load_resource_model(data: dict[str, Any]) -> ResourceModel:
    """从 resources.json 字典构建 ResourceModel。"""
    window = data["window"]
    wstart = parse_dt(window["start"])
    wend = parse_dt(window["end"])
    window_len = to_offset(wend, wstart)
    if window_len <= 0:
        raise ValueError("检修窗口结束时刻必须晚于开始时刻")

    stations: dict[str, Station] = {}
    for item in data.get("stations", []):
        stations[item["id"]] = Station(
            station_id=item["id"],
            name=item.get("name", item["id"]),
            accepts=tuple(item.get("accepts", [])),
            capacity=int(item.get("capacity", 1)),
        )

    persons: list[Person] = []
    for item in data.get("personnel", []):
        intervals: list[tuple[int, int]] = []
        for win in item.get("available", []):
            s = to_offset(parse_dt(win["start"]), wstart)
            e = to_offset(parse_dt(win["end"]), wstart)
            if e > s:
                intervals.append((s, e))
        intervals.sort()
        persons.append(
            Person(
                person_id=item["id"],
                name=item.get("name", item["id"]),
                station_ids=tuple(item.get("station_ids", [])),
                qualifies=tuple(item.get("qualifies_types", [])),
                intervals=intervals,
            )
        )

    objective = data.get("objective", {})
    disposition = data.get("disposition", {})
    catalog = data.get("defect_catalog", {})
    severity_weights = {
        int(k): float(v) for k, v in data.get("severity_weights", {"1": 1.0, "2": 2.0, "3": 3.5, "4": 6.0}).items()
    }
    safety_types = frozenset(
        data.get("safety_critical_types", ["crack", "axle_crack", "brake_disc_crack"])
    )

    return ResourceModel(
        window_start=wstart,
        window_end=wend,
        window_len=window_len,
        stations=stations,
        persons=persons,
        catalog=catalog,
        switch_same=float(objective.get("switch_cost_same_type", 10.0)),
        switch_diff=float(objective.get("switch_cost_diff_type", 30.0)),
        severity_weights=severity_weights,
        tendency_gain=float(data.get("tendency_gain", 3.0)),
        default_rate=float(data.get("default_evolution_rate_per_10k", 0.10)),
        review_top_n=int(disposition.get("review_top_n", 5)),
        risk_speed_limit=float(disposition.get("risk_score_speed_limit", 150.0)),
        long_wait_min=int(disposition.get("long_wait_min", 180)),
        safety_types=safety_types,
    )


def person_qualifies(person: Person, types: tuple[str, ...]) -> bool:
    return all(t in person.qualifies for t in types)


def build_candidates(
    job: WheelJob, res: ResourceModel
) -> dict[str, list[str]]:
    """构建轮对的候选工位集合 -> 该工位上资质匹配的人员 id 列表。

    候选工位要求：工位承接轮对全部缺陷类型，且至少有一名归属该工位、
    资质覆盖全部缺陷类型、且存在长度不小于作业时长的可用时段的人员。
    注意：人员时段能否真正放入还需解码器结合排队情况判定。
    """
    candidates: dict[str, list[str]] = {}
    for station in res.stations.values():
        if not all(t in station.accepts for t in job.defect_types):
            continue
        eligible: list[str] = []
        for person in res.persons:
            if station.station_id not in person.station_ids:
                continue
            if not person_qualifies(person, job.defect_types):
                continue
            if any(end - start >= job.duration_min for start, end in person.intervals):
                eligible.append(person.person_id)
        if eligible:
            candidates[station.station_id] = eligible
    return candidates


@dataclass
class PlanRow:
    wheel_id: str
    station_id: str
    person_id: str
    start_min: int
    end_min: int
    order_index: int  # 工位内顺序（0 起）
    wait_min: int
    switch_edge_cost: float  # 与同工位上一条作业的切换成本（首条为 0）

    def to_dict(self, res: ResourceModel) -> dict[str, Any]:
        return {
            "wheel_id": self.wheel_id,
            "station_id": self.station_id,
            "station_name": res.station_by_id(self.station_id).name if res.station_by_id(self.station_id) else self.station_id,
            "person_id": self.person_id,
            "person_name": (res.person_by_id(self.person_id).name if res.person_by_id(self.person_id) else self.person_id),
            "order_index": self.order_index,
            "start_min": self.start_min,
            "end_min": self.end_min,
            "start_iso": iso_at(res.window_start, self.start_min),
            "end_iso": iso_at(res.window_start, self.end_min),
            "wait_min": self.wait_min,
            "switch_edge_cost": round(self.switch_edge_cost, 6),
        }


@dataclass
class DecodeResult:
    feasible: bool
    rows: list[PlanRow]
    row_by_wheel: dict[str, PlanRow]
    objective: float
    wait_component: float
    switch_component: float
    search_cost: float
    unassigned: list[str]
    failed_wheel: Optional[str]
    fail_reason: Optional[str]


def _earliest_start_for_person(
    person: Person,
    duration: int,
    cur: int,
    busy: list[tuple[int, int]],
) -> Optional[int]:
    """在人员可用时段与已排占用中，求最早可开始时刻；不可行返回 None。"""
    best: Optional[int] = None
    for win_start, win_end in person.intervals:
        start = max(cur, win_start)
        while start + duration <= win_end:
            conflict: Optional[tuple[int, int]] = None
            for b_start, b_end in busy:
                if start < b_end and b_start < start + duration:
                    conflict = (b_start, b_end)
                    break
            if conflict is None:
                if best is None or start < best:
                    best = start
                break
            # 跳到冲突占用结束后重试
            start = max(start, conflict[1])
    return best


def decode_schedule(
    routes: dict[str, list[str]],
    unassigned: list[str],
    jobs: dict[str, WheelJob],
    res: ResourceModel,
    candidates: dict[str, dict[str, list[str]]],
) -> DecodeResult:
    """把“工位 -> 有序轮对列表”的方案表示解码为带时刻的计划并计算目标。

    解码规则：每个工位内按给定顺序串行；每个作业选择能最早开工的合格人员，
    且作业区间必须落在该人员某个可用时段内、不与该人员已有作业重叠。
    """
    rows: list[PlanRow] = []
    row_by_wheel: dict[str, PlanRow] = {}
    wait_component = 0.0
    switch_component = 0.0
    failed_wheel: Optional[str] = None
    fail_reason: Optional[str] = None

    for station_id, ordered_ids in routes.items():
        if not ordered_ids:
            continue
        station = res.station_by_id(station_id)
        if station is None:
            failed_wheel = ordered_ids[0]
            fail_reason = f"未知工位 {station_id}"
            break
        cursor = 0  # 工位串行游标（上一作业结束分钟）
        person_busy: dict[str, list[tuple[int, int]]] = {p.person_id: [] for p in res.persons}
        prev_primary: Optional[str] = None
        for order_index, wheel_id in enumerate(ordered_ids):
            job = jobs.get(wheel_id)
            if job is None:
                failed_wheel = wheel_id
                fail_reason = "轮对不在优化作业集合中"
                break
            eligible = candidates.get(wheel_id, {}).get(station_id, [])
            best_start: Optional[int] = None
            best_person: Optional[str] = None
            for person_id in eligible:
                person = res.person_by_id(person_id)
                if person is None:
                    continue
                start = _earliest_start_for_person(
                    person, job.duration_min, cursor, person_busy[person_id]
                )
                if start is not None and (best_start is None or start < best_start):
                    best_start = start
                    best_person = person_id
            if best_start is None or best_person is None:
                failed_wheel = wheel_id
                fail_reason = (
                    f"工位 {station_id} 在人员时段与窗口约束下无法放置作业"
                    f"（需 {job.duration_min} 分钟，类型 {job.primary_type}）"
                )
                break
            end = best_start + job.duration_min
            if end > res.window_len:
                failed_wheel = wheel_id
                fail_reason = f"作业结束 {end} 超过窗口长度 {res.window_len} 分钟"
                break
            edge_cost = 0.0
            if order_index > 0 and prev_primary is not None:
                edge_cost = res.switch_same if prev_primary == job.primary_type else res.switch_diff
                switch_component += edge_cost
            row = PlanRow(
                wheel_id=wheel_id,
                station_id=station_id,
                person_id=best_person,
                start_min=best_start,
                end_min=end,
                order_index=order_index,
                wait_min=best_start,
                switch_edge_cost=edge_cost,
            )
            rows.append(row)
            row_by_wheel[wheel_id] = row
            wait_component += job.priority_weight * best_start
            person_busy[best_person].append((best_start, end))
            person_busy[best_person].sort()
            cursor = end
            prev_primary = job.primary_type

        if failed_wheel is not None:
            break

    feasible = failed_wheel is None
    objective = wait_component + switch_component
    search_cost = objective + UNASSIGNED_PENALTY * len(unassigned)
    return DecodeResult(
        feasible=feasible,
        rows=rows,
        row_by_wheel=row_by_wheel,
        objective=objective,
        wait_component=wait_component,
        switch_component=switch_component,
        search_cost=search_cost,
        unassigned=list(unassigned),
        failed_wheel=failed_wheel,
        fail_reason=fail_reason,
    )


def risk_score(job: WheelJob, wait_min: int) -> float:
    """风险分 = 等待分钟 × 综合优先级权重（与目标等待分量同一权重）。"""
    return round(wait_min * job.priority_weight, 4)
