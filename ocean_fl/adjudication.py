"""阶段 5：迟到 / 缺失更新的容错裁决与逐条归因。

裁决优先级（每条候选更新给出唯一 disposition 与归因代码）：
  1. 调度预算门：未获授权且原因为预算不足 -> budget_rejected（预算拒绝）；
  2. 调度窗口/可行性排除 -> window_settled（窗口已结算，附计划排除原因）；
  3. 事件丢失或载荷无效 -> payload_missing（载荷缺失，明细区分传输丢失/空载荷）；
  4. 完成时刻晚于最终复核截止 -> window_settled（窗口已结算）；
  5. 晚于聚合窗口关闭但迟到幅度 ≤ LATE_ADMIT_MAX_S 且站点历史纳入比例
     ≥ HIST_INCLUSION_MIN -> admitted_late（容错补入，参与最终聚合）；
  6. 其余迟到 -> late_beyond_window（迟到超窗）；
  7. 准时有效 -> on_time_included。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import config as C
from .model import ReportEvent, Ruling, StationProfile, StationRoundRow

_EPS = 1e-9


def rule_update(
    *,
    station_id: str,
    event: ReportEvent | None,
    selected: bool,
    plan_reason: str | None,
    hist_ratio: float,
    agg_close_s: float = C.AGG_CLOSE_OFFSET_S,
    late_cutoff_s: float = C.LATE_CUTOFF_OFFSET_S,
    late_admit_max_s: float = C.LATE_ADMIT_MAX_S,
    hist_min: float = C.HIST_INCLUSION_MIN,
) -> Ruling:
    if not selected and plan_reason == C.PLAN_REASON_BUDGET:
        return Ruling(
            station_id=station_id, included=False,
            disposition=C.DISP_BUDGET_REJECTED,
            attribution_code=C.DISP_BUDGET_REJECTED,
            reason_detail="调度阶段预算不足，未分配上报窗口，该更新按预算拒绝处理",
            lateness_s=None, hist_inclusion_ratio=round(hist_ratio, 4),
        )

    if not selected:
        label = C.PLAN_REASON_LABELS.get(plan_reason or "", plan_reason or "未入选")
        return Ruling(
            station_id=station_id, included=False,
            disposition=C.DISP_WINDOW_SETTLED,
            attribution_code=C.DISP_WINDOW_SETTLED,
            reason_detail=f"调度阶段已排除（{label}），本轮聚合窗口不接收该更新",
            lateness_s=None, hist_inclusion_ratio=round(hist_ratio, 4),
        )

    if event is None:
        return Ruling(
            station_id=station_id, included=False,
            disposition=C.DISP_PAYLOAD_MISSING,
            attribution_code=C.DISP_PAYLOAD_MISSING,
            reason_detail="候选站点没有对应的上报事件记录",
            lateness_s=None, hist_inclusion_ratio=round(hist_ratio, 4),
        )

    if event.lost:
        return Ruling(
            station_id=station_id, included=False,
            disposition=C.DISP_PAYLOAD_MISSING,
            attribution_code=C.DISP_PAYLOAD_MISSING,
            reason_detail=(
                f"上报传输丢失（outcome_kind={event.outcome_kind}，"
                f"名义完成 {event.event_complete_s:.1f}s），中心未收到更新"
            ),
            lateness_s=None, hist_inclusion_ratio=round(hist_ratio, 4),
        )

    if not event.payload_valid:
        return Ruling(
            station_id=station_id, included=False,
            disposition=C.DISP_PAYLOAD_MISSING,
            attribution_code=C.DISP_PAYLOAD_MISSING,
            reason_detail=(
                f"未携带有效载荷（size_bytes={event.size_bytes}，"
                f"outcome_kind={event.outcome_kind}）"
            ),
            lateness_s=None, hist_inclusion_ratio=round(hist_ratio, 4),
        )

    complete = event.event_complete_s
    lateness = round(complete - agg_close_s, 2)

    if complete > late_cutoff_s + _EPS:
        return Ruling(
            station_id=station_id, included=False,
            disposition=C.DISP_WINDOW_SETTLED,
            attribution_code=C.DISP_WINDOW_SETTLED,
            reason_detail=(
                f"完成时刻 {complete:.1f}s 晚于最终结算时刻 {late_cutoff_s:.1f}s"
                f"（迟到 {lateness:.1f}s），轮次已结算"
            ),
            lateness_s=lateness, hist_inclusion_ratio=round(hist_ratio, 4),
        )

    if complete > agg_close_s + _EPS:
        qualifies_lateness = lateness <= late_admit_max_s + _EPS
        qualifies_history = hist_ratio >= hist_min - _EPS
        if qualifies_lateness and qualifies_history:
            return Ruling(
                station_id=station_id, included=True,
                disposition=C.DISP_ADMITTED_LATE,
                attribution_code=None,
                reason_detail=(
                    f"迟到 {lateness:.1f}s ≤ 容错上限 {late_admit_max_s:.0f}s，"
                    f"历史纳入比例 {hist_ratio:.2f} ≥ {hist_min:.2f}，容错补入最终聚合"
                ),
                lateness_s=lateness, hist_inclusion_ratio=round(hist_ratio, 4),
                admitted_by_tolerance=True,
            )
        blockers = []
        if not qualifies_lateness:
            blockers.append(f"迟到幅度 {lateness:.1f}s 超过容错上限 {late_admit_max_s:.0f}s")
        if not qualifies_history:
            blockers.append(f"历史纳入比例 {hist_ratio:.2f} 低于阈值 {hist_min:.2f}")
        return Ruling(
            station_id=station_id, included=False,
            disposition=C.DISP_LATE_BEYOND,
            attribution_code=C.DISP_LATE_BEYOND,
            reason_detail="；".join(blockers),
            lateness_s=lateness, hist_inclusion_ratio=round(hist_ratio, 4),
        )

    return Ruling(
        station_id=station_id, included=True,
        disposition=C.DISP_ON_TIME,
        attribution_code=None,
        reason_detail=f"在聚合窗口关闭前到达（完成 {complete:.1f}s ≤ {agg_close_s:.1f}s）且载荷有效",
        lateness_s=0.0, hist_inclusion_ratio=round(hist_ratio, 4),
    )


class HistoryTracker:
    """按站点累计“被纳入轮次 / 候选轮次”，为裁决提供历史纳入比例。"""

    def __init__(self, stations: list[StationProfile]):
        self._prior = {s.station_id: float(s.prior_inclusion_ratio) for s in stations}
        self.included: dict[str, int] = {sid: 0 for sid in self._prior}
        self.candidates: dict[str, int] = {sid: 0 for sid in self._prior}

    def ratio(self, station_id: str) -> float:
        total = self.candidates.get(station_id, 0)
        if total > 0:
            return self.included[station_id] / total
        return self._prior.get(station_id, 0.0)

    def ratios(self) -> dict[str, float]:
        return {sid: self.ratio(sid) for sid in self._prior}

    def observe(self, station_id: str, included: bool) -> None:
        self.candidates[station_id] = self.candidates.get(station_id, 0) + 1
        if included:
            self.included[station_id] = self.included.get(station_id, 0) + 1

    def observe_rows(self, rows: list[StationRoundRow]) -> None:
        for row in rows:
            if row.candidate:
                self.observe(row.station_id, row.included)

    @classmethod
    def from_snapshot_records(cls, stations: list[StationProfile],
                              records: list[dict]) -> "HistoryTracker":
        tracker = cls(stations)
        for record in records:
            for row in record.get("rows", []):
                if row.get("candidate"):
                    tracker.observe(row["station_id"], bool(row.get("included")))
        return tracker


@dataclass
class AdjudicationSummary:
    candidate_count: int
    arrived_valid_count: int
    late_count: int
    missing_count: int
    admitted_late_count: int
    late_rejected_count: int
    late_ratio: float
    missing_ratio: float
    disposition_counts: dict[str, int] = field(default_factory=dict)
    attribution_counts: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "candidate_count": self.candidate_count,
            "arrived_valid_count": self.arrived_valid_count,
            "late_count": self.late_count,
            "missing_count": self.missing_count,
            "admitted_late_count": self.admitted_late_count,
            "late_rejected_count": self.late_rejected_count,
            "late_ratio": round(self.late_ratio, 6),
            "missing_ratio": round(self.missing_ratio, 6),
            "disposition_counts": dict(sorted(self.disposition_counts.items())),
            "attribution_counts": dict(sorted(self.attribution_counts.items())),
        }


def summarize_adjudication(rows: list[StationRoundRow],
                           agg_close_s: float = C.AGG_CLOSE_OFFSET_S) -> AdjudicationSummary:
    candidate_rows = [r for r in rows if r.candidate]
    disposition_counts: dict[str, int] = {}
    attribution_counts: dict[str, int] = {}
    late_events = 0
    arrived_valid = 0
    missing = 0
    admitted = 0
    late_rejected = 0

    for row in candidate_rows:
        ruling = row.ruling
        if ruling is None:
            continue
        disposition_counts[ruling.disposition] = disposition_counts.get(ruling.disposition, 0) + 1
        if ruling.attribution_code:
            attribution_counts[ruling.attribution_code] = attribution_counts.get(ruling.attribution_code, 0) + 1
        if ruling.disposition == C.DISP_ADMITTED_LATE:
            admitted += 1
        if ruling.disposition == C.DISP_LATE_BEYOND:
            late_rejected += 1

        event = row.event
        if event is not None and not event.lost and event.payload_valid:
            arrived_valid += 1
            if event.event_complete_s > agg_close_s + _EPS:
                late_events += 1
        if event is None or event.lost or not event.payload_valid:
            missing += 1

    late_ratio = (late_events / arrived_valid) if arrived_valid else 0.0
    missing_ratio = (missing / len(candidate_rows)) if candidate_rows else 0.0
    return AdjudicationSummary(
        candidate_count=len(candidate_rows),
        arrived_valid_count=arrived_valid,
        late_count=late_events,
        missing_count=missing,
        admitted_late_count=admitted,
        late_rejected_count=late_rejected,
        late_ratio=late_ratio,
        missing_ratio=missing_ratio,
        disposition_counts=disposition_counts,
        attribution_counts=attribution_counts,
    )
