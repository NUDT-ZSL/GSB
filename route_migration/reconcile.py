from __future__ import annotations

from typing import Any

from .common import BusinessError
from .config import TIERS
from .planner import plan_fingerprint


def compute_state_ledger(state: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    snapshot = state.get("resource_snapshot")
    if not isinstance(snapshot, dict):
        return {}, [{"code": "E_STATE_CORRUPT", "message": "缺少 resource_snapshot"}]

    groups: dict[str, list[str]] = {tier: [] for tier in TIERS}
    discrepancies: list[dict[str, Any]] = []

    for resource_id, item in snapshot.items():
        if not isinstance(item, dict):
            discrepancies.append(
                {"code": "E_STATE_CORRUPT", "resource_id": resource_id, "message": "快照条目不是对象"}
            )
            continue
        layer = item.get("layer")
        if layer not in TIERS:
            discrepancies.append(
                {
                    "code": "E_STATE_LAYER_INVALID",
                    "resource_id": resource_id,
                    "message": f"非法层级 {layer!r}",
                }
            )
            continue
        size = item.get("size_bytes")
        if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
            discrepancies.append(
                {
                    "code": "E_STATE_SIZE_INVALID",
                    "resource_id": resource_id,
                    "message": "快照资源大小非法",
                }
            )
        groups[layer].append(resource_id)

    ledger: dict[str, Any] = {}
    stored_tiers = state.get("tiers", {})
    for tier in TIERS:
        resource_ids = sorted(groups[tier])
        used_bytes = 0
        for resource_id in resource_ids:
            used_bytes += int(snapshot[resource_id]["size_bytes"])
        stored = stored_tiers.get(tier, {}) if isinstance(stored_tiers, dict) else {}
        if stored.get("used_bytes") != used_bytes:
            discrepancies.append(
                {
                    "code": "E_STATE_LEDGER_MISMATCH",
                    "tier": tier,
                    "stored_used_bytes": stored.get("used_bytes"),
                    "snapshot_used_bytes": used_bytes,
                }
            )
        if stored.get("resource_count") != len(resource_ids):
            discrepancies.append(
                {
                    "code": "E_STATE_COUNT_MISMATCH",
                    "tier": tier,
                    "stored_resource_count": stored.get("resource_count"),
                    "snapshot_resource_count": len(resource_ids),
                }
            )
        ledger[tier] = {
            "resource_count": len(resource_ids),
            "used_bytes": used_bytes,
            "resource_ids": resource_ids,
        }
    return ledger, discrepancies


def reconcile_state(
    state: dict[str, Any],
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    ledger, discrepancies = compute_state_ledger(state)
    if config is not None:
        capacities = config["capacity_limits_bytes"]
        for tier in TIERS:
            capacity = int(capacities[tier])
            used = int(ledger[tier]["used_bytes"])
            stored_capacity = state.get("tiers", {}).get(tier, {}).get("capacity_bytes")
            if stored_capacity != capacity:
                discrepancies.append(
                    {
                        "code": "E_STATE_CAPACITY_CONFIG_MISMATCH",
                        "tier": tier,
                        "stored_capacity_bytes": stored_capacity,
                        "config_capacity_bytes": capacity,
                    }
                )
            if used > capacity:
                discrepancies.append(
                    {
                        "code": "E_BATCH_CAPACITY_EXCEEDED",
                        "tier": tier,
                        "used_bytes": used,
                        "capacity_bytes": capacity,
                    }
                )
    if discrepancies:
        raise BusinessError(
            "E_STATE_RECONCILE",
            "持久化状态与资源归属快照对账失败",
            {"discrepancies": discrepancies[:20]},
        )
    return ledger


def build_execution_reconciliation(
    state: dict[str, Any],
    plan: dict[str, Any],
    resources: list[dict[str, Any]],
    config: dict[str, Any],
) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    def add_check(name: str, passed: bool, detail: dict[str, Any] | None = None) -> None:
        checks.append({"name": name, "passed": bool(passed), "detail": detail or {}})

    ledger, ledger_discrepancies = compute_state_ledger(state)
    add_check(
        "snapshot_ledger_consistency",
        not ledger_discrepancies,
        {"discrepancies": ledger_discrepancies},
    )

    expected_fingerprint = plan_fingerprint(plan)
    add_check(
        "plan_fingerprint_match",
        state.get("plan_fingerprint") == expected_fingerprint,
        {
            "state_plan_fingerprint": state.get("plan_fingerprint"),
            "plan_fingerprint": expected_fingerprint,
        },
    )

    progress = {item["batch_no"]: item for item in state.get("batch_progress", [])}
    progress_complete = all(
        progress.get(batch["batch_no"], {}).get("status") == "completed"
        for batch in plan["batches"]
    )
    add_check(
        "all_batches_completed",
        progress_complete and state.get("status") == "completed",
        {
            "state_status": state.get("status"),
            "completed_batches": sum(
                1 for item in progress.values() if item.get("status") == "completed"
            ),
            "planned_batches": len(plan["batches"]),
        },
    )

    expected_layers = {resource["resource_id"]: resource["tier"] for resource in resources}
    planned_moves = 0
    for batch in plan["batches"]:
        for item in batch["resources"]:
            planned_moves += 1
            expected_layers[item["resource_id"]] = item["target_tier"]

    layer_mismatches: list[dict[str, Any]] = []
    snapshot = state.get("resource_snapshot", {})
    for resource_id, expected_layer in expected_layers.items():
        actual_layer = snapshot.get(resource_id, {}).get("layer")
        if actual_layer != expected_layer:
            layer_mismatches.append(
                {
                    "resource_id": resource_id,
                    "expected_layer": expected_layer,
                    "actual_layer": actual_layer,
                }
            )
    add_check(
        "resource_layer_matches_plan",
        not layer_mismatches,
        {"mismatches": layer_mismatches[:50], "planned_moves": planned_moves},
    )

    capacity_mismatches: list[dict[str, Any]] = []
    for tier in TIERS:
        capacity = int(config["capacity_limits_bytes"][tier])
        used = int(ledger[tier]["used_bytes"])
        if used > capacity:
            capacity_mismatches.append(
                {"tier": tier, "used_bytes": used, "capacity_bytes": capacity}
            )
    add_check("final_capacity_within_limits", not capacity_mismatches, {"violations": capacity_mismatches})

    membership_counts = {tier: len(ledger[tier]["resource_ids"]) for tier in TIERS}
    add_check(
        "exclusive_tier_membership",
        sum(membership_counts.values()) == len(snapshot),
        {"tier_resource_counts": membership_counts, "snapshot_resources": len(snapshot)},
    )

    ok = all(check["passed"] for check in checks)
    return {
        "ok": ok,
        "checks": checks,
        "tier_ledger": ledger,
        "planned_operations": planned_moves,
        "planned_batches": len(plan["batches"]),
        "completed_batches": sum(
            1
            for item in state.get("batch_progress", [])
            if item.get("status") == "completed"
        ),
    }
