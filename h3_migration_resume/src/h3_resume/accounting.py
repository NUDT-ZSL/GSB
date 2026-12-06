from __future__ import annotations

from typing import Any

from .domain import (
    DECISION_COMPLETE,
    DECISION_INTERRUPTED,
    DECISION_PENDING,
    DECISION_RESUMABLE,
    REASON_NEW_STREAM_DURING_VALIDATION,
    REASON_STREAM_STATE_NOT_ALLOWED,
    REASON_VALIDATION_FAILED,
    REASON_VALIDATION_TIMEOUT,
)


def _empty_artifact_account(artifact: dict[str, Any]) -> dict[str, Any]:
    return {
        "artifact_id": artifact["artifact_id"],
        "artifact_name": artifact.get("name", artifact["artifact_id"]),
        "size_bytes": artifact.get("size_bytes", sum(shard["length"] for shard in artifact["shards"])),
        "catalog_shard_count": len(artifact["shards"]),
        "tracked_stream_count": 0,
        "completed_shard_count": 0,
        "resumable_shard_count": 0,
        "pending_shard_count": 0,
        "interrupted_shard_count": 0,
        "restart_task_count": 0,
        "confirmed_bytes_total": 0,
        "completed_confirmed_bytes": 0,
        "resumable_confirmed_bytes": 0,
        "pending_confirmed_bytes": 0,
        "restart_preserved_bytes": 0,
        "restart_reason_counts": {
            REASON_VALIDATION_FAILED: 0,
            REASON_VALIDATION_TIMEOUT: 0,
            REASON_STREAM_STATE_NOT_ALLOWED: 0,
        },
        "new_stream_policy_rejection_count": 0,
        "restart_tasks": [],
    }


def build_accounts(bundle: Any, connection_results: list[dict[str, Any]]) -> dict[str, Any]:
    accounts = {artifact["artifact_id"]: _empty_artifact_account(artifact) for artifact in bundle.artifacts}
    all_decisions: list[dict[str, Any]] = []
    for result in connection_results:
        all_decisions.extend(result["stream_decisions"])

    for decision in sorted(all_decisions, key=lambda item: (item["artifact_id"], item["shard_index"], item["stream_id"])):
        account = accounts.get(decision["artifact_id"])
        if account is None:
            continue
        account["tracked_stream_count"] += 1
        acked = int(decision["acked_bytes"])
        account["confirmed_bytes_total"] += acked
        verdict = decision["decision"]
        if verdict == DECISION_COMPLETE:
            account["completed_shard_count"] += 1
            account["completed_confirmed_bytes"] += acked
        elif verdict == DECISION_RESUMABLE:
            account["resumable_shard_count"] += 1
            account["resumable_confirmed_bytes"] += acked
        elif verdict == DECISION_PENDING:
            account["pending_shard_count"] += 1
            account["pending_confirmed_bytes"] += acked
        elif verdict == DECISION_INTERRUPTED:
            account["interrupted_shard_count"] += 1
            account["restart_task_count"] += 1
            account["restart_preserved_bytes"] += acked
            reason = decision.get("interruption_reason", decision["reason_code"])
            if reason in account["restart_reason_counts"]:
                account["restart_reason_counts"][reason] += 1
            if decision.get("detail_code") == REASON_NEW_STREAM_DURING_VALIDATION:
                account["new_stream_policy_rejection_count"] += 1
            account["restart_tasks"].append(
                {
                    "task_id": f"restart-{decision['stream_id']}",
                    "artifact_id": decision["artifact_id"],
                    "artifact_name": decision["artifact_name"],
                    "shard_id": decision["shard_id"],
                    "shard_index": decision["shard_index"],
                    "connection_id": decision["connection_id"],
                    "stream_id": decision["stream_id"],
                    "shard_start": decision["shard_start"],
                    "shard_end": decision["shard_end"],
                    "preserved_confirmed_bytes": acked,
                    "restart_range_start": decision["shard_start"] + acked,
                    "restart_range_end": decision["shard_end"],
                    "reason_code": decision["reason_code"],
                    "interruption_reason": reason,
                    "interruption_class": decision.get("interruption_class"),
                    "validation_status": decision["validation_status"],
                    "governing_migration_id": decision["governing_migration_id"],
                }
            )

    artifact_accounts = [accounts[artifact["artifact_id"]] for artifact in bundle.artifacts if artifact["artifact_id"] in accounts]
    totals = {
        "artifact_count": len(artifact_accounts),
        "tracked_stream_count": sum(account["tracked_stream_count"] for account in artifact_accounts),
        "completed_shard_count": sum(account["completed_shard_count"] for account in artifact_accounts),
        "resumable_shard_count": sum(account["resumable_shard_count"] for account in artifact_accounts),
        "pending_shard_count": sum(account["pending_shard_count"] for account in artifact_accounts),
        "interrupted_shard_count": sum(account["interrupted_shard_count"] for account in artifact_accounts),
        "restart_task_count": sum(account["restart_task_count"] for account in artifact_accounts),
        "confirmed_bytes_total": sum(account["confirmed_bytes_total"] for account in artifact_accounts),
        "resumable_confirmed_bytes": sum(account["resumable_confirmed_bytes"] for account in artifact_accounts),
        "completed_confirmed_bytes": sum(account["completed_confirmed_bytes"] for account in artifact_accounts),
        "pending_confirmed_bytes": sum(account["pending_confirmed_bytes"] for account in artifact_accounts),
        "restart_preserved_bytes": sum(account["restart_preserved_bytes"] for account in artifact_accounts),
        "validation_timeout_interruptions": sum(
            account["restart_reason_counts"][REASON_VALIDATION_TIMEOUT] for account in artifact_accounts
        ),
        "validation_failed_interruptions": sum(
            account["restart_reason_counts"][REASON_VALIDATION_FAILED] for account in artifact_accounts
        ),
        "stream_state_interruptions": sum(
            account["restart_reason_counts"][REASON_STREAM_STATE_NOT_ALLOWED] for account in artifact_accounts
        ),
        "new_stream_policy_rejections": sum(
            account["new_stream_policy_rejection_count"] for account in artifact_accounts
        ),
    }
    recommendation = build_operational_recommendation(totals, bundle.config)
    return {"artifact_accounts": artifact_accounts, "totals": totals, "operational_recommendation": recommendation}


def build_operational_recommendation(totals: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    timeout_count = int(totals["validation_timeout_interruptions"])
    failed_count = int(totals["validation_failed_interruptions"])
    policy_count = int(totals["new_stream_policy_rejections"])
    state_count = int(totals["stream_state_interruptions"]) - policy_count
    pending_count = int(totals["pending_shard_count"])
    actions: list[dict[str, Any]] = []

    if timeout_count:
        actions.append(
            {
                "signal": "validation_timeout",
                "count": timeout_count,
                "current_timeout_ms": int(config["validation_timeout_ms"]),
                "action": "提高路径验证超时或排查新路径探测响应；超时流仍保留已确认字节，可按 Range 重建任务",
                "priority": "high" if timeout_count >= policy_count else "medium",
            }
        )
    if policy_count:
        actions.append(
            {
                "signal": "new_stream_during_validation",
                "count": policy_count,
                "policy": config["policy"]["allow_new_streams_while_validating"],
                "action": "将新发流排队到验证通过后，或在确认安全后放宽迁移验证期间发流限制",
                "priority": "high" if policy_count > timeout_count else "medium",
            }
        )
    if failed_count:
        actions.append(
            {
                "signal": "validation_failed",
                "count": failed_count,
                "action": "检查挑战回显、响应来源路径与新路径一致性；失败流需要重新发起分片任务",
                "priority": "high",
            }
        )
    if state_count:
        actions.append(
            {
                "signal": "stream_state_not_allowed",
                "count": state_count,
                "action": "检查 reset/cancel/closed 流的生命周期；这些流不能在原流上续传",
                "priority": "medium",
            }
        )
    if pending_count:
        actions.append(
            {
                "signal": "validation_pending",
                "count": pending_count,
                "action": "保持既有流接收并等待验证终局；不要把待定流计入失败或整产物重拉",
                "priority": "medium",
            }
        )

    if policy_count > timeout_count:
        hint = "优先放宽或排队迁移后发流限制"
    elif timeout_count > policy_count:
        hint = "优先调整路径验证超时与探测链路"
    elif timeout_count and policy_count:
        hint = "两类问题并存：先处理验证超时，同时将验证期新流排队"
    elif failed_count or state_count:
        hint = "按验证失败或流状态异常分别重建受影响分片"
    else:
        hint = "当前没有需要运维干预的迁移阻断"

    return {"decision_hint": hint, "actions": actions}
