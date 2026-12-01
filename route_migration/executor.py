from __future__ import annotations

import json
from typing import Any

from .common import BusinessError, read_json, write_json
from .config import TIERS, Workspace
from .planner import plan_fingerprint
from .reconcile import reconcile_state


def initialize_state(
    workspace: Workspace,
    plan: dict[str, Any],
    resources: list[dict[str, Any]],
    config: dict[str, Any],
) -> dict[str, Any]:
    resource_snapshot: dict[str, Any] = {}
    for resource in resources:
        resource_id = resource["resource_id"]
        resource_snapshot[resource_id] = {
            "resource_id": resource_id,
            "resource_type": resource["resource_type"],
            "size_bytes": int(resource["size_bytes"]),
            "created_at_ms": int(resource["created_at_ms"]),
            "layer": resource["tier"],
        }

    tiers: dict[str, Any] = {}
    for tier in TIERS:
        members = [resource for resource in resources if resource["tier"] == tier]
        tiers[tier] = {
            "capacity_bytes": int(config["capacity_limits_bytes"][tier]),
            "resource_count": len(members),
            "used_bytes": sum(int(resource["size_bytes"]) for resource in members),
        }

    state = {
        "state_schema_version": 1,
        "seed": int(config["seed"]),
        "plan_fingerprint": plan["plan_fingerprint"],
        "status": "running",
        "last_completed_batch_no": 0,
        "resource_snapshot": resource_snapshot,
        "tiers": tiers,
        "batch_progress": [
            {
                "batch_no": batch["batch_no"],
                "batch_id": batch["batch_id"],
                "direction": batch["direction"],
                "migration_path": batch["migration_path"],
                "status": "pending",
                "resource_ids": list(batch["resource_ids"]),
                "total_bytes": batch["total_bytes"],
            }
            for batch in plan["batches"]
        ],
        "last_error": None,
    }
    save_state(workspace, state)
    write_state_snapshots(workspace, state)
    return state


def save_state(workspace: Workspace, state: dict[str, Any]) -> None:
    write_json(workspace.state_path, state)


def write_state_snapshots(workspace: Workspace, state: dict[str, Any]) -> None:
    layer_snapshot = {
        "updated_batch_no": state.get("last_completed_batch_no", 0),
        "status": state.get("status"),
        "resource_layers": {
            resource_id: item["layer"]
            for resource_id, item in state["resource_snapshot"].items()
        },
    }
    write_json(workspace.layer_snapshot_path, layer_snapshot)
    write_json(workspace.ledger_snapshot_path, {"tiers": state["tiers"]})


def load_state(workspace: Workspace, config: dict[str, Any]) -> dict[str, Any]:
    if not workspace.state_path.exists():
        raise BusinessError(
            "E_STATE_NOT_FOUND",
            "迁移状态不存在，请先执行计划",
            {"path": str(workspace.state_path)},
        )
    state = read_json(workspace.state_path)
    reconcile_state(state)
    return state


def validate_batch(
    batch: dict[str, Any],
    state: dict[str, Any],
    config: dict[str, Any],
) -> dict[str, Any]:
    budget = int(config["batch_bandwidth_bytes"])
    capacities = config["capacity_limits_bytes"]
    items = batch.get("resources")
    if not isinstance(items, list) or not items:
        raise BusinessError(
            "E_BATCH_EMPTY",
            "批次资源列表为空",
            {"batch_no": batch.get("batch_no")},
        )

    resource_ids = [item["resource_id"] for item in items]
    if len(set(resource_ids)) != len(resource_ids):
        raise BusinessError(
            "E_BATCH_RESOURCE_DUPLICATE",
            "同一批次内资源标识重复",
            {"batch_no": batch["batch_no"], "resource_ids": resource_ids},
        )

    total_bytes = sum(int(item["size_bytes"]) for item in items)
    if total_bytes != int(batch.get("total_bytes", -1)):
        raise BusinessError(
            "E_BATCH_PLAN_CORRUPT",
            "批次资源字节合计与计划总量不一致",
            {"batch_no": batch["batch_no"], "computed": total_bytes, "planned": batch.get("total_bytes")},
        )
    if total_bytes > budget:
        raise BusinessError(
            "E_BATCH_BANDWIDTH_EXCEEDED",
            "整批传输字节超过每批带宽预算，拒绝执行整批",
            {
                "batch_no": batch["batch_no"],
                "total_bytes": total_bytes,
                "budget_bytes": budget,
            },
        )

    batch_source = batch.get("source_tier")
    batch_target = batch.get("target_tier")
    if batch.get("direction") not in ("move_out", "move_in"):
        raise BusinessError(
            "E_BATCH_DIRECTION_INVALID",
            "批次方向必须是 move_out 或 move_in",
            {"batch_no": batch["batch_no"], "direction": batch.get("direction")},
        )

    snapshot = state["resource_snapshot"]
    projected_usage = {tier: int(state["tiers"][tier]["used_bytes"]) for tier in TIERS}

    for item in items:
        resource_id = item["resource_id"]
        source_tier = item.get("source_tier")
        target_tier = item.get("target_tier")
        if source_tier != batch_source or target_tier != batch_target:
            raise BusinessError(
                "E_BATCH_DIRECTION_CONFLICT",
                "批次内存在与批次方向/路径不一致的资源操作",
                {
                    "batch_no": batch["batch_no"],
                    "resource_id": resource_id,
                    "batch_path": f"{batch_source}->{batch_target}",
                    "item_path": f"{source_tier}->{target_tier}",
                },
            )
        if source_tier not in TIERS or target_tier not in TIERS or source_tier == target_tier:
            raise BusinessError(
                "E_BATCH_DIRECTION_CONFLICT",
                "迁移源层级与目标层级非法或相同",
                {"batch_no": batch["batch_no"], "resource_id": resource_id},
            )
        if resource_id not in snapshot:
            raise BusinessError(
                "E_BATCH_STATE_CONFLICT",
                "批次引用的资源不在持久化归属快照中",
                {"batch_no": batch["batch_no"], "resource_id": resource_id},
            )
        current_layer = snapshot[resource_id]["layer"]
        if current_layer != source_tier:
            raise BusinessError(
                "E_BATCH_STATE_CONFLICT",
                "资源当前层级与批次源层级冲突，拒绝执行整批",
                {
                    "batch_no": batch["batch_no"],
                    "resource_id": resource_id,
                    "current_layer": current_layer,
                    "expected_source_layer": source_tier,
                },
            )
        if int(snapshot[resource_id]["size_bytes"]) != int(item["size_bytes"]):
            raise BusinessError(
                "E_BATCH_STATE_CONFLICT",
                "资源大小快照与批次计划不一致",
                {"batch_no": batch["batch_no"], "resource_id": resource_id},
            )
        size = int(item["size_bytes"])
        projected_usage[source_tier] -= size
        projected_usage[target_tier] += size

    if projected_usage[batch_source] < 0:
        raise BusinessError(
            "E_BATCH_CAPACITY_EXCEEDED",
            "迁出后源层级占用出现负数，状态冲突",
            {
                "batch_no": batch["batch_no"],
                "tier": batch_source,
                "used_bytes": projected_usage[batch_source],
            },
        )
    target_capacity = int(capacities[batch_target])
    if projected_usage[batch_target] > target_capacity:
            raise BusinessError(
                "E_BATCH_CAPACITY_EXCEEDED",
                "迁移后目标层级超过容量上限，拒绝执行整批",
                {
                    "batch_no": batch["batch_no"],
                    "tier": batch_target,
                    "projected_used_bytes": projected_usage[batch_target],
                    "capacity_bytes": target_capacity,
                },
            )

    return {"projected_usage": projected_usage}


def apply_batch(workspace: Workspace, state: dict[str, Any], batch: dict[str, Any], config: dict[str, Any]) -> None:
    validate_batch(batch, state, config)

    for item in batch["resources"]:
        state["resource_snapshot"][item["resource_id"]]["layer"] = item["target_tier"]

    ledger_usage = {tier: {"resource_count": 0, "used_bytes": 0} for tier in TIERS}
    for resource_id, item in state["resource_snapshot"].items():
        tier = item["layer"]
        ledger_usage[tier]["resource_count"] += 1
        ledger_usage[tier]["used_bytes"] += int(item["size_bytes"])
    for tier in TIERS:
        state["tiers"][tier]["resource_count"] = ledger_usage[tier]["resource_count"]
        state["tiers"][tier]["used_bytes"] = ledger_usage[tier]["used_bytes"]
        state["tiers"][tier]["capacity_bytes"] = int(config["capacity_limits_bytes"][tier])

    progress = next(
        item for item in state["batch_progress"] if item["batch_no"] == batch["batch_no"]
    )
    progress["status"] = "completed"
    progress["completed_total_bytes"] = batch["total_bytes"]
    state["last_completed_batch_no"] = batch["batch_no"]
    state["last_error"] = None

    if all(item["status"] == "completed" for item in state["batch_progress"]):
        state["status"] = "completed"
    else:
        state["status"] = "running"

    save_state(workspace, state)
    write_state_snapshots(workspace, state)

    log_record = {
        "batch_no": batch["batch_no"],
        "batch_id": batch["batch_id"],
        "direction": batch["direction"],
        "operation_kind": batch["operation_kind"],
        "migration_path": batch["migration_path"],
        "resource_ids": batch["resource_ids"],
        "total_bytes": batch["total_bytes"],
        "result_usage_bytes": {tier: state["tiers"][tier]["used_bytes"] for tier in TIERS},
        "status": "completed",
    }
    with workspace.execution_log_path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(log_record, ensure_ascii=False) + "\n")
        handle.flush()


def execute_plan(
    workspace: Workspace,
    plan: dict[str, Any],
    resources: list[dict[str, Any]],
    config: dict[str, Any],
    max_batches: int | None = None,
) -> dict[str, Any]:
    expected_fingerprint = plan_fingerprint(plan)
    if workspace.state_path.exists():
        state = load_state(workspace, config)
        if state.get("plan_fingerprint") != expected_fingerprint:
            raise BusinessError(
                "E_PLAN_MISMATCH",
                "已持久化状态对应的计划指纹与当前批次计划不一致",
                {
                    "state_plan_fingerprint": state.get("plan_fingerprint"),
                    "plan_fingerprint": expected_fingerprint,
                },
            )
    else:
        state = initialize_state(workspace, plan, resources, config)

    completed_in_this_run = 0
    for batch in plan["batches"]:
        progress = next(
            item for item in state["batch_progress"] if item["batch_no"] == batch["batch_no"]
        )
        if progress["status"] == "completed":
            continue
        if max_batches is not None and completed_in_this_run >= max_batches:
            break

        try:
            apply_batch(workspace, state, batch, config)
        except BusinessError as error:
            state["status"] = "failed"
            state["last_error"] = {
                "code": error.code,
                "message": error.message,
                "batch_no": batch["batch_no"],
                "details": error.details,
            }
            save_state(workspace, state)
            write_state_snapshots(workspace, state)
            raise
        completed_in_this_run += 1

    reconcile_state(state)
    if all(item["status"] == "completed" for item in state["batch_progress"]):
        state["status"] = "completed"
        save_state(workspace, state)
        write_state_snapshots(workspace, state)
    return state


def reset_execution_state(workspace: Workspace) -> None:
    for path in (
        workspace.state_path,
        workspace.execution_log_path,
        workspace.layer_snapshot_path,
        workspace.ledger_snapshot_path,
    ):
        try:
            path.unlink()
        except FileNotFoundError:
            pass
