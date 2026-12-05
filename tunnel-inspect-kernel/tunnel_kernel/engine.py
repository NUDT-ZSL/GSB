"""工作流推进内核：按批次重建状态并生成唤醒轨迹。

内核只依赖事件的逻辑时刻与信号类别，不读取真实挂钟；同一输入重复运行
得到完全相同的状态与轨迹。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from .model import (
    BatchState,
    ConditionEvidence,
    KernelResult,
    ParsedDataset,
    Phase,
    ReviewStatus,
    SIGNAL_COMMIT,
    SIGNAL_HANDOVER,
    SIGNAL_SUPPLEMENT,
    TrajectoryStep,
)

RANK_SIGN = 0
RANK_RECEIPT = 1
RANK_SUPPLEMENT = 2


@dataclass
class ReplayItem:
    logical_time: int
    rank: int
    kind: str
    event_id: str
    source_party: str
    arrival_seq: Optional[int]
    detail: dict[str, Any]


def _initial_evidence(condition: str, category: str, pending_text: str) -> ConditionEvidence:
    return ConditionEvidence(
        condition=condition,
        signal_category=category,
        satisfied=False,
        basis=pending_text,
    )


def _append_step(
    state: BatchState,
    logical_time: int,
    event_id: str,
    signal_kind: str,
    wake_basis: str,
    source_party: str,
    state_before: str,
    state_after: str,
    arrival_seq: Optional[int] = None,
    signal_category: Optional[str] = None,
    tie_group: Optional[str] = None,
    tie_adjudication: Optional[str] = None,
    note: str = "",
) -> TrajectoryStep:
    step = TrajectoryStep(
        step_no=len(state.trajectory) + 1,
        logical_time=logical_time,
        event_id=event_id,
        signal_kind=signal_kind,
        wake_basis=wake_basis,
        source_party=source_party,
        state_before=state_before,
        state_after=state_after,
        arrival_seq=arrival_seq,
        signal_category=signal_category,
        tie_group=tie_group,
        tie_adjudication=tie_adjudication,
        note=note,
    )
    state.trajectory.append(step)
    return step


def _refresh(state: BatchState, event_time: int) -> None:
    state.current_waiting = []
    if not state.handover.satisfied:
        state.current_waiting.append(SIGNAL_HANDOVER)
    if not state.commit.satisfied:
        state.current_waiting.append(SIGNAL_COMMIT)
    for category in state.current_waiting:
        if category not in state.waiting_history:
            state.waiting_history.append(category)

    if state.handover.satisfied and state.commit.satisfied:
        state.phase = Phase.READY_FOR_REVIEW.value
        state.review_status = ReviewStatus.QUEUED.value
        if state.ready_logical_time is None:
            state.ready_logical_time = event_time
    elif state.handover.satisfied:
        state.phase = Phase.HANDOVER_CONFIRMED.value
        state.review_status = (
            ReviewStatus.TIMEOUT_SUSPENDED.value if state.timeout else ReviewStatus.BLOCKED.value
        )
    elif state.commit.satisfied:
        state.phase = Phase.UPLOAD_COMMITTED.value
        state.review_status = (
            ReviewStatus.TIMEOUT_SUSPENDED.value if state.timeout else ReviewStatus.BLOCKED.value
        )
    else:
        state.phase = Phase.CREATED.value
        state.review_status = (
            ReviewStatus.TIMEOUT_SUSPENDED.value if state.timeout else ReviewStatus.BLOCKED.value
        )


def _scan_timeout(state: BatchState, at_time: int, limit: int) -> None:
    if state.is_ready() or state.timeout:
        return
    elapsed = at_time - state.first_suspend_logical_time
    if elapsed <= limit:
        return
    state.timeout = True
    state.timeout_due_time = state.first_suspend_logical_time + limit + 1
    state.timeout_observed_time = at_time
    state.timeout_missing = list(state.current_waiting)
    before = state.composite_state()
    state.review_status = ReviewStatus.TIMEOUT_SUSPENDED.value
    after = state.composite_state()
    missing_text = "、".join(state.timeout_missing) or "无"
    _append_step(
        state,
        logical_time=at_time,
        event_id=f"TIMEOUT:{state.batch_uid}",
        signal_kind="TIMEOUT",
        wake_basis=(
            f"逻辑等待时长 {elapsed} 个时刻单位超过配置上限 {limit}（超时判定基于逻辑时刻差，"
            "与真实挂钟无关），复核步骤触发超时挂起"
        ),
        source_party="内核超时扫描器",
        state_before=before,
        state_after=after,
        signal_category=",".join(state.timeout_missing),
        note=f"超时应判时刻(首次挂起+上限+1)={state.timeout_due_time}；缺失信号：{missing_text}",
    )


def _tie_ticks(items: list[ReplayItem]) -> set[int]:
    by_tick: dict[int, set[str]] = {}
    for item in items:
        by_tick.setdefault(item.logical_time, set()).add(item.kind)
    return {tick for tick, kinds in by_tick.items() if "SIGN" in kinds and "RECEIPT" in kinds}


def _apply_item(state: BatchState, item: ReplayItem, tie: bool) -> None:
    before = state.composite_state()
    tie_group = f"TIE@{item.logical_time}" if tie else None
    tie_note: Optional[str] = None
    if tie and item.kind == "SIGN":
        tie_note = "同刻裁决：交接签署与回执逻辑时刻相同，交接签署优先应用"
        state.tie_adjudicated = True
    elif tie and item.kind == "RECEIPT":
        tie_note = "同刻裁决：交接签署已优先应用，回执于同一逻辑时刻随后应用"
        state.tie_adjudicated = True

    if item.kind == "SIGN":
        state.handover = ConditionEvidence(
            condition="handover_confirmed",
            signal_category=SIGNAL_HANDOVER,
            satisfied=True,
            event_id=item.event_id,
            logical_time=item.logical_time,
            source_party=item.source_party,
            basis=(
                f"交接签署事件 {item.event_id} 于逻辑时刻 {item.logical_time} 由 "
                f"{item.source_party} 签署，交接已确认"
            ),
        )
        wake = f"交接签署信号到达（{item.event_id}），独立求值条件「交接已确认」为真"
        category = SIGNAL_HANDOVER
    elif item.kind == "RECEIPT":
        transaction_id = item.detail.get("transaction_id", "未知事务")
        state.commit = ConditionEvidence(
            condition="upload_committed",
            signal_category=SIGNAL_COMMIT,
            satisfied=True,
            event_id=item.event_id,
            logical_time=item.logical_time,
            source_party=item.source_party,
            basis=(
                f"上传事务提交回执 {item.event_id}（事务号 {transaction_id}）于逻辑时刻 "
                f"{item.logical_time} 经 {item.source_party} 确认提交"
            ),
        )
        wake = f"上传提交回执到达（{item.event_id}，事务 {transaction_id}），独立求值条件「事务已提交」为真"
        category = SIGNAL_COMMIT
    else:
        state.supplement_count += 1
        for material_id in item.detail.get("item_ids", []):
            if material_id not in state.added_material_ids:
                state.added_material_ids.append(material_id)
        wake = (
            f"补传资料 {item.event_id} 到达，新增/更新资料 "
            f"{len(item.detail.get('item_ids', []))} 项；该事件不直接满足双条件，"
            "仅更新资料版本并记录等待轨迹"
        )
        category = SIGNAL_SUPPLEMENT

    state.applied_event_ids.append(item.event_id)
    _refresh(state, item.logical_time)
    after = state.composite_state()
    _append_step(
        state,
        logical_time=item.logical_time,
        event_id=item.event_id,
        signal_kind=item.kind,
        wake_basis=wake,
        source_party=item.source_party,
        state_before=before,
        state_after=after,
        arrival_seq=item.arrival_seq,
        signal_category=category,
        tie_group=tie_group,
        tie_adjudication=tie_note,
        note=item.detail.get("note", ""),
    )


def _wait_observation(state: BatchState, at_time: int) -> None:
    state.wait_observations.append(
        {
            "logical_time": at_time,
            "current_waiting": list(state.current_waiting),
            "phase": state.phase,
            "review_status": state.review_status,
        }
    )


def run_kernel(
    dataset: ParsedDataset,
    timeout_limit: Optional[int] = None,
    horizon: Optional[int] = None,
    only_uids: Optional[set[str] | list[str]] = None,
    include_supplements: bool = True,
) -> KernelResult:
    limit = timeout_limit if timeout_limit is not None else dataset.config.get("timeout_limit")
    if limit is None:
        raise ValueError("必须提供 timeout_limit（命令行 --timeout 或数据集配置）")
    limit = int(limit)
    run_horizon = int(horizon if horizon is not None else dataset.horizon)
    allowed = set(only_uids) if only_uids is not None else None

    states: dict[str, BatchState] = {}
    for uid, manifest in dataset.manifests.items():
        if allowed is not None and uid not in allowed:
            continue
        state = BatchState(
            manifest=manifest,
            first_suspend_logical_time=manifest.created_logical_time,
            handover=_initial_evidence(
                "handover_confirmed", SIGNAL_HANDOVER,
                "尚未收到本批次有效的交接签署事件",
            ),
            commit=_initial_evidence(
                "upload_committed", SIGNAL_COMMIT,
                "尚未收到本批次有效的上传事务提交回执",
            ),
            current_waiting=[SIGNAL_HANDOVER, SIGNAL_COMMIT],
            waiting_history=[SIGNAL_HANDOVER, SIGNAL_COMMIT],
        )
        states[uid] = state
        _append_step(
            state,
            logical_time=manifest.created_logical_time,
            event_id=f"MANIFEST:{uid}",
            signal_kind="WORKFLOW_INIT",
            wake_basis=(
                f"资料清单 {manifest.manifest_id or 'MANIFEST'} 解析通过，按终端标识 "
                f"{manifest.terminal_id} 与批次号 {manifest.batch_no} 建立工作流实例；"
                "双条件均未满足，复核步骤首次挂起"
            ),
            source_party="资料清单解析器",
            state_before="UNREGISTERED:—",
            state_after=state.composite_state(Phase.CREATED.value, ReviewStatus.BLOCKED.value),
        )
        _wait_observation(state, manifest.created_logical_time)

    items_by_uid: dict[str, list[ReplayItem]] = {uid: [] for uid in states}
    for event in dataset.sign_events:
        if event.batch_uid in states:
            items_by_uid[event.batch_uid].append(
                ReplayItem(
                    event.logical_time, RANK_SIGN, "SIGN", event.event_id,
                    event.source_party, event.arrival_seq, dict(event.payload),
                )
            )
    for event in dataset.receipt_events:
        if event.batch_uid in states:
            items_by_uid[event.batch_uid].append(
                ReplayItem(
                    event.logical_time, RANK_RECEIPT, "RECEIPT", event.event_id,
                    event.source_party, event.arrival_seq, dict(event.payload),
                )
            )
    if include_supplements:
        for supplement in dataset.supplements:
            if supplement.batch_uid in states:
                items_by_uid[supplement.batch_uid].append(
                    ReplayItem(
                        supplement.logical_time, RANK_SUPPLEMENT, "SUPPLEMENT",
                        supplement.supplement_id, supplement.source_party, supplement.arrival_seq,
                        {
                            "item_ids": [item.item_id for item in supplement.items],
                            "note": supplement.note,
                            "updated_resource_ids": list(supplement.updated_resource_ids),
                        },
                    )
                )

    for uid, state in states.items():
        items = sorted(items_by_uid[uid], key=lambda item: (item.logical_time, item.rank))
        tie_ticks = _tie_ticks(items)
        ticks = sorted({item.logical_time for item in items})
        for tick in ticks:
            _scan_timeout(state, tick, limit)
            for item in (item for item in items if item.logical_time == tick):
                _apply_item(state, item, tick in tie_ticks)
            _wait_observation(state, tick)
        _scan_timeout(state, run_horizon, limit)
        _wait_observation(state, run_horizon)
        _refresh(state, state.ready_logical_time or run_horizon)

    return KernelResult(
        timeout_limit=limit,
        horizon=run_horizon,
        states=states,
        rejections=list(dataset.rejections),
        accepted_sign_count=len(dataset.sign_events),
        accepted_receipt_count=len(dataset.receipt_events),
        accepted_supplement_count=len(dataset.supplements),
    )


def review_queue(result: KernelResult) -> list[BatchState]:
    ready = [state for state in result.states.values() if state.is_ready() and state.ready_logical_time is not None]
    return sorted(ready, key=lambda state: (state.ready_logical_time, state.batch_uid))


def timeout_advisory(state: BatchState) -> dict[str, Any]:
    missing = list(state.timeout_missing) or list(state.current_waiting)
    scope = [
        {
            "item_id": material.item_id,
            "kind": material.kind,
            "name": material.name,
            "mileage": material.mileage,
            "resource_ids": list(material.resource_ids),
        }
        for material in state.manifest.materials
    ]
    handover_required = SIGNAL_HANDOVER in missing
    observed = state.timeout_observed_time or state.first_suspend_logical_time
    return {
        "batch_uid": state.batch_uid,
        "missing_signal_categories": missing,
        "suggested_reupload_scope": scope,
        "suggested_handover_resign_logical_time": observed + 1 if handover_required else None,
        "handover_resign_required": handover_required,
        "next_available_logical_tick": observed + 1,
        "timeout_due_time": state.timeout_due_time,
        "timeout_observed_time": state.timeout_observed_time,
    }


def diff_snapshots(before: dict[str, Any], after: dict[str, Any], path: str = "") -> list[dict[str, Any]]:
    differences: list[dict[str, Any]] = []
    if isinstance(before, dict) and isinstance(after, dict):
        for key in sorted(set(before) | set(after)):
            child_path = f"{path}.{key}" if path else str(key)
            if key not in before:
                differences.append({"path": child_path, "before": "<缺失>", "after": after[key]})
            elif key not in after:
                differences.append({"path": child_path, "before": before[key], "after": "<缺失>"})
            else:
                differences.extend(diff_snapshots(before[key], after[key], child_path))
    elif isinstance(before, list) and isinstance(after, list):
        if len(before) != len(after):
            differences.append({"path": f"{path}[length]", "before": len(before), "after": len(after)})
        for index, (left, right) in enumerate(zip(before, after)):
            differences.extend(diff_snapshots(left, right, f"{path}[{index}]"))
    elif before != after:
        differences.append({"path": path or "<root>", "before": before, "after": after})
    return differences
