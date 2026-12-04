from dataclasses import dataclass, field
from typing import Any

from . import constants as C
from .events import sorted_events
from .ownership import (
    CandidateEvaluation,
    OwnershipEngine,
    TimelineSegment,
    build_ownership_timeline,
    build_switch_windows,
    unowned_duration_seconds,
)
from .tasks import TaskManifest, build_idempotency_key


@dataclass
class KernelResult:
    events: list[dict[str, Any]]
    requests: list[dict[str, Any]]
    receipts: list[dict[str, Any]]
    decisions: list[dict[str, Any]]
    interceptions: list[dict[str, Any]]
    idempotency_keys: list[dict[str, Any]]
    executions: list[dict[str, Any]]
    candidate_rows: list[dict[str, Any]]
    timeline: dict[str, list[TimelineSegment]]
    windows: list[Any]
    summary: list[dict[str, Any]]
    issues: list[str] = field(default_factory=list)


def _candidate_row(
    evaluation: CandidateEvaluation,
    context: str,
    request_id: str | None = None,
) -> dict[str, Any]:
    return {
        "shard_key": evaluation.shard_key,
        "evaluated_at": evaluation.evaluated_at,
        "context": context,
        "request_id": request_id,
        "node_id": evaluation.node_id,
        "rank": evaluation.rank,
        "priority": evaluation.priority,
        "alive": int(evaluation.alive),
        "supports_shard": int(evaluation.supports_shard),
        "included": int(evaluation.included),
        "decision": evaluation.decision,
        "reason": evaluation.reason,
        "evidence_json": evaluation.evidence,
    }


def _classify_ownership_rejection(
    request: dict[str, Any],
    evaluation: Any,
    windows: list[Any],
) -> tuple[str, str]:
    if request.get("task") is None:
        return C.REASON_UNKNOWN_TASK, "请求中的任务编号无法在有效任务清单中匹配"

    candidate = next(
        (item for item in evaluation.candidates if item.node_id == request["node_id"]),
        None,
    )
    if candidate is None:
        return C.REASON_NODE_UNKNOWN, f"提交节点 {request['node_id']} 没有节点存活事件依据"
    if not candidate.alive:
        return C.REASON_NODE_DOWN, candidate.reason
    if not candidate.supports_shard:
        return C.REASON_NOT_DECLARED, candidate.reason

    moment = request["time"]
    if evaluation.state == "unowned":
        return evaluation.reason_code, evaluation.reason_detail

    active_old_window = next(
        (
            window
            for window in windows
            if window.shard_key == request["shard_key"]
            and window.start_time <= moment < window.end_time
            and request["node_id"] == window.old_node_id
        ),
        None,
    )
    if active_old_window is not None:
        return (
            C.REASON_OLD_FROZEN_IN_WINDOW,
            f"新主 {active_old_window.new_node_id} 的租约代数 "
            f"{active_old_window.new_lease.generation} 已在 {active_old_window.start_time} 生效，"
            f"旧主 {request['node_id']} 执行资格冻结；切换窗口 "
            f"[{active_old_window.start_time},{active_old_window.end_time})",
        )

    past_windows = [
        window
        for window in windows
        if window.shard_key == request["shard_key"]
        and request["node_id"] == window.old_node_id
        and moment >= window.end_time
    ]
    if past_windows:
        window = max(past_windows, key=lambda item: item.end_time)
        return (
            C.REASON_OLD_OUTSIDE_WINDOW,
            f"旧主 {request['node_id']} 的切换窗口为 [{window.start_time},{window.end_time})，"
            f"请求时刻 {moment} 已在窗口外；新主 {window.new_node_id} 持有更高代数租约，资格已失效",
        )

    return C.REASON_NOT_CURRENT_OWNER, evaluation.reason_detail


def build_summary_rows(
    shard_keys: list[str],
    decisions: list[dict[str, Any]],
    executions: list[dict[str, Any]],
    timeline: dict[str, list[TimelineSegment]],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for shard_key in sorted(set(shard_keys)):
        shard_decisions = [item for item in decisions if item["shard_key"] == shard_key]
        shard_executions = [item for item in executions if item["shard_key"] == shard_key]
        success_count = len(shard_executions)
        duplicate_count = sum(
            1 for item in shard_decisions if item["decision"] == C.DECISION_DUPLICATE
        )
        switch_count = sum(
            1 for item in shard_decisions if item["decision"] == C.DECISION_SWITCH_LOSER
        )
        ownership_count = sum(
            1 for item in shard_decisions if item["decision"] == C.DECISION_OWNERSHIP_REJECTED
        )
        segments = timeline.get(shard_key, [])
        unowned_seconds = unowned_duration_seconds(segments)
        observation_seconds = sum(
            max(0, segment.end_time - segment.start_time)
            for segment in segments
            if segment.end_time is not None
        )
        rows.append(
            {
                "shard_key": shard_key,
                "request_total": len(shard_decisions),
                "success_count": success_count,
                "duplicate_blocked_count": duplicate_count,
                "switch_collision_blocked_count": switch_count,
                "qualification_rejected_count": ownership_count + switch_count,
                "ownership_rejected_count": ownership_count,
                "accepted_count": sum(1 for item in shard_decisions if item["decision"] == C.DECISION_ADMITTED),
                "pending_count": sum(
                    1
                    for item in shard_decisions
                    if item["decision"] == C.DECISION_ADMITTED and item["exec_status"] == "pending"
                ),
                "failed_count": sum(
                    1
                    for item in shard_decisions
                    if item["decision"] == C.DECISION_ADMITTED and item["exec_status"] == "failed"
                ),
                "unowned_duration_seconds": unowned_seconds,
                "observed_duration_seconds": observation_seconds,
                "timeline_segment_count": len(segments),
            }
        )

    total = {
        "shard_key": "__ALL__",
        "request_total": sum(row["request_total"] for row in rows),
        "success_count": sum(row["success_count"] for row in rows),
        "duplicate_blocked_count": sum(row["duplicate_blocked_count"] for row in rows),
        "switch_collision_blocked_count": sum(row["switch_collision_blocked_count"] for row in rows),
        "qualification_rejected_count": sum(row["qualification_rejected_count"] for row in rows),
        "ownership_rejected_count": sum(row["ownership_rejected_count"] for row in rows),
        "accepted_count": sum(row["accepted_count"] for row in rows),
        "pending_count": sum(row["pending_count"] for row in rows),
        "failed_count": sum(row["failed_count"] for row in rows),
        "unowned_duration_seconds": sum(row["unowned_duration_seconds"] for row in rows),
        "observed_duration_seconds": sum(row["observed_duration_seconds"] for row in rows),
        "timeline_segment_count": sum(row["timeline_segment_count"] for row in rows),
    }
    return rows + [total]


def adjudicate(
    manifest: TaskManifest,
    raw_events: list[dict[str, Any]],
    observation_start: int = 0,
    observation_end: int | None = None,
    interval_boundary: str = "half_open",
) -> KernelResult:
    events = sorted_events(raw_events)
    issues: list[str] = []

    request_events = [event for event in events if event.get("type") == C.EVENT_REQUEST]
    receipt_events = [event for event in events if event.get("type") == C.EVENT_RECEIPT]

    requests: list[dict[str, Any]] = []
    request_by_id: dict[str, dict[str, Any]] = {}
    for order_index, event in enumerate(request_events):
        request_id = str(event["request_id"])
        shard_key = str(event.get("shard_key", "") or "")
        task_id = str(event["task_id"])
        task = manifest.lookup(shard_key, task_id) if shard_key else None
        if task is None:
            matches = manifest.lookup_by_task_id(task_id)
            if len(matches) == 1:
                task = matches[0]
                shard_key = task.shard_key
            elif len(matches) > 1:
                issues.append(f"请求 {request_id} 的任务编号 {task_id} 跨分片重复且未指定分片键")

        exec_seq = event["exec_seq"]
        request = {
            "request_id": request_id,
            "event_id": str(event.get("event_id", "")),
            "seq": int(event.get("seq", order_index)),
            "time": int(event["time"]),
            "task_id": task_id,
            "shard_key": task.shard_key if task else shard_key,
            "exec_seq": exec_seq,
            "idempotency_key": build_idempotency_key(
                task.idempotency_prefix if task else event.get("idempotency_prefix", "UNKNOWN"),
                task_id,
                exec_seq,
            ),
            "node_id": str(event["node_id"]),
            "task": task,
            "expected": event.get("expected"),
            "raw_event": event,
        }
        requests.append(request)
        request_by_id[request_id] = request

    receipts: list[dict[str, Any]] = []
    receipt_by_id: dict[str, dict[str, Any]] = {}
    for event in receipt_events:
        receipt_id = str(event["receipt_id"])
        request_id = str(event["request_id"])
        request = request_by_id.get(request_id)
        receipt = {
            "receipt_id": receipt_id,
            "event_id": str(event.get("event_id", "")),
            "seq": int(event.get("seq", 0)),
            "time": int(event["time"]),
            "request_id": request_id,
            "receipt_no": str(event.get("receipt_no", receipt_id)),
            "status": str(event.get("status", C.SUCCESS)),
            "node_id": str(event.get("node_id") or (request["node_id"] if request else "")),
            "idempotency_key": request["idempotency_key"] if request else str(event.get("idempotency_key", "")),
            "shard_key": request["shard_key"] if request else str(event.get("shard_key", "")),
            "raw_event": event,
        }
        receipts.append(receipt)
        receipt_by_id[receipt_id] = receipt
        if request is None:
            issues.append(f"回执 {receipt_id} 引用了不存在的请求 {request_id}")

    shard_keys = sorted(
        {task.shard_key for task in manifest.tasks}
        | {request["shard_key"] for request in requests if request["shard_key"]}
    )
    engine, timeline, timeline_evaluations = build_ownership_timeline(
        events,
        shard_keys,
        observation_start=observation_start,
        observation_end=observation_end,
        interval_boundary=interval_boundary,
    )
    windows = build_switch_windows(events)

    groups: dict[tuple[str, str, int, int], list[dict[str, Any]]] = {}
    request_window: dict[str, Any] = {}
    for request in requests:
        moment = request["time"]
        for window in windows:
            if (
                window.shard_key == request["shard_key"]
                and window.start_time <= moment < window.end_time
                and request["node_id"] in {window.old_node_id, window.new_node_id}
            ):
                group_key = (
                    window.shard_key,
                    request["idempotency_key"],
                    window.start_time,
                    window.end_time,
                )
                groups.setdefault(group_key, []).append(request)
                request_window[request["request_id"]] = window

    arbitration: dict[str, dict[str, Any]] = {}
    for group_key, members in groups.items():
        shard_key, idempotency_key, window_start, window_end = group_key
        window = next(
            (
                item
                for item in windows
                if item.shard_key == shard_key
                and item.start_time == window_start
                and item.end_time == window_end
            ),
            None,
        )
        if window is None:
            continue
        member_nodes = {member["node_id"] for member in members}
        if window.old_node_id not in member_nodes or window.new_node_id not in member_nodes:
            continue

        def winner_sort_key(member: dict[str, Any]) -> tuple[int, int, int, int]:
            evaluation = engine.evaluate(member["shard_key"], member["time"])
            current_owner = (
                evaluation.state == "primary"
                and evaluation.owner is not None
                and evaluation.owner.node_id == member["node_id"]
            )
            return (
                0 if current_owner else 1,
                0 if member["node_id"] == window.new_node_id else 1,
                member["time"],
                member["seq"],
            )

        winner = min(members, key=winner_sort_key)
        for member in members:
            is_winner = member["request_id"] == winner["request_id"]
            arbitration[member["request_id"]] = {
                "outcome": "winner" if is_winner else "loser",
                "group_key": group_key,
                "window_start": window.start_time,
                "window_end": window.end_time,
                "winner_request_id": winner["request_id"],
                "winner_node_id": winner["node_id"],
                "winner_time": winner["time"],
                "idempotency_key": idempotency_key,
                "old_node_id": window.old_node_id,
                "new_node_id": window.new_node_id,
            }

    candidate_rows: list[dict[str, Any]] = []
    for moment, shard_key, evaluation, context in timeline_evaluations:
        for candidate in evaluation.candidates:
            candidate_rows.append(_candidate_row(candidate, context))

    decisions: list[dict[str, Any]] = []
    interceptions: list[dict[str, Any]] = []
    idempotency_keys: list[dict[str, Any]] = []
    executions: list[dict[str, Any]] = []
    executed_keys: dict[str, dict[str, Any]] = {}
    decision_by_id: dict[str, dict[str, Any]] = {}

    for event in events:
        event_type = event.get("type")
        if event_type == C.EVENT_REQUEST:
            request = request_by_id[str(event["request_id"])]
            evaluation = engine.evaluate(request["shard_key"], request["time"])
            for candidate in evaluation.candidates:
                candidate_rows.append(
                    _candidate_row(candidate, "request", request["request_id"])
                )

            key = request["idempotency_key"]
            first_execution = executed_keys.get(key)
            arbitration_info = arbitration.get(request["request_id"])
            decision: dict[str, Any] = {
                "request_id": request["request_id"],
                "event_id": request["event_id"],
                "arrival_time": request["time"],
                "seq": request["seq"],
                "shard_key": request["shard_key"],
                "task_id": request["task_id"],
                "exec_seq": request["exec_seq"],
                "idempotency_key": key,
                "submit_node_id": request["node_id"],
                "idem_check": C.IDEM_DUPLICATE if first_execution else C.IDEM_NEW,
                "idem_hit": int(first_execution is not None),
                "first_execution_node_id": first_execution["first_node_id"] if first_execution else None,
                "first_execution_time": first_execution["first_time"] if first_execution else None,
                "first_receipt_id": first_execution["first_receipt_id"] if first_execution else None,
                "first_receipt_no": first_execution["first_receipt_no"] if first_execution else None,
                "decision": None,
                "decision_reason_code": None,
                "decision_reason_detail": None,
                "block_type": None,
                "block_category": None,
                "arbitration_type": None,
                "switch_window_start": None,
                "switch_window_end": None,
                "winner_request_id": None,
                "winner_node_id": None,
                "evaluated_owner_node_id": evaluation.owner.node_id if evaluation.owner else None,
                "evaluated_generation": evaluation.owner.lease.generation if evaluation.owner else None,
                "exec_status": "not_executed",
                "receipt_id": None,
                "receipt_no": None,
                "executed_time": None,
            }

            if first_execution is not None:
                decision["decision"] = C.DECISION_DUPLICATE
                decision["decision_reason_code"] = C.REASON_DUPLICATE_EXECUTED
                decision["decision_reason_detail"] = (
                    f"幂等键 {key} 已由请求 {first_execution['first_request_id']} "
                    f"在逻辑时刻 {first_execution['first_time']} 经节点 "
                    f"{first_execution['first_node_id']} 的回执 {first_execution['first_receipt_no']} 确认"
                )
                decision["block_type"] = C.BLOCK_DUPLICATE
                decision["block_category"] = C.CATEGORY_IDEMPOTENCY
                interceptions.append(
                    {
                        "request_id": request["request_id"],
                        "interception_type": C.BLOCK_DUPLICATE,
                        "block_category": C.CATEGORY_IDEMPOTENCY,
                        "reason_code": C.REASON_DUPLICATE_EXECUTED,
                        "reason_detail": decision["decision_reason_detail"],
                        "shard_key": request["shard_key"],
                        "idempotency_key": key,
                        "request_time": request["time"],
                        "submit_node_id": request["node_id"],
                        "first_execution_node_id": first_execution["first_node_id"],
                        "first_execution_time": first_execution["first_time"],
                        "first_receipt_id": first_execution["first_receipt_id"],
                        "first_receipt_no": first_execution["first_receipt_no"],
                        "switch_window_start": None,
                        "switch_window_end": None,
                        "winner_request_id": None,
                        "winner_node_id": None,
                        "evidence_json": {
                            "first_execution": first_execution,
                            "request_event_id": request["event_id"],
                        },
                    }
                )
            elif arbitration_info and arbitration_info["outcome"] == "loser":
                decision["decision"] = C.DECISION_SWITCH_LOSER
                decision["decision_reason_code"] = C.REASON_SWITCH_LOSER
                decision["arbitration_type"] = "switch_window_same_key"
                decision["switch_window_start"] = arbitration_info["window_start"]
                decision["switch_window_end"] = arbitration_info["window_end"]
                decision["winner_request_id"] = arbitration_info["winner_request_id"]
                decision["winner_node_id"] = arbitration_info["winner_node_id"]
                decision["decision_reason_detail"] = (
                    f"切换窗口 [{arbitration_info['window_start']},"
                    f"{arbitration_info['window_end']}) 内，同一幂等键 {key} 的仲裁胜出请求为 "
                    f"{arbitration_info['winner_request_id']}（节点 {arbitration_info['winner_node_id']}）；"
                    f"本请求 {request['request_id']}（节点 {request['node_id']}）被拦截"
                )
                decision["block_type"] = C.BLOCK_SWITCH_COLLISION
                decision["block_category"] = C.CATEGORY_QUALIFICATION
                interceptions.append(
                    {
                        "request_id": request["request_id"],
                        "interception_type": C.BLOCK_SWITCH_COLLISION,
                        "block_category": C.CATEGORY_QUALIFICATION,
                        "reason_code": C.REASON_SWITCH_LOSER,
                        "reason_detail": decision["decision_reason_detail"],
                        "shard_key": request["shard_key"],
                        "idempotency_key": key,
                        "request_time": request["time"],
                        "submit_node_id": request["node_id"],
                        "first_execution_node_id": None,
                        "first_execution_time": None,
                        "first_receipt_id": None,
                        "first_receipt_no": None,
                        "switch_window_start": arbitration_info["window_start"],
                        "switch_window_end": arbitration_info["window_end"],
                        "winner_request_id": arbitration_info["winner_request_id"],
                        "winner_node_id": arbitration_info["winner_node_id"],
                        "evidence_json": {
                            "arbitration": arbitration_info,
                            "candidate_sequence": evaluation.candidate_sequence(),
                            "request_event_id": request["event_id"],
                        },
                    }
                )
            else:
                owner_ok = (
                    evaluation.state == "primary"
                    and evaluation.owner is not None
                    and evaluation.owner.node_id == request["node_id"]
                )
                if owner_ok:
                    decision["decision"] = C.DECISION_ADMITTED
                    decision["decision_reason_code"] = "ownership_and_idempotency_passed"
                    decision["decision_reason_detail"] = evaluation.reason_detail
                    decision["exec_status"] = "pending"
                    if arbitration_info and arbitration_info["outcome"] == "winner":
                        decision["arbitration_type"] = "switch_window_same_key"
                        decision["switch_window_start"] = arbitration_info["window_start"]
                        decision["switch_window_end"] = arbitration_info["window_end"]
                        decision["winner_request_id"] = arbitration_info["winner_request_id"]
                        decision["winner_node_id"] = arbitration_info["winner_node_id"]
                else:
                    reason_code, reason_detail = _classify_ownership_rejection(request, evaluation, windows)
                    decision["decision"] = C.DECISION_OWNERSHIP_REJECTED
                    decision["decision_reason_code"] = reason_code
                    decision["decision_reason_detail"] = reason_detail
                    decision["block_type"] = C.BLOCK_OWNERSHIP
                    decision["block_category"] = C.CATEGORY_QUALIFICATION
                    if request["request_id"] in request_window:
                        window = request_window[request["request_id"]]
                        decision["arbitration_type"] = "switch_window_eligibility"
                        decision["switch_window_start"] = window.start_time
                        decision["switch_window_end"] = window.end_time
                    interceptions.append(
                        {
                            "request_id": request["request_id"],
                            "interception_type": C.BLOCK_OWNERSHIP,
                            "block_category": C.CATEGORY_QUALIFICATION,
                            "reason_code": reason_code,
                            "reason_detail": reason_detail,
                            "shard_key": request["shard_key"],
                            "idempotency_key": key,
                            "request_time": request["time"],
                            "submit_node_id": request["node_id"],
                            "first_execution_node_id": None,
                            "first_execution_time": None,
                            "first_receipt_id": None,
                            "first_receipt_no": None,
                            "switch_window_start": decision["switch_window_start"],
                            "switch_window_end": decision["switch_window_end"],
                            "winner_request_id": None,
                            "winner_node_id": None,
                            "evidence_json": {
                                "ownership_evaluation": {
                                    "state": evaluation.state,
                                    "reason_code": evaluation.reason_code,
                                    "reason_time": evaluation.reason_time,
                                    "owner": (
                                        {
                                            "node_id": evaluation.owner.node_id,
                                            "generation": evaluation.owner.lease.generation,
                                            "lease_id": evaluation.owner.lease.lease_id,
                                        }
                                        if evaluation.owner
                                        else None
                                    ),
                                    "candidates": [
                                        {
                                            "node_id": item.node_id,
                                            "rank": item.rank,
                                            "included": item.included,
                                            "decision": item.decision,
                                            "reason": item.reason,
                                        }
                                        for item in evaluation.candidates
                                    ],
                                },
                                "request_event_id": request["event_id"],
                            },
                        }
                    )

            if decision["decision"] != C.DECISION_ADMITTED:
                decision["exec_status"] = "blocked"

            decisions.append(decision)
            decision_by_id[request["request_id"]] = decision

        elif event_type == C.EVENT_RECEIPT:
            receipt = next(item for item in receipts if item["receipt_id"] == str(event["receipt_id"]))
            request = request_by_id.get(receipt["request_id"])
            decision = decision_by_id.get(receipt["request_id"])

            if receipt["status"] == C.SUCCESS:
                key = receipt["idempotency_key"]
                if key not in executed_keys:
                    first = {
                        "idempotency_key": key,
                        "shard_key": receipt["shard_key"],
                        "first_request_id": receipt["request_id"],
                        "first_node_id": receipt["node_id"],
                        "first_time": request["time"] if request else receipt["time"],
                        "first_receipt_id": receipt["receipt_id"],
                        "first_receipt_no": receipt["receipt_no"],
                        "success_time": receipt["time"],
                    }
                    executed_keys[key] = first
                    idempotency_keys.append(dict(first))
                    executions.append(
                        {
                            "request_id": receipt["request_id"],
                            "receipt_id": receipt["receipt_id"],
                            "receipt_no": receipt["receipt_no"],
                            "confirmed_time": receipt["time"],
                            "shard_key": receipt["shard_key"],
                            "idempotency_key": key,
                            "node_id": receipt["node_id"],
                        }
                    )
                if decision is not None:
                    decision["exec_status"] = C.SUCCESS
                    decision["receipt_id"] = receipt["receipt_id"]
                    decision["receipt_no"] = receipt["receipt_no"]
                    decision["executed_time"] = receipt["time"]
                elif request is not None:
                    issues.append(f"回执 {receipt['receipt_id']} 到达时缺少请求裁决记录")
            elif decision is not None:
                decision["exec_status"] = C.FAILED
                decision["receipt_id"] = receipt["receipt_id"]
                decision["receipt_no"] = receipt["receipt_no"]
                decision["executed_time"] = receipt["time"]

    summary = build_summary_rows(shard_keys, decisions, executions, timeline)
    return KernelResult(
        events=events,
        requests=requests,
        receipts=receipts,
        decisions=decisions,
        interceptions=interceptions,
        idempotency_keys=idempotency_keys,
        executions=executions,
        candidate_rows=candidate_rows,
        timeline=timeline,
        windows=windows,
        summary=summary,
        issues=issues,
    )
