"""长度预算打包、重复标识归并与唯一归属表。

关键不变量：
- 每条**唯一** ``sequence_id`` 恰好进入一个 :class:`Window`（或在窗口数上限
  下被显式标记为 ``DEFERRED`` 并进入重新归窗清单），绝不会被切成两条；
- 同一 ``sequence_id`` 的多条上报只保留一条规范记录，其余进入去重台账；
- 归属框 ``box_id`` 永远取自该序列的规范记录，不随窗口拼接位置改变；
- 打包默认使用与入场顺序无关的规范排序（最长优先 + 标识排序的首次适应），
  因此同一集合在任意入场顺序下得到完全相同的窗口划分。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .schema import SequenceRecord

STATUS_IN_WINDOW = "IN_WINDOW"
STATUS_DEFERRED = "DEFERRED_REWINDOW"

REASON_PACKED_NORMAL = "PACKED_NORMAL"
REASON_PACKED_ZERO = "PACKED_ZERO_VALID_PRIOR"
REASON_PACKED_SINGLE = "PACKED_SINGLE_VALID_POSITION"
REASON_PACKED_OVERSIZE = "PACKED_OVERSIZE_DEDICATED_WINDOW"
REASON_DEFER_WINDOW_CAP = "DEFER_WINDOW_COUNT_CAPACITY"
REASON_DEFER_OVERSIZE_CAP = "DEFER_OVERSIZE_WINDOW_CAPACITY"
REASON_BOX_CONFLICT = "DUPLICATE_BOX_ID_CONFLICT"

ACTION_REPACK_NEXT_WINDOW = "REPACK_INTO_NEXT_WINDOW"
ACTION_QUERY_BOX_RERUN = "RETURN_TO_OBSERVATION_BOX_RERUN"


@dataclass
class Window:
    window_id: str
    index: int
    budget: int
    oversize: bool = False
    records: list[SequenceRecord] = field(default_factory=list)
    load_units: int = 0

    @property
    def load(self) -> int:
        return self.load_units

    @property
    def max_length(self) -> int:
        return max((record.valid_count for record in self.records), default=0)

    @property
    def padded_slots(self) -> int:
        width = self.max_length
        return sum(width - record.valid_count for record in self.records)


@dataclass
class Assignment:
    sequence_id: str
    box_id: str
    plant_id: str
    window_id: str
    window_index: int
    order_in_window: int
    valid_count: int
    raw_report_count: int
    status: str
    reason_code: str
    reason: str
    suggested_action: str = ""

    def as_row(self) -> dict[str, Any]:
        return {
            "sequence_id": self.sequence_id,
            "box_id": self.box_id,
            "plant_id": self.plant_id,
            "window_id": self.window_id,
            "window_index": self.window_index,
            "order_in_window": self.order_in_window,
            "valid_positions": self.valid_count,
            "raw_report_count": self.raw_report_count,
            "assignment_status": self.status,
            "reason_code": self.reason_code,
            "reason": self.reason,
            "suggested_action": self.suggested_action,
        }


@dataclass
class DedupRow:
    raw_line: int
    report_id: str
    sequence_id: str
    box_id: str
    received_at: str
    role: str
    group_size: int
    box_conflict: bool

    def as_row(self) -> dict[str, Any]:
        return {
            "raw_line": self.raw_line,
            "report_id": self.report_id,
            "sequence_id": self.sequence_id,
            "box_id": self.box_id,
            "received_at": self.received_at,
            "role": self.role,
            "duplicate_group_size": self.group_size,
            "box_conflict": str(self.box_conflict).lower(),
        }


@dataclass
class PackingPlan:
    budget: int
    max_windows: int
    pack_order: str
    raw_records: list[SequenceRecord]
    unique_records: list[SequenceRecord]
    windows: list[Window]
    assignments: dict[str, Assignment]
    ledger: list[DedupRow]
    box_conflicts: list[dict[str, str]]

    @property
    def deferred(self) -> list[Assignment]:
        return [item for item in self.assignments.values() if item.status == STATUS_DEFERRED]

    @property
    def in_window(self) -> list[Assignment]:
        return [item for item in self.assignments.values() if item.status == STATUS_IN_WINDOW]

    def assignment_for(self, sequence_id: str) -> Assignment:
        return self.assignments[sequence_id]

    def window_by_id(self, window_id: str) -> Window | None:
        for window in self.windows:
            if window.window_id == window_id:
                return window
        return None


def deduplicate(raw_records: list[SequenceRecord]) -> tuple[list[SequenceRecord], list[DedupRow], list[dict[str, str]]]:
    """按 ``sequence_id`` 归并重复上报；首次出现的记录为规范记录。"""
    groups: dict[str, list[SequenceRecord]] = {}
    for record in raw_records:
        groups.setdefault(record.sequence_id, []).append(record)

    ledger: list[DedupRow] = []
    canonical: list[SequenceRecord] = []
    conflicts: list[dict[str, str]] = []
    for sequence_id, group in groups.items():
        canonical_record = group[0]
        canonical_box = canonical_record.box_id
        distinct_boxes = sorted({record.box_id for record in group})
        box_conflict = len(distinct_boxes) > 1
        if box_conflict:
            conflicts.append(
                {
                    "sequence_id": sequence_id,
                    "canonical_box_id": canonical_box,
                    "reported_box_ids": "|".join(distinct_boxes),
                    "reason": REASON_BOX_CONFLICT,
                }
            )
        canonical.append(canonical_record)
        for position, record in enumerate(group):
            ledger.append(
                DedupRow(
                    raw_line=record.raw_line,
                    report_id=record.report_id,
                    sequence_id=sequence_id,
                    box_id=record.box_id,
                    received_at=record.received_at or record.collected_at,
                    role="CANONICAL" if position == 0 else "DUPLICATE_REPORT",
                    group_size=len(group),
                    box_conflict=box_conflict and record.box_id != canonical_box,
                )
            )
    ledger.sort(key=lambda row: row.raw_line)
    return canonical, ledger, conflicts


def _quality_reason(record: SequenceRecord) -> tuple[str, str]:
    count = record.valid_count
    if count == 0:
        if record.observations:
            return (
                REASON_PACKED_ZERO,
                f"共 {len(record.observations)} 条观测全部为无效质量标记，"
                "零有效位置；按零观测站点先验判别，不计入计权分母",
            )
        return (
            REASON_PACKED_ZERO,
            "当日无任何观测位置（空序列）；按零观测站点先验判别，不计入计权分母",
        )
    if count == 1:
        return REASON_PACKED_SINGLE, "单观测序列：按 1 个有效位置计入计权"
    return REASON_PACKED_NORMAL, f"{count} 个有效位置参与窗口批算与计权"


def pack_batch(
    raw_records: list[SequenceRecord],
    *,
    budget: int = 192,
    max_windows: int = 0,
    pack_order: str = "canonical",
) -> PackingPlan:
    """把原始上报记录打包为唯一归属计划。

    ``budget`` 是每个普通窗口的有效位置总数上限；``max_windows=0`` 表示
    不限制窗口数。超过预算的超长序列原子地独占一个 ``oversize`` 窗口，
    绝不拆分；若窗口数上限已满，则显式延后并给出原因与观测框。
    """
    if budget <= 0:
        raise ValueError("budget 必须为正整数（有效位置预算）")
    if max_windows < 0:
        raise ValueError("max_windows 必须为非负整数（0 表示不限）")
    if pack_order not in ("canonical", "source"):
        raise ValueError(f"未知打包顺序 {pack_order!r}")

    unique_records, ledger, conflicts = deduplicate(raw_records)
    report_counts: dict[str, int] = {}
    for row in ledger:
        report_counts[row.sequence_id] = report_counts.get(row.sequence_id, 0) + 1

    if pack_order == "canonical":
        ordered = sorted(
            unique_records, key=lambda record: (-record.valid_count, record.sequence_id)
        )
    else:
        ordered = list(unique_records)

    windows: list[Window] = []
    assignments: dict[str, Assignment] = {}

    def open_window(*, oversize: bool) -> Window:
        window = Window(
            window_id=f"W{len(windows) + 1:04d}",
            index=len(windows),
            budget=budget,
            oversize=oversize,
        )
        windows.append(window)
        return window

    def window_capacity_available() -> bool:
        return max_windows == 0 or len(windows) < max_windows

    for record in ordered:
        length = record.valid_count
        assignment: Assignment | None = None
        target_window: Window | None = None

        if length <= budget:
            for window in windows:  # 首次适应：最早能容纳的窗口
                if window.load + length <= budget:
                    target_window = window
                    break
            if target_window is None and window_capacity_available():
                target_window = open_window(oversize=False)
        else:
            if window_capacity_available():
                target_window = open_window(oversize=True)

        if target_window is not None:
            order_in_window = len(target_window.records)
            target_window.records.append(record)
            target_window.load_units += length
            reason_code, reason = _quality_reason(record)
            if length > budget:
                reason_code = REASON_PACKED_OVERSIZE
                reason = (
                    f"超长序列 {length} 个有效位置超过单窗预算 {budget}，"
                    "原子独占 oversize 窗口，不跨窗拆分、不重复计权"
                )
            assignment = Assignment(
                sequence_id=record.sequence_id,
                box_id=record.box_id,
                plant_id=record.plant_id,
                window_id=target_window.window_id,
                window_index=target_window.index,
                order_in_window=order_in_window,
                valid_count=length,
                raw_report_count=report_counts[record.sequence_id],
                status=STATUS_IN_WINDOW,
                reason_code=reason_code,
                reason=reason,
                suggested_action="PACK_IN_DAILY_BATCH",
            )
        else:
            if length > budget:
                reason_code = REASON_DEFER_OVERSIZE_CAP
                reason = (
                    f"超长序列 {length} 个有效位置超过预算 {budget}，需独占窗口；"
                    f"但窗口数上限 max_windows={max_windows} 已用尽"
                    f"（已开 {len(windows)} 窗），延后到下一批/其他窗口重归窗"
                )
                action = ACTION_QUERY_BOX_RERUN
            else:
                reason_code = REASON_DEFER_WINDOW_CAP
                reason = (
                    f"序列长度 {length} 个有效位置在预算 {budget} 下无法放入任何已开窗口，"
                    f"且窗口数上限 max_windows={max_windows} 已用尽"
                    f"（已开 {len(windows)} 窗），延后到其他窗口重新归窗"
                )
                action = ACTION_REPACK_NEXT_WINDOW
            assignment = Assignment(
                sequence_id=record.sequence_id,
                box_id=record.box_id,
                plant_id=record.plant_id,
                window_id="",
                window_index=-1,
                order_in_window=-1,
                valid_count=length,
                raw_report_count=report_counts[record.sequence_id],
                status=STATUS_DEFERRED,
                reason_code=reason_code,
                reason=reason,
                suggested_action=action,
            )
        assignments[record.sequence_id] = assignment

    return PackingPlan(
        budget=budget,
        max_windows=max_windows,
        pack_order=pack_order,
        raw_records=raw_records,
        unique_records=unique_records,
        windows=windows,
        assignments=assignments,
        ledger=ledger,
        box_conflicts=conflicts,
    )


def disposition_rows(plan: PackingPlan) -> list[dict[str, Any]]:
    """每条唯一序列一行取舍台账（含延后原因与观测框编号）。"""
    rows: list[dict[str, Any]] = []
    for record in plan.unique_records:
        assignment = plan.assignments[record.sequence_id]
        if record.valid_count == 0 and record.observations:
            disposition = "ZERO_VALID_ALL_OBSERVATIONS_INVALID"
        elif record.valid_count == 0:
            disposition = "ZERO_OBSERVATION_EMPTY_SEQUENCE"
        elif assignment.status == STATUS_DEFERRED:
            disposition = "DEFERRED_TO_OTHER_WINDOW"
        elif assignment.reason_code == REASON_PACKED_OVERSIZE:
            disposition = "PACKED_OVERSIZE_DEDICATED_WINDOW"
        elif record.valid_count == 1:
            disposition = "PACKED_SINGLE_VALID_POSITION"
        else:
            disposition = "PACKED_NORMAL"
        rows.append(
            {
                "sequence_id": record.sequence_id,
                "box_id": record.box_id,
                "plant_id": record.plant_id,
                "disposition": disposition,
                "assignment_status": assignment.status,
                "window_id": assignment.window_id or "__PENDING_REWINDOW__",
                "reason_code": assignment.reason_code,
                "reason": assignment.reason,
                "suggested_action": assignment.suggested_action,
                "valid_positions": record.valid_count,
                "invalid_positions": record.invalid_count,
                "raw_report_count": assignment.raw_report_count,
            }
        )
    return rows


def requery_tickets(plan: PackingPlan) -> list[dict[str, Any]]:
    """需要向观测框回询重跑/补采的条目（零有效观测与延后条目）。"""
    tickets: list[dict[str, Any]] = []
    for record in plan.unique_records:
        assignment = plan.assignments[record.sequence_id]
        if record.valid_count == 0:
            if record.observations:
                tickets.append(
                    {
                        "sequence_id": record.sequence_id,
                        "box_id": record.box_id,
                        "ticket_type": "RERUN_ALL_INVALID_OBSERVATIONS",
                        "reason_code": "ALL_POSITIONS_INVALID_QUERY_BOX",
                        "reason": (
                            f"{len(record.observations)} 个观测位置全部为无效质量标记"
                            f"（{record.invalid_count} 条无效），请观测框 {record.box_id} "
                            "重新成像/重跑采集"
                        ),
                        "action": ACTION_QUERY_BOX_RERUN,
                        "current_window_id": assignment.window_id or "__PENDING_REWINDOW__",
                    }
                )
            else:
                tickets.append(
                    {
                        "sequence_id": record.sequence_id,
                        "box_id": record.box_id,
                        "ticket_type": "RECOLLECT_EMPTY_SEQUENCE",
                        "reason_code": "NO_OBSERVATION_QUERY_BOX",
                        "reason": (
                            f"序列 {record.sequence_id} 无任何观测位置，"
                            f"请观测框 {record.box_id} 核查采集任务并补采"
                        ),
                        "action": ACTION_QUERY_BOX_RERUN,
                        "current_window_id": assignment.window_id or "__PENDING_REWINDOW__",
                    }
                )
        elif assignment.status == STATUS_DEFERRED:
            tickets.append(
                {
                    "sequence_id": record.sequence_id,
                    "box_id": record.box_id,
                    "ticket_type": "REWINDOW_DEFERRED",
                    "reason_code": assignment.reason_code,
                    "reason": assignment.reason,
                    "action": assignment.suggested_action or ACTION_REPACK_NEXT_WINDOW,
                    "current_window_id": "__PENDING_REWINDOW__",
                }
            )
    tickets.sort(key=lambda row: (row["box_id"], row["sequence_id"]))
    return tickets
