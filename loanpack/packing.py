"""按总 token 预算的首次适配装箱与延后/丢弃生命周期。

流程（确定性，无随机）：

1. 批次按给定顺序处理，每批维护 ``remaining`` 剩余预算与连续追加的段；
2. 每批按样本清单的规范顺序做首次适配扫描：能放入当前剩余预算就
   立即落段（段起始下标=当前已用长度）；
3. 装不进时区分两类原因：
   - ``E_OVERSIZE``：样本长度 > 整批预算（即使批次为空也装不下）；
   - ``E_REMAINING_INSUFFICIENT``：样本长度 <= 整批预算但 > 当前剩余；
   每条失败都记录批次、当时剩余预算与样本长度；
4. 失败样本进入延后队列，在后续批次按同样规则重试；失败次数达到
   ``max_attempts``（首次 + max_retries）或样本长度超过计划内最大
   批预算时标记终态丢弃；
5. 所有批次处理完后，仍在队列中的样本列入 ``DEFERRED_PENDING``。

最终 ``已装批 + 终态丢弃 + 延后待续`` 恰好覆盖全部合法样本，
丢弃清单与延后清单按样本标识互不重叠。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from . import errors as ec
from .config import Config
from .samples import BatchBudget, Sample


@dataclass(frozen=True)
class Segment:
    batch_id: str
    segment_index: int
    sample_id: str
    source_batch_id: str
    task_type: str
    tier: str
    length: int
    start: int  # 打包序列内起始下标（0-based，含）
    end: int    # 结束下标（不含）

    @property
    def global_offset(self) -> int:
        """段在打包序列中的全局偏移下标，等于 ``start``。"""
        return self.start

    def to_dict(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "segment_index": self.segment_index,
            "sample_id": self.sample_id,
            "source_loan_batch": self.source_batch_id,
            "task_type": self.task_type,
            "tier": self.tier,
            "segment_length": self.length,
            "start_index": self.start,
            "end_index": self.end,
            "global_offset": self.global_offset,
        }


@dataclass
class AttemptEvent:
    sample_id: str
    batch_id: str
    batch_index: int
    attempt_index: int
    reason_code: int
    reason_name: str
    reason: str
    batch_budget: int
    remaining_budget: int
    sample_length: int
    outcome: str
    terminal_kind: str | None = None
    event_seq: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_seq": self.event_seq,
            "sample_id": self.sample_id,
            "batch_id": self.batch_id,
            "batch_index": self.batch_index,
            "attempt_index": self.attempt_index,
            "reason_code": self.reason_code,
            "reason_name": self.reason_name,
            "reason": self.reason,
            "batch_budget": self.batch_budget,
            "remaining_budget": self.remaining_budget,
            "sample_length": self.sample_length,
            "outcome": self.outcome,
            "terminal_kind": self.terminal_kind,
        }


@dataclass
class UnpackedRecord:
    sample_id: str
    list_kind: str
    task_type: str
    source_batch_id: str
    tier: str
    sample_length: int
    attempt_count: int
    last_batch_id: str | None
    last_batch_index: int | None
    last_batch_budget: int | None
    last_remaining_budget: int | None
    reason_code: int | None
    reason_name: str | None
    reason: str | None
    terminal_kind: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "sample_id": self.sample_id,
            "list_kind": self.list_kind,
            "task_type": self.task_type,
            "source_loan_batch": self.source_batch_id,
            "tier": self.tier,
            "sample_length": self.sample_length,
            "attempt_count": self.attempt_count,
            "last_batch_id": self.last_batch_id,
            "last_batch_index": self.last_batch_index,
            "last_batch_budget": self.last_batch_budget,
            "last_remaining_budget": self.last_remaining_budget,
            "reason_code": self.reason_code,
            "reason_name": self.reason_name,
            "reason": self.reason,
            "terminal_kind": self.terminal_kind,
        }


@dataclass
class CapacityEvent:
    batch_id: str
    batch_index: int
    budget: int
    code: int
    reason_name: str
    reason: str
    min_pending_length: int | None
    pending_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "batch_index": self.batch_index,
            "budget": self.budget,
            "error_code": self.code,
            "error_name": self.reason_name,
            "reason": self.reason,
            "min_pending_sample_length": self.min_pending_length,
            "pending_count": self.pending_count,
        }


@dataclass
class BatchPacking:
    budget: BatchBudget
    segments: list[Segment] = field(default_factory=list)
    used_tokens: int = 0
    capacity_event: CapacityEvent | None = None

    @property
    def sequence_length(self) -> int:
        return sum(seg.length for seg in self.segments)

    def task_mix(self, config: Config) -> dict[str, Any]:
        counts = {tt: 0 for tt in config.task_types}
        tokens = {tt: 0 for tt in config.task_types}
        for seg in self.segments:
            counts[seg.task_type] = counts.get(seg.task_type, 0) + 1
            tokens[seg.task_type] = tokens.get(seg.task_type, 0) + seg.length
        seg_total = len(self.segments) or 1
        tok_total = self.sequence_length or 1
        return {
            "segment_count": len(self.segments),
            "task_type_counts": counts,
            "task_type_token_shares": {
                tt: round(tokens.get(tt, 0) / tok_total, 6) for tt in config.task_types
            },
            "task_type_count_shares": {
                tt: round(counts.get(tt, 0) / seg_total, 6) for tt in config.task_types
            },
            "target_ratio": dict(config.target_ratio),
            "distinct_task_types": sum(1 for tt in config.task_types if counts.get(tt, 0) > 0),
            "is_mixed": sum(1 for tt in config.task_types if counts.get(tt, 0) > 0) >= 2,
        }

    def to_dict(self, config: Config) -> dict[str, Any]:
        return {
            **self.budget.to_dict(),
            "used_tokens": self.used_tokens,
            "remaining_tokens": self.budget.budget - self.used_tokens,
            "sequence_length": self.sequence_length,
            "segment_count": len(self.segments),
            "within_budget": self.used_tokens <= self.budget.budget,
            "capacity_event": self.capacity_event.to_dict() if self.capacity_event else None,
            "task_mix": self.task_mix(config),
            "segments": [seg.to_dict() for seg in self.segments],
        }


@dataclass
class PackingResult:
    batches: list[BatchPacking]
    events: list[AttemptEvent]
    dropped: list[UnpackedRecord]
    deferred: list[UnpackedRecord]
    capacity_events: list[CapacityEvent]
    samples_by_id: dict[str, Sample]
    max_plan_budget: int

    @property
    def placed_sample_ids(self) -> list[str]:
        ids: list[str] = []
        for batch in self.batches:
            ids.extend(seg.sample_id for seg in batch.segments)
        return ids

    def coverage_check(self) -> dict[str, Any]:
        placed = set(self.placed_sample_ids)
        dropped_ids = {r.sample_id for r in self.dropped}
        deferred_ids = {r.sample_id for r in self.deferred}
        all_ids = set(self.samples_by_id)
        overlap_dp = dropped_ids & deferred_ids
        overlap_pd = placed & dropped_ids
        overlap_pf = placed & deferred_ids
        union = placed | dropped_ids | deferred_ids
        return {
            "total_valid_samples": len(all_ids),
            "placed": len(placed),
            "dropped_terminal": len(dropped_ids),
            "deferred_pending": len(deferred_ids),
            "lists_disjoint": not (overlap_dp or overlap_pd or overlap_pf),
            "covers_all_unpacked": (dropped_ids | deferred_ids) == (all_ids - placed),
            "covers_all_valid": union == all_ids,
            "duplicate_placed_segments": len(self.placed_sample_ids) != len(placed),
            "overlap_dropped_deferred": sorted(overlap_dp),
            "missing_ids": sorted(all_ids - union),
        }

    def summary(self, config: Config) -> dict[str, Any]:
        coverage = self.coverage_check()
        reason_stats: dict[str, int] = {}
        for event in self.events:
            key = f"{event.reason_name}"
            reason_stats[key] = reason_stats.get(key, 0) + 1
        mixed_batches = sum(1 for batch in self.batches if batch.task_mix(config)["is_mixed"])
        nonempty_batches = sum(1 for batch in self.batches if batch.segments)
        return {
            "batch_count": len(self.batches),
            "nonempty_batch_count": nonempty_batches,
            "mixed_task_batch_count": mixed_batches,
            "capacity_warning_count": len(self.capacity_events),
            "attempt_event_count": len(self.events),
            "failure_reason_event_stats": reason_stats,
            "max_plan_budget": self.max_plan_budget,
            "max_attempts": config.max_attempts,
            **coverage,
        }

    def to_report_dict(self, config: Config) -> dict[str, Any]:
        return {
            "summary": self.summary(config),
            "batches": [batch.to_dict(config) for batch in self.batches],
            "attempt_events": [event.to_dict() for event in self.events],
            "dropped_samples": [r.to_dict() for r in self.dropped],
            "deferred_samples": [r.to_dict() for r in self.deferred],
            "capacity_events": [event.to_dict() for event in self.capacity_events],
            "coverage": self.coverage_check(),
        }


def _failure(
    sample: Sample,
    batch: BatchBudget,
    attempt_index: int,
    remaining: int,
    code: int,
    reason: str,
    *,
    permanent: bool,
    retry_exhausted: bool,
    event_seq: int,
) -> tuple[AttemptEvent, UnpackedRecord | None]:
    terminal = permanent or retry_exhausted
    if permanent:
        terminal_kind = "PERMANENT_OVERSIZE"
    elif retry_exhausted:
        terminal_kind = ec.REASON_RETRY_EXHAUSTED
    else:
        terminal_kind = None
    event = AttemptEvent(
        sample_id=sample.sample_id,
        batch_id=batch.batch_id,
        batch_index=batch.batch_index,
        attempt_index=attempt_index,
        reason_code=code,
        reason_name=ec.code_name(code),
        reason=reason,
        batch_budget=batch.budget,
        remaining_budget=remaining,
        sample_length=sample.length,
        outcome=ec.OUTCOME_DROPPED if terminal else ec.OUTCOME_DEFERRED,
        terminal_kind=terminal_kind,
        event_seq=event_seq,
    )
    record: UnpackedRecord | None = None
    if terminal:
        record = UnpackedRecord(
            sample_id=sample.sample_id,
            list_kind=ec.LIST_DROPPED,
            task_type=sample.task_type,
            source_batch_id=sample.source_batch_id,
            tier=sample.tier,
            sample_length=sample.length,
            attempt_count=attempt_index,
            last_batch_id=batch.batch_id,
            last_batch_index=batch.batch_index,
            last_batch_budget=batch.budget,
            last_remaining_budget=remaining,
            reason_code=code,
            reason_name=ec.code_name(code),
            reason=reason,
            terminal_kind=terminal_kind,
        )
    return event, record


def pack_samples(
    samples: list[Sample],
    budgets: list[BatchBudget],
    config: Config,
) -> PackingResult:
    """执行首次适配顺序装箱与延后重试状态机。"""
    config.validate()
    samples_by_id = {sample.sample_id: sample for sample in samples}
    max_plan_budget = max((budget.budget for budget in budgets), default=0)

    pending: list[str] = [sample.sample_id for sample in samples]
    attempt_count: dict[str, int] = {sid: 0 for sid in pending}
    terminal_ids: set[str] = set()
    placed_ids: set[str] = set()

    events: list[AttemptEvent] = []
    dropped: list[UnpackedRecord] = []
    capacity_events: list[CapacityEvent] = []
    batches_out: list[BatchPacking] = []
    event_seq = 0

    for batch_budget in budgets:
        batch_packing = BatchPacking(budget=batch_budget)
        budget_value = batch_budget.budget

        # 预算边界探测：整数预算无法容纳任何当前待装非空样本。
        if pending:
            pending_lengths = [samples_by_id[sid].length for sid in pending]
            min_pending = min(pending_lengths)
            if isinstance(budget_value, bool) or not isinstance(budget_value, int):
                cap = CapacityEvent(
                    batch_id=batch_budget.batch_id,
                    batch_index=batch_budget.batch_index,
                    budget=budget_value,  # type: ignore[arg-type]
                    code=ec.E_BUDGET_INVALID,
                    reason_name=ec.code_name(ec.E_BUDGET_INVALID),
                    reason="BUDGET_NOT_AN_INTEGER",
                    min_pending_length=min_pending,
                    pending_count=len(pending),
                )
            elif budget_value < 0:
                cap = CapacityEvent(
                    batch_id=batch_budget.batch_id,
                    batch_index=batch_budget.batch_index,
                    budget=budget_value,
                    code=ec.E_BUDGET_INVALID,
                    reason_name=ec.code_name(ec.E_BUDGET_INVALID),
                    reason=ec.REASON_BUDGET_NEGATIVE,
                    min_pending_length=min_pending,
                    pending_count=len(pending),
                )
            elif min_pending > budget_value:
                cap = CapacityEvent(
                    batch_id=batch_budget.batch_id,
                    batch_index=batch_budget.batch_index,
                    budget=budget_value,
                    code=ec.E_BUDGET_EMPTY_CAPACITY,
                    reason_name=ec.code_name(ec.E_BUDGET_EMPTY_CAPACITY),
                    reason=ec.REASON_BUDGET_CANNOT_FIT_ANY_SAMPLE,
                    min_pending_length=min_pending,
                    pending_count=len(pending),
                )
            else:
                cap = None
            if cap is not None:
                capacity_events.append(cap)
                batch_packing.capacity_event = cap

        used = 0
        remaining = budget_value if isinstance(budget_value, int) else 0
        segment_index = 0

        # 首次适配扫描：按规范清单顺序遍历当前待装队列。
        for sample_id in list(pending):
            if sample_id in terminal_ids or sample_id in placed_ids:
                continue
            sample = samples_by_id[sample_id]
            attempt_count[sample_id] += 1
            attempt_index = attempt_count[sample_id]
            permanent = sample.length > max_plan_budget
            retry_exhausted = attempt_index >= config.max_attempts

            if not isinstance(budget_value, int) or budget_value < 0:
                # 非法/负预算：不发生任何落段，按预算不可用记录。
                event_seq += 1
                event, record = _failure(
                    sample, batch_budget, attempt_index,
                    remaining=max(remaining, 0),
                    code=ec.E_BUDGET_INVALID,
                    reason=ec.REASON_BUDGET_NEGATIVE
                    if isinstance(budget_value, int)
                    else "BUDGET_NOT_AN_INTEGER",
                    permanent=permanent,
                    retry_exhausted=retry_exhausted,
                    event_seq=event_seq,
                )
            elif sample.length > budget_value:
                # 类别 A：单样本长度超过整批预算。
                event_seq += 1
                event, record = _failure(
                    sample, batch_budget, attempt_index,
                    remaining=remaining,
                    code=ec.E_OVERSIZE,
                    reason=ec.REASON_SAMPLE_EXCEEDS_BATCH_BUDGET,
                    permanent=permanent,
                    retry_exhausted=retry_exhausted,
                    event_seq=event_seq,
                )
            elif sample.length > remaining:
                # 类别 B：整批预算够，但当前剩余预算不足。
                event_seq += 1
                event, record = _failure(
                    sample, batch_budget, attempt_index,
                    remaining=remaining,
                    code=ec.E_REMAINING_INSUFFICIENT,
                    reason=ec.REASON_REMAINING_BUDGET_INSUFFICIENT,
                    permanent=False,
                    retry_exhausted=retry_exhausted,
                    event_seq=event_seq,
                )
            else:
                segment = Segment(
                    batch_id=batch_budget.batch_id,
                    segment_index=segment_index,
                    sample_id=sample.sample_id,
                    source_batch_id=sample.source_batch_id,
                    task_type=sample.task_type,
                    tier=sample.tier,
                    length=sample.length,
                    start=used,
                    end=used + sample.length,
                )
                batch_packing.segments.append(segment)
                used += sample.length
                remaining -= sample.length
                segment_index += 1
                placed_ids.add(sample_id)
                continue

            events.append(event)
            if record is not None:
                dropped.append(record)
                terminal_ids.add(sample_id)

        batch_packing.used_tokens = used
        batches_out.append(batch_packing)

        # 重建待装队列：保留规范顺序，移除已装批与终态丢弃样本。
        pending = [
            sid
            for sid in pending
            if sid not in placed_ids and sid not in terminal_ids
        ]

    # 所有批次结束后仍在队列中的样本 = 延后待续清单。
    last_event_by_sample: dict[str, AttemptEvent] = {}
    for event in events:
        last_event_by_sample[event.sample_id] = event

    deferred: list[UnpackedRecord] = []
    for sample_id in pending:
        sample = samples_by_id[sample_id]
        last = last_event_by_sample.get(sample_id)
        deferred.append(
            UnpackedRecord(
                sample_id=sample_id,
                list_kind=ec.LIST_DEFERRED,
                task_type=sample.task_type,
                source_batch_id=sample.source_batch_id,
                tier=sample.tier,
                sample_length=sample.length,
                attempt_count=attempt_count[sample_id],
                last_batch_id=last.batch_id if last else None,
                last_batch_index=last.batch_index if last else None,
                last_batch_budget=last.batch_budget if last else None,
                last_remaining_budget=last.remaining_budget if last else None,
                reason_code=last.reason_code if last else None,
                reason_name=last.reason_name if last else None,
                reason=last.reason if last else None,
                terminal_kind=None,
            )
        )

    return PackingResult(
        batches=batches_out,
        events=events,
        dropped=dropped,
        deferred=deferred,
        capacity_events=capacity_events,
        samples_by_id=samples_by_id,
        max_plan_budget=max_plan_budget,
    )
