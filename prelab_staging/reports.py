"""Diagnostic report construction and file export."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .persistence import write_json_atomic, write_text_atomic


REPORT_FILES = (
    "summary.json",
    "normalized_policies.json",
    "normalized_messages.json",
    "buckets.json",
    "publications.json",
    "batch_ledgers.json",
    "switch_diffs.json",
    "boundary_checks.json",
    "evictions.json",
    "decisions.json",
    "message_audit.json",
)


def _clean_policy_model(state: dict[str, Any]) -> dict[str, Any]:
    model = state["policy_model"]
    return {
        "schema_version": model["schema_version"],
        "logical_time_unit": model["logical_time_unit"],
        "global_defaults": model["global_defaults"],
        "policies": model["policies"],
        "initial_policies": model["initial_policies"],
        "switches": model["switches"],
    }


def _clean_messages(state: dict[str, Any]) -> dict[str, Any]:
    model = state["message_model"]
    events = []
    for event in model["events"]:
        events.append(
            {
                key: value
                for key, value in event.items()
                if key not in {"raw"}
            }
        )
    return {
        "schema_version": model["schema_version"],
        "logical_time_unit": model["logical_time_unit"],
        "application_count": model["application_count"],
        "completion_count": model["completion_count"],
        "events": events,
    }


def _publication_report(state: dict[str, Any]) -> dict[str, Any]:
    entries = []
    for entry in state["ready"]:
        entries.append(
            {
                key: entry[key]
                for key in (
                    "publish_position",
                    "ready_order",
                    "message_key",
                    "application_no",
                    "department",
                    "original_time",
                    "original_sequence",
                    "ready_at",
                    "published_reason",
                    "source_event_id",
                    "batch_id",
                    "bucket_slot",
                )
            }
        )
    positions = [entry["publish_position"] for entry in entries]
    expected = list(range(1, len(entries) + 1))
    keys = [entry["message_key"] for entry in entries]
    sorted_by_arrival = entries == sorted(
        entries,
        key=lambda entry: (
            entry["original_time"],
            entry["original_sequence"],
            entry["message_key"],
        ),
    )
    return {
        "entries": entries,
        "publish_positions": positions,
        "position_count": len(entries),
        "contiguous": positions == expected,
        "gaps": sorted(set(expected) - set(positions)),
        "duplicate_message_keys": sorted(
            key for key in set(keys) if keys.count(key) > 1
        ),
        "ordered_by_original_arrival": sorted_by_arrival,
    }


def _bucket_report(state: dict[str, Any]) -> dict[str, Any]:
    buckets = []
    for department in sorted(state["buckets"]):
        bucket = state["buckets"][department]
        active_items = []
        for key in sorted(
            bucket["active"],
            key=lambda item_key: (
                bucket["active"][item_key]["staged_time"],
                bucket["active"][item_key]["original_sequence"],
            ),
        ):
            item = bucket["active"][key]
            active_items.append(
                {
                    "message_key": key,
                    "application_no": item["application_no"],
                    "patient_card": item["patient_card"],
                    "test_item": item["test_item"],
                    "staged_at": item["staged_time"],
                    "original_sequence": item["original_sequence"],
                    "bucket_slot": item["bucket_slot"],
                    "policy_id": item["policy_id"],
                    "batch_id": item["batch_id"],
                    "timeout_seconds": item["timeout_seconds"],
                    "deadline": item["deadline"],
                    "remaining_seconds": max(
                        0,
                        item["deadline"]
                        - (
                            state["clock"]
                            if state["clock"] is not None
                            else item["staged_time"]
                        ),
                    ),
                }
            )
        evicted_items = []
        for key in bucket["evicted"]:
            item = state["items"][key]
            evicted_items.append(
                {
                    "message_key": key,
                    "application_no": item["application_no"],
                    "status": item["status"],
                    "staged_at": item["staged_time"],
                    "evicted_at": item["evicted_at"],
                    "bucket_slot": item["bucket_slot"],
                    "batch_id": item["batch_id"],
                    "slot_retained": item["slot_retained"],
                }
            )
        active_count = len(bucket["active"])
        evicted_count = len(bucket["evicted"])
        occupancy = (
            active_count + evicted_count
            if bucket["capacity_count_mode"] == "INCLUDE_EVICTED"
            else active_count
        )
        buckets.append(
            {
                "department": department,
                "policy_id": bucket["policy_id"],
                "batch_id": bucket["batch_id"],
                "capacity_limit": bucket["capacity_limit"],
                "capacity_count_mode": bucket["capacity_count_mode"],
                "eviction_priority": bucket["eviction_priority"],
                "active_count": active_count,
                "evicted_count": evicted_count,
                "capacity_occupancy": occupancy,
                "capacity_overcommitted_by_tombstones": (
                    occupancy > bucket["capacity_limit"]
                ),
                "watermark": bucket["watermark"],
                "active": active_items,
                "evicted": evicted_items,
            }
        )
    return {"buckets": buckets}


def _ledger_report(state: dict[str, Any]) -> dict[str, Any]:
    batches = []
    totals: dict[str, int] = {
        "assigned": 0,
        "carried_in": 0,
        "promoted": 0,
        "timeout_evicted": 0,
        "capacity_evicted": 0,
    }
    for batch_id in sorted(state["batches"]):
        batch = state["batches"][batch_id]
        policy = state["policy_model"]["policies_by_id"][batch["policy_id"]]
        batches.append(
            {
                "batch_id": batch_id,
                "department": batch["department"],
                "policy_id": batch["policy_id"],
                "activated_at": batch["activated_at"],
                "closed_at": batch["closed_at"],
                "carried_in_count": batch["carried_in_count"],
                "assigned_count": batch["assigned_count"],
                "active_count": batch["active_count"],
                "active_at_close": batch["active_at_close"],
                "watermark": batch["watermark"],
                "max_bucket_occupancy": batch["max_bucket_occupancy"],
                "promoted_count": batch["promoted_count"],
                "timeout_evicted_count": batch["timeout_evicted_count"],
                "capacity_evicted_count": batch[
                    "capacity_evicted_count"
                ],
                "promotion_decision_ids": batch["promotion_decision_ids"],
                "timeout_decision_ids": batch["timeout_decision_ids"],
                "capacity_decision_ids": batch["capacity_decision_ids"],
                "switch_in_diff_ids": batch["switch_in_diff_ids"],
                "switch_out_diff_ids": batch["switch_out_diff_ids"],
                "timeout_seconds": policy["timeout_seconds"],
                "capacity_limit": policy["capacity_limit"],
                "capacity_count_mode": policy["capacity_count_mode"],
            }
        )
        totals["assigned"] += batch["assigned_count"]
        totals["carried_in"] += batch["carried_in_count"]
        totals["promoted"] += batch["promoted_count"]
        totals["timeout_evicted"] += batch["timeout_evicted_count"]
        totals["capacity_evicted"] += batch["capacity_evicted_count"]
    return {"batches": batches, "totals": totals}


def _switch_report(state: dict[str, Any]) -> dict[str, Any]:
    aggregate = {
        "switches": len(state["switch_diffs"]),
        "evaluated": 0,
        "changed": 0,
        "kept_to_expired": 0,
        "expired_to_kept": 0,
        "kept_to_kept": 0,
        "expired_to_expired": 0,
    }
    for diff in state["switch_diffs"]:
        for key in aggregate:
            if key in diff["summary"]:
                aggregate[key] += diff["summary"][key]
    return {"summary": aggregate, "diffs": state["switch_diffs"]}


def _eviction_report(state: dict[str, Any]) -> dict[str, Any]:
    timeout_evictions = []
    capacity_evictions = []
    for decision in state["decisions"]:
        if decision["kind"] == "TIMEOUT_EVICTED":
            basis = decision["basis"]
            timeout_evictions.append(
                {
                    "decision_id": decision["decision_id"],
                    "at": decision["at"],
                    "application_no": decision["application_no"],
                    "message_key": decision["message_key"],
                    "department": decision["department"],
                    "batch_id": decision["batch_id"],
                    "bucket_slot": decision["bucket_slot"],
                    "staged_at": basis["staged_at"],
                    "timeout_seconds": basis["timeout_seconds"],
                    "deadline": basis["deadline"],
                    "elapsed_seconds": basis["elapsed_seconds"],
                    "overdue_seconds": basis["overdue_seconds"],
                    "comparison": basis["comparison"],
                }
            )
        elif decision["kind"] == "CAPACITY_EVICTED":
            basis = decision["basis"]
            capacity_evictions.append(
                {
                    "decision_id": decision["decision_id"],
                    "at": decision["at"],
                    "application_no": decision["application_no"],
                    "message_key": decision["message_key"],
                    "department": decision["department"],
                    "batch_id": decision["batch_id"],
                    "bucket_slot": decision["bucket_slot"],
                    "occupancy_before": basis["occupancy_before"],
                    "projected_occupancy": basis["projected_occupancy"],
                    "capacity_limit": basis["capacity_limit"],
                    "victim": basis["victim"],
                    "trigger": basis["trigger"],
                }
            )
    return {
        "timeout": timeout_evictions,
        "capacity": capacity_evictions,
        "counts": {
            "timeout": len(timeout_evictions),
            "capacity": len(capacity_evictions),
        },
    }


def _message_audit(state: dict[str, Any]) -> dict[str, Any]:
    decisions_by_key: dict[str, list[dict[str, Any]]] = {}
    for decision in state["decisions"]:
        key = decision.get("message_key")
        if key is not None:
            decisions_by_key.setdefault(key, []).append(decision)
    ready_by_key = {entry["message_key"]: entry for entry in state["ready"]}
    applications = sorted(
        (
            event
            for event in state["message_model"]["events"]
            if event["type"] == "APPLICATION"
        ),
        key=lambda event: (event["logical_time"], event["sequence"]),
    )
    audit = []
    for event in applications:
        key = event["message_key"]
        item = state["items"].get(key)
        ready = ready_by_key.get(key)
        if ready is not None:
            outcome = (
                "PUBLISHED_IMMEDIATE"
                if ready["published_reason"] == "RESERVATION_PRESENT_AT_ARRIVAL"
                else "PROMOTED"
            )
        elif item is None:
            outcome = "UNRESOLVED"
        else:
            outcome = item["status"]
        audit.append(
            {
                "application_no": event["application_no"],
                "message_key": key,
                "event_id": event["event_id"],
                "department": event["department"],
                "patient_card": event["patient_card"],
                "test_item": event["test_item"],
                "reservation_present_at_arrival": event[
                    "reservation_present"
                ],
                "original_time": event["logical_time"],
                "original_sequence": event["sequence"],
                "bucket_slot": item["bucket_slot"] if item else None,
                "batch_id": item["batch_id"] if item else None,
                "staged_at": item["staged_time"] if item else None,
                "deadline": item["deadline"] if item else None,
                "status": outcome,
                "publish_position": (
                    ready["publish_position"] if ready is not None else None
                ),
                "promoted_at": item["promoted_at"] if item else None,
                "evicted_at": item["evicted_at"] if item else None,
                "decision_ids": [
                    decision["decision_id"]
                    for decision in decisions_by_key.get(key, [])
                ],
            }
        )
    return {"applications": audit, "completions": state["fills"]}


def _summary(state: dict[str, Any], validation: dict[str, Any] | None) -> dict[str, Any]:
    applications = [
        event
        for event in state["message_model"]["events"]
        if event["type"] == "APPLICATION"
    ]
    statuses = {
        "immediate_published": 0,
        "promoted": 0,
        "timeout_evicted": 0,
        "capacity_evicted": 0,
        "still_staged": 0,
    }
    ready_keys = {entry["message_key"] for entry in state["ready"]}
    for event in applications:
        key = event["message_key"]
        item = state["items"].get(key)
        if key in ready_keys:
            if item is not None and item["status"] == "PROMOTED":
                statuses["promoted"] += 1
            else:
                statuses["immediate_published"] += 1
        elif item is not None and item["status"] == "TIMEOUT_EVICTED":
            statuses["timeout_evicted"] += 1
        elif item is not None and item["status"] == "CAPACITY_EVICTED":
            statuses["capacity_evicted"] += 1
        elif item is not None and item["status"] == "STAGED":
            statuses["still_staged"] += 1
    return {
        "status": state["status"],
        "completed": state["status"] == "COMPLETED",
        "clock": state["clock"],
        "steps_applied": state["next_step"],
        "steps_total": state["step_count"],
        "applications_total": len(applications),
        "completion_events": state["message_model"]["completion_count"],
        "outcomes": statuses,
        "published_total": len(state["ready"]),
        "publication_positions_contiguous": (
            [entry["publish_position"] for entry in state["ready"]]
            == list(range(1, len(state["ready"]) + 1))
        ),
        "policy_batches": len(state["batches"]),
        "policy_switches": len(state["switch_diffs"]),
        "switch_changes": {
            "kept_to_expired": sum(
                diff["summary"]["kept_to_expired"]
                for diff in state["switch_diffs"]
            ),
            "expired_to_kept": sum(
                diff["summary"]["expired_to_kept"]
                for diff in state["switch_diffs"]
            ),
        },
        "boundary_checks": len(state["boundary_checks"]),
        "matched_fills": state["counters"]["matched_fills"],
        "unmatched_fills": state["counters"]["unmatched_fills"],
        "counters": state["counters"],
        "validation": validation,
    }


def build_report_bundle(
    state: dict[str, Any], validation: dict[str, Any] | None = None
) -> dict[str, Any]:
    return {
        "summary.json": _summary(state, validation),
        "normalized_policies.json": _clean_policy_model(state),
        "normalized_messages.json": _clean_messages(state),
        "buckets.json": _bucket_report(state),
        "publications.json": _publication_report(state),
        "batch_ledgers.json": _ledger_report(state),
        "switch_diffs.json": _switch_report(state),
        "boundary_checks.json": {
            "rule": (
                "elapsed_seconds == timeout_seconds is retained; "
                "only elapsed_seconds > timeout_seconds expires"
            ),
            "checks": state["boundary_checks"],
        },
        "evictions.json": _eviction_report(state),
        "decisions.json": {"decisions": state["decisions"]},
        "message_audit.json": _message_audit(state),
    }


def _markdown_report(bundle: dict[str, Any]) -> str:
    summary = bundle["summary.json"]
    outcomes = summary["outcomes"]
    lines = [
        "# 前置检验暂存诊断报告",
        "",
        f"- 状态：`{summary['status']}`",
        f"- 逻辑时钟：`{summary['clock']}`",
        f"- 已执行步骤：`{summary['steps_applied']}/{summary['steps_total']}`",
        f"- 发布位点连续：`{'是' if summary['publication_positions_contiguous'] else '否'}`",
        f"- 申请总数：`{summary['applications_total']}`",
        (
            f"- 结果：立即发布 `{outcomes['immediate_published']}`，"
            f"转正 `{outcomes['promoted']}`，"
            f"超期淘汰 `{outcomes['timeout_evicted']}`，"
            f"容量淘汰 `{outcomes['capacity_evicted']}`，"
            f"仍暂存 `{outcomes['still_staged']}`"
        ),
        "",
        "## 批次账目",
        "",
        "| 批次 | 科室 | 策略 | 在桶水位 | 转正 | 超期淘汰 | 容量淘汰 |",
        "|---|---|---|---:|---:|---:|---:|",
    ]
    for batch in bundle["batch_ledgers.json"]["batches"]:
        lines.append(
            f"| {batch['batch_id']} | {batch['department']} | "
            f"{batch['policy_id']} | {batch['watermark']} | "
            f"{batch['promoted_count']} | "
            f"{batch['timeout_evicted_count']} | "
            f"{batch['capacity_evicted_count']} |"
        )
    lines.extend(
        [
            "",
            "## 发布位点",
            "",
            "| 位点 | 申请号 | 消息键 | 科室 | 原始到达 | 发布依据 |",
            "|---:|---|---|---|---:|---|",
        ]
    )
    for entry in bundle["publications.json"]["entries"]:
        lines.append(
            f"| {entry['publish_position']} | {entry['application_no']} | "
            f"{entry['message_key']} | {entry['department']} | "
            f"{entry['original_time']} | {entry['published_reason']} |"
        )
    lines.extend(["", "## 策略切换差异", ""])
    diffs = bundle["switch_diffs.json"]["diffs"]
    if not diffs:
        lines.append("无策略切换。")
    for diff in diffs:
        lines.append(
            f"### {diff['diff_id']} / {diff['switch_id']} / "
            f"{diff['department']}"
        )
        lines.append("")
        lines.append(
            f"{diff['from_policy_id']} -> {diff['to_policy_id']}，"
            f"切换时刻 `{diff['at']}`。"
        )
        for item in diff["items"]:
            if item["change"] == "KEPT_TO_KEPT":
                continue
            lines.append(
                f"- `{item['application_no']}` `{item['message_key']}`："
                f"`{item['change']}`；切换前 "
                f"{item['before']['verdict']} "
                f"({item['before']['comparison']})，切换后 "
                f"{item['after']['verdict']} "
                f"({item['after']['comparison']})。"
            )
    lines.extend(
        [
            "",
            "## 边界检查",
            "",
            "| 时刻 | 申请号 | 消息键 | 已暂存 | 时限 | 裁决 |",
            "|---:|---|---|---:|---:|---|",
        ]
    )
    for check in bundle["boundary_checks.json"]["checks"]:
        lines.append(
            f"| {check['at']} | {check['application_no']} | "
            f"{check['message_key']} | {check['elapsed_seconds']} | "
            f"{check['timeout_seconds']} | {check['verdict']} |"
        )
    lines.extend(
        [
            "",
            "边界规则：`elapsed_seconds == timeout_seconds` 时保留，"
            "只有严格大于时限才裁定超期淘汰。",
            "",
            "## 逐申请裁决",
            "",
            "| 申请号 | 科室 | 到达 | 占用位 | 状态 | 发布位点 | 裁决记录 |",
            "|---|---|---:|---:|---|---:|---|",
        ]
    )
    for item in bundle["message_audit.json"]["applications"]:
        decisions = ", ".join(item["decision_ids"])
        slot = (
            "-" if item["bucket_slot"] is None else item["bucket_slot"]
        )
        position = (
            "-"
            if item["publish_position"] is None
            else item["publish_position"]
        )
        lines.append(
            f"| {item['application_no']} | {item['department']} | "
            f"{item['original_time']} | {slot} | "
            f"{item['status']} | {position} | {decisions} |"
        )
    lines.extend(
        [
            "",
            "## 补齐未命中",
            "",
            "| 时刻 | 消息键 | 原因 | 前发布数 | 后发布数 | 位点未变 |",
            "|---:|---|---|---:|---:|---|",
        ]
    )
    for fill in bundle["message_audit.json"]["completions"]:
        if fill["matched"]:
            continue
        lines.append(
            f"| {fill['at']} | {fill['message_key']} | {fill['reason']} | "
            f"{fill['publication_count_before']} | "
            f"{fill['publication_count_after']} | "
            f"{'是' if fill['publications_unchanged'] else '否'} |"
        )
    lines.append("")
    return "\n".join(lines)


def export_reports(
    state: dict[str, Any],
    output_dir: str | Path,
    *,
    validation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    bundle = build_report_bundle(state, validation)
    for filename in REPORT_FILES:
        write_json_atomic(destination / filename, bundle[filename])
    write_text_atomic(
        destination / "report.md", _markdown_report(bundle)
    )
    return bundle
