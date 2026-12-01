from __future__ import annotations

from typing import Any

from .analysis import aggregate_tier_usage
from .common import BusinessError, canonical_json, rounded_score, sha256_text
from .config import TIERS


def plan_fingerprint(plan: dict[str, Any]) -> str:
    fingerprintable = {
        key: value for key, value in plan.items() if key != "plan_fingerprint"
    }
    return sha256_text(canonical_json(fingerprintable))


def _operation(
    resource_id: str,
    source_tier: str,
    target_tier: str,
    size_bytes: int,
    heat_score_raw: float,
    operation_kind: str,
    priority_order: int,
    precision: int,
) -> dict[str, Any]:
    return {
        "resource_id": resource_id,
        "source_tier": source_tier,
        "target_tier": target_tier,
        "size_bytes": int(size_bytes),
        "heat_score": rounded_score(heat_score_raw, precision),
        "heat_score_raw": float(heat_score_raw),
        "operation_kind": operation_kind,
        "priority_order": int(priority_order),
    }


def _pack_phase(
    *,
    phase_index: int,
    direction: str,
    operation_kind: str,
    source_tier: str,
    target_tier: str,
    operations: list[dict[str, Any]],
    projected_usage: dict[str, dict[str, int]],
    config: dict[str, Any],
    first_batch_no: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    budget = int(config["batch_bandwidth_bytes"])
    capacities = config["capacity_limits_bytes"]
    precision = int(config.get("heat_score_precision", 6))
    batches: list[dict[str, Any]] = []
    deferred: list[dict[str, Any]] = []
    current_items: list[dict[str, Any]] = []
    current_bytes = 0
    batch_no = first_batch_no

    def flush_current() -> None:
        nonlocal current_items, current_bytes, batch_no
        if not current_items:
            return
        total_bytes = sum(int(item["size_bytes"]) for item in current_items)
        batch = {
            "batch_no": batch_no,
            "batch_id": f"B{batch_no:03d}",
            "phase_index": phase_index,
            "direction": direction,
            "direction_label_zh": "迁出" if direction == "move_out" else "迁入",
            "operation_kind": operation_kind,
            "migration_path": f"{source_tier}->{target_tier}",
            "source_tier": source_tier,
            "target_tier": target_tier,
            "resource_count": len(current_items),
            "resource_ids": [item["resource_id"] for item in current_items],
            "resources": current_items,
            "total_bytes": total_bytes,
            "bandwidth_budget_bytes": budget,
            "bandwidth_remaining_bytes": budget - total_bytes,
            "status": "planned",
        }
        for item in current_items:
            projected_usage[source_tier]["used_bytes"] -= int(item["size_bytes"])
            projected_usage[target_tier]["used_bytes"] += int(item["size_bytes"])
        batch["expected_usage_after_bytes"] = {
            tier: int(projected_usage[tier]["used_bytes"]) for tier in TIERS
        }
        if batch["total_bytes"] > budget:
            raise BusinessError(
                "E_BATCH_BANDWIDTH_EXCEEDED",
                "批次打包后超过带宽预算",
                {"batch_no": batch_no, "total_bytes": total_bytes, "budget": budget},
            )
        if projected_usage[target_tier]["used_bytes"] > int(capacities[target_tier]):
            raise BusinessError(
                "E_BATCH_CAPACITY_EXCEEDED",
                "计划批次的目标层级预计占用超过容量上限",
                {
                    "batch_no": batch_no,
                    "tier": target_tier,
                    "used_bytes": projected_usage[target_tier]["used_bytes"],
                    "capacity_bytes": int(capacities[target_tier]),
                },
            )
        if projected_usage[source_tier]["used_bytes"] < 0:
            raise BusinessError(
                "E_BATCH_CAPACITY_EXCEEDED",
                "计划批次的源层级预计占用为负",
                {
                    "batch_no": batch_no,
                    "tier": source_tier,
                    "used_bytes": projected_usage[source_tier]["used_bytes"],
                },
            )
        batches.append(batch)
        batch_no += 1
        current_items = []
        current_bytes = 0

    for operation in operations:
        size = int(operation["size_bytes"])
        if size > budget:
            raise BusinessError(
                "E_BATCH_ITEM_EXCEEDS_BUDGET",
                "单个资源大于批次带宽预算，无法成批",
                {"resource_id": operation["resource_id"], "size_bytes": size, "budget": budget},
            )

        candidate_bytes = current_bytes + size
        target_after_batch = (
            int(projected_usage[target_tier]["used_bytes"]) + candidate_bytes
        )
        source_after_batch = (
            int(projected_usage[source_tier]["used_bytes"]) - candidate_bytes
        )
        fits_with_current = (
            current_items
            and candidate_bytes <= budget
            and target_after_batch <= int(capacities[target_tier])
            and source_after_batch >= 0
        )
        if fits_with_current:
            current_items.append(operation)
            current_bytes += size
            continue

        if current_items:
            flush_current()

        target_after_single = int(projected_usage[target_tier]["used_bytes"]) + size
        source_after_single = int(projected_usage[source_tier]["used_bytes"]) - size
        if (
            size <= budget
            and target_after_single <= int(capacities[target_tier])
            and source_after_single >= 0
        ):
            current_items.append(operation)
            current_bytes += size
        else:
            deferred.append(
                {
                    "resource_id": operation["resource_id"],
                    "reason_code": "E_PLAN_CAPACITY_OR_BANDWIDTH",
                    "size_bytes": size,
                    "target_after_bytes": target_after_single,
                    "target_capacity_bytes": int(capacities[target_tier]),
                }
            )

    flush_current()
    return batches, deferred, batch_no


def build_batch_plan(
    resources: list[dict[str, Any]],
    analysis: dict[str, Any],
) -> dict[str, Any]:
    config = analysis["config"]
    heat_rows = analysis["heat"]["rows"]
    candidates = analysis["candidates"]["rows"]
    recall_records = analysis["recalls"]["rows"]
    precision = int(config.get("heat_score_precision", 6))
    threshold = int(config["heat_threshold"])
    projected_usage = aggregate_tier_usage(resources)

    phases: list[dict[str, Any]] = []
    used_resource_ids: set[str] = set()

    def register_phase(
        *,
        direction: str,
        operation_kind: str,
        source_tier: str,
        target_tier: str,
        operations: list[dict[str, Any]],
    ) -> None:
        phase_ops: list[dict[str, Any]] = []
        for order, operation in enumerate(operations, start=1):
            resource_id = operation["resource_id"]
            if resource_id in used_resource_ids:
                raise BusinessError(
                    "E_PLAN_RESOURCE_DUPLICATED",
                    "同一资源被编排到多个迁移阶段",
                    {"resource_id": resource_id},
                )
            used_resource_ids.add(resource_id)
            phase_ops.append(
                _operation(
                    resource_id=resource_id,
                    source_tier=source_tier,
                    target_tier=target_tier,
                    size_bytes=operation["size_bytes"],
                    heat_score_raw=float(operation.get("heat_score_raw", 0.0)),
                    operation_kind=operation_kind,
                    priority_order=order,
                    precision=precision,
                )
            )
        phases.append(
            {
                "direction": direction,
                "operation_kind": operation_kind,
                "source_tier": source_tier,
                "target_tier": target_tier,
                "operations": phase_ops,
            }
        )

    for source_tier, target_tier in (("regional", "archive"), ("edge", "regional")):
        phase_candidates = [
            candidate
            for candidate in candidates
            if candidate["source_tier"] == source_tier
            and candidate["target_tier"] == target_tier
        ]
        register_phase(
            direction="move_out",
            operation_kind="eviction",
            source_tier=source_tier,
            target_tier=target_tier,
            operations=phase_candidates,
        )

    resource_by_id = {resource["resource_id"]: resource for resource in resources}
    hot_regional = [
        row
        for row in heat_rows
        if row["heat_score_raw"] >= threshold
        and resource_by_id[row["resource_id"]]["tier"] == "regional"
    ]
    hot_regional.sort(key=lambda row: (-row["heat_score_raw"], row["resource_id"]))
    register_phase(
        direction="move_in",
        operation_kind="promotion",
        source_tier="regional",
        target_tier="edge",
        operations=[
            {
                "resource_id": row["resource_id"],
                "size_bytes": resource_by_id[row["resource_id"]]["size_bytes"],
                "heat_score_raw": row["heat_score_raw"],
            }
            for row in hot_regional
        ],
    )

    for target_tier in ("edge", "regional"):
        recall_phase = [
            record
            for record in recall_records
            if record["target_tier"] == target_tier
        ]
        register_phase(
            direction="move_in",
            operation_kind="recall",
            source_tier="archive",
            target_tier=target_tier,
            operations=[
                {
                    "resource_id": record["resource_id"],
                    "size_bytes": record["size_bytes"],
                    "heat_score_raw": record["heat_score_raw"],
                }
                for record in recall_phase
            ],
        )

    all_batches: list[dict[str, Any]] = []
    deferred: list[dict[str, Any]] = []
    next_batch_no = 1
    for phase_index, phase in enumerate(phases, start=1):
        if not phase["operations"]:
            continue
        batches, phase_deferred, next_batch_no = _pack_phase(
            phase_index=phase_index,
            direction=phase["direction"],
            operation_kind=phase["operation_kind"],
            source_tier=phase["source_tier"],
            target_tier=phase["target_tier"],
            operations=phase["operations"],
            projected_usage=projected_usage,
            config=config,
            first_batch_no=next_batch_no,
        )
        all_batches.extend(batches)
        deferred.extend(phase_deferred)

    for tier in TIERS:
        if projected_usage[tier]["used_bytes"] > int(config["capacity_limits_bytes"][tier]):
            raise BusinessError(
                "E_PLAN_FINAL_CAPACITY_EXCEEDED",
                "完整计划执行后仍有层级超过容量上限",
                {
                    "tier": tier,
                    "used_bytes": projected_usage[tier]["used_bytes"],
                    "capacity_bytes": int(config["capacity_limits_bytes"][tier]),
                },
            )

    plan = {
        "plan_schema_version": 1,
        "plan_id": f"PLAN-{int(config['seed'])}",
        "seed": int(config["seed"]),
        "stats_cutoff_ms": int(config["stats_cutoff_ms"]),
        "decay_parameters": analysis["heat"]["parameters"],
        "heat_threshold": threshold,
        "batch_bandwidth_bytes": int(config["batch_bandwidth_bytes"]),
        "capacity_limits_bytes": config["capacity_limits_bytes"],
        "phase_order": [
            {
                "phase_index": index,
                "direction": phase["direction"],
                "operation_kind": phase["operation_kind"],
                "migration_path": f"{phase['source_tier']}->{phase['target_tier']}",
                "resource_count": len(phase["operations"]),
            }
            for index, phase in enumerate(phases, start=1)
            if phase["operations"]
        ],
        "batch_count": len(all_batches),
        "planned_operation_count": sum(batch["resource_count"] for batch in all_batches),
        "total_transfer_bytes": sum(batch["total_bytes"] for batch in all_batches),
        "deferred_operations": deferred,
        "batches": all_batches,
    }
    plan["plan_fingerprint"] = plan_fingerprint(plan)
    return plan


def plan_csv_rows(plan: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "batch_no": batch["batch_no"],
            "batch_id": batch["batch_id"],
            "direction": batch["direction"],
            "direction_label_zh": batch["direction_label_zh"],
            "operation_kind": batch["operation_kind"],
            "migration_path": batch["migration_path"],
            "source_tier": batch["source_tier"],
            "target_tier": batch["target_tier"],
            "resource_count": batch["resource_count"],
            "total_bytes": batch["total_bytes"],
            "bandwidth_budget_bytes": batch["bandwidth_budget_bytes"],
            "bandwidth_remaining_bytes": batch["bandwidth_remaining_bytes"],
            "resource_ids": ";".join(batch["resource_ids"]),
        }
        for batch in plan["batches"]
    ]


def batch_item_csv_rows(plan: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for batch in plan["batches"]:
        for item in batch["resources"]:
            rows.append(
                {
                    "batch_no": batch["batch_no"],
                    "batch_id": batch["batch_id"],
                    "direction": batch["direction"],
                    "operation_kind": item["operation_kind"],
                    "resource_id": item["resource_id"],
                    "source_tier": item["source_tier"],
                    "target_tier": item["target_tier"],
                    "size_bytes": item["size_bytes"],
                    "heat_score": item["heat_score"],
                    "priority_order": item["priority_order"],
                }
            )
    return rows
