"""Release-phase timeline adjudication."""

from __future__ import annotations

from typing import Any

from .model import WindowConfig


def _rate_text(value: float | None) -> str:
    return "N/A" if value is None else f"{value:.4%}"


def _top_batch(
    contributions: list[dict[str, Any]], start: int, end: int
) -> dict[str, Any]:
    grouped: dict[str, dict[str, Any]] = {}
    for contribution in contributions:
        if not (
            int(contribution["window_start"]) >= start
            and int(contribution["window_end"]) <= end
        ):
            continue
        batch_id = contribution["batch_id"]
        item = grouped.setdefault(
            batch_id,
            {
                "batch_id": batch_id,
                "frame_type": contribution["frame_type"],
                "frame_type_label": contribution.get("frame_type_label") or "",
                "consumed_failure_frames": 0,
                "attributed_frames": 0,
            },
        )
        item["consumed_failure_frames"] += int(contribution["attributed_failed_frames"])
        item["attributed_frames"] += int(contribution["attributed_frames"])
    if not grouped:
        return {
            "batch_id": None,
            "frame_type": None,
            "frame_type_label": None,
            "consumed_failure_frames": 0,
            "attributed_frames": 0,
        }
    return sorted(
        grouped.values(),
        key=lambda item: (-item["consumed_failure_frames"], item["batch_id"]),
    )[0]


def evaluate_phases(
    phase_events: list[dict[str, Any]],
    window_rows: list[dict[str, Any]],
    ledger: list[dict[str, Any]],
    contributions: list[dict[str, Any]],
    config: WindowConfig,
    horizon_time: int,
) -> list[dict[str, Any]]:
    events = sorted(
        phase_events, key=lambda event: (event["logical_time"], event["event_id"])
    )
    window_by_id = {row["window_id"]: row for row in window_rows}
    decisions: list[dict[str, Any]] = []

    for index, start_event in enumerate(events):
        start = int(start_event["logical_time"])
        next_event = events[index + 1] if index + 1 < len(events) else None
        end = int(next_event["logical_time"]) if next_event else horizon_time
        if end < start:
            end = start
        if end == start and start_event["action"] == "rollback":
            # A rollback at the horizon is already attached to the preceding interval.
            continue

        if start_event["action"] == "advance":
            phase_id = start_event["phase_id"]
            entry_action = "advance"
            entry_event_id = start_event["event_id"]
        else:
            phase_id = str(start_event.get("target_phase_id") or start_event["phase_id"])
            entry_action = "rollback_recovery"
            entry_event_id = start_event["event_id"]

        terminal_rollback = (
            next_event if next_event is not None and next_event["action"] == "rollback" else None
        )
        decision_phase_id = (
            terminal_rollback["phase_id"] if terminal_rollback else phase_id
        )

        phase_windows = [
            row
            for row in window_rows
            if int(row["start_time"]) >= start and int(row["end_time"]) <= end
        ]
        if not phase_windows:
            phase_windows = [
                row
                for row in window_rows
                if int(row["start_time"]) < end and int(row["end_time"]) > start
            ]

        observed_windows = [row for row in phase_windows if not row["is_empty"]]
        peak_window = max(
            observed_windows,
            key=lambda row: (float(row["failure_rate"]), -row["window_index"]),
            default=None,
        )
        latest_window = observed_windows[-1] if observed_windows else None
        peak_rate = float(peak_window["failure_rate"]) if peak_window else None
        latest_rate = float(latest_window["failure_rate"]) if latest_window else None

        snapshot = None
        for entry in ledger:
            if int(entry["window_end"]) <= end:
                snapshot = entry
        if snapshot is None:
            cumulative = 0
            remaining = config.quota_failed_frames
        else:
            cumulative = int(snapshot["cumulative_consumed"])
            remaining = int(snapshot["remaining_budget"])

        budget_ratio = (
            remaining / config.quota_failed_frames if config.quota_failed_frames > 0 else 0.0
        )
        basis: list[dict[str, Any]] = []
        basis.append(
            {
                "code": "BUDGET_SNAPSHOT",
                "message": f"阶段边界 t={end}：累计消耗 {cumulative} 失败帧，剩余预算 {remaining}",
                "threshold": config.quota_failed_frames,
                "threshold_kind": "quota_failed_frames",
                "window_id": snapshot["window_id"] if snapshot else None,
                "remaining_budget": remaining,
                "value": cumulative,
            }
        )
        basis.append(
            {
                "code": "FAIL_RATE_ROLLBACK_THRESHOLD_CHECK",
                "message": (
                    f"阶段峰值失败帧比 {_rate_text(peak_rate)}，"
                    f"回滚阈值 {config.rollback_fail_rate:.2%}"
                ),
                "threshold": config.rollback_fail_rate,
                "threshold_kind": "failure_rate",
                "window_id": peak_window["window_id"] if peak_window else None,
                "remaining_budget": remaining,
                "value": peak_rate,
                "breached": peak_rate is not None and peak_rate >= config.rollback_fail_rate,
            }
        )
        basis.append(
            {
                "code": "FAIL_RATE_PAUSE_THRESHOLD_CHECK",
                "message": (
                    f"阶段最新失败帧比 {_rate_text(latest_rate)}，"
                    f"暂停阈值 {config.pause_fail_rate:.2%}"
                ),
                "threshold": config.pause_fail_rate,
                "threshold_kind": "failure_rate",
                "window_id": latest_window["window_id"] if latest_window else None,
                "remaining_budget": remaining,
                "value": latest_rate,
                "breached": latest_rate is not None and latest_rate >= config.pause_fail_rate,
            }
        )
        basis.append(
            {
                "code": "BUDGET_RESERVE_CHECK",
                "message": (
                    f"剩余预算占比 {budget_ratio:.2%}，"
                    f"暂停储备阈值 {config.budget_pause_remaining_ratio:.2%}"
                ),
                "threshold": config.budget_pause_remaining_ratio,
                "threshold_kind": "remaining_budget_ratio",
                "window_id": latest_window["window_id"] if latest_window else None,
                "remaining_budget": remaining,
                "value": budget_ratio,
                "breached": budget_ratio <= config.budget_pause_remaining_ratio,
            }
        )

        trigger_threshold: float | int | None = None
        trigger_window_id = None
        rule_code = "WITHIN_THRESHOLDS"
        verdict = "ADVANCE"
        verdict_label = "继续推进"

        if terminal_rollback is not None:
            verdict = "ROLLBACK"
            verdict_label = "回滚"
            rule_code = "EXPLICIT_ROLLBACK_PRIORITY"
            trigger_window_id = peak_window["window_id"] if peak_window else None
            trigger_threshold = (
                config.rollback_fail_rate
                if peak_rate is not None and peak_rate >= config.rollback_fail_rate
                else None
            )
            basis.insert(
                0,
                {
                    "code": "EXPLICIT_ROLLBACK_PRIORITY",
                    "message": (
                        f"回滚事件 {terminal_rollback['event_id']} @t={terminal_rollback['logical_time']} "
                        f"针对阶段 {terminal_rollback['phase_id']}，无条件优先于推进判定；"
                        f"原因：{terminal_rollback.get('reason') or '未填写'}"
                    ),
                    "threshold": None,
                    "threshold_kind": "phase_event_action",
                    "window_id": trigger_window_id,
                    "remaining_budget": remaining,
                    "value": terminal_rollback["event_id"],
                    "rollback_event_id": terminal_rollback["event_id"],
                },
            )
        elif peak_rate is not None and peak_rate >= config.rollback_fail_rate:
            verdict = "ROLLBACK"
            verdict_label = "回滚"
            rule_code = "FAIL_RATE_ROLLBACK_THRESHOLD"
            trigger_threshold = config.rollback_fail_rate
            trigger_window_id = peak_window["window_id"]
            basis.append(
                {
                    "code": rule_code,
                    "message": f"峰值失败帧比达到回滚阈值，触发窗口 {trigger_window_id}",
                    "threshold": config.rollback_fail_rate,
                    "threshold_kind": "failure_rate",
                    "window_id": trigger_window_id,
                    "remaining_budget": remaining,
                    "value": peak_rate,
                }
            )
        elif remaining == 0:
            verdict = "PAUSE_OBSERVE"
            verdict_label = "暂停观察"
            rule_code = "BUDGET_EXACTLY_EXHAUSTED"
            trigger_threshold = 0
            trigger_window_id = latest_window["window_id"] if latest_window else None
            basis.append(
                {
                    "code": rule_code,
                    "message": "预算在阶段边界恰好耗尽；按稳定性规则判定暂停观察，不升级为回滚",
                    "threshold": 0,
                    "threshold_kind": "remaining_budget_frames",
                    "window_id": trigger_window_id,
                    "remaining_budget": remaining,
                    "value": remaining,
                }
            )
        elif latest_rate is not None and latest_rate >= config.pause_fail_rate:
            verdict = "PAUSE_OBSERVE"
            verdict_label = "暂停观察"
            rule_code = "FAIL_RATE_PAUSE_THRESHOLD"
            trigger_threshold = config.pause_fail_rate
            trigger_window_id = latest_window["window_id"]
            basis.append(
                {
                    "code": rule_code,
                    "message": f"最近窗口失败帧比达到暂停阈值，触发窗口 {trigger_window_id}",
                    "threshold": config.pause_fail_rate,
                    "threshold_kind": "failure_rate",
                    "window_id": trigger_window_id,
                    "remaining_budget": remaining,
                    "value": latest_rate,
                }
            )
        elif budget_ratio <= config.budget_pause_remaining_ratio:
            verdict = "PAUSE_OBSERVE"
            verdict_label = "暂停观察"
            rule_code = "BUDGET_RESERVE_LOW"
            trigger_threshold = config.budget_pause_remaining_ratio
            trigger_window_id = latest_window["window_id"] if latest_window else None
            basis.append(
                {
                    "code": rule_code,
                    "message": "剩余预算储备比例过低，暂停观察并触发再分配",
                    "threshold": config.budget_pause_remaining_ratio,
                    "threshold_kind": "remaining_budget_ratio",
                    "window_id": trigger_window_id,
                    "remaining_budget": remaining,
                    "value": budget_ratio,
                }
            )
        else:
            basis.append(
                {
                    "code": "WITHIN_THRESHOLDS",
                    "message": "失败帧比与剩余预算均在继续推进区间",
                    "threshold": config.pause_fail_rate,
                    "threshold_kind": "failure_rate",
                    "window_id": latest_window["window_id"] if latest_window else None,
                    "remaining_budget": remaining,
                    "value": latest_rate,
                }
            )

        top_batch = _top_batch(contributions, start, end)
        decisions.append(
            {
                "run_id": None,
                "segment_id": f"SEG-{index + 1:02d}-{decision_phase_id}",
                "phase_id": decision_phase_id,
                "active_phase_id": phase_id,
                "segment_start": start,
                "segment_end": end,
                "entry_event_id": entry_event_id,
                "entry_action": entry_action,
                "rollback_event_id": terminal_rollback["event_id"] if terminal_rollback else None,
                "rollback_event_time": terminal_rollback["logical_time"] if terminal_rollback else None,
                "verdict": verdict,
                "verdict_label": verdict_label,
                "rule_code": rule_code,
                "trigger_threshold": trigger_threshold,
                "trigger_window_id": trigger_window_id,
                "peak_failure_rate": peak_rate,
                "latest_failure_rate": latest_rate,
                "observed_failure_rate": peak_rate,
                "cumulative_consumed_at_decision": cumulative,
                "remaining_budget_at_decision": remaining,
                "budget_ratio_at_decision": budget_ratio,
                "basis": basis,
                "top_batch": top_batch,
                "max_consumed_batch_id": top_batch["batch_id"],
                "max_consumed_frame_type": top_batch["frame_type"],
                "max_consumed_frame_type_label": top_batch["frame_type_label"],
                "max_consumed_frames": top_batch["consumed_failure_frames"],
            }
        )
    return decisions
