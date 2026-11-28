from __future__ import annotations

import copy
from typing import Any

from .comparison import first_record_difference
from .engine import ReplayEngine
from .errors import InputError
from .jsonio import canonical_sha256
from .model import load_scenario


_ALLOWED_FIELDS = {"borrow_limit", "guarantee_min"}
_COMPARE_CATEGORIES = (
    "usage_ledger",
    "channel_usage",
    "accounts",
    "borrow_grants",
    "borrow_rejections",
    "loan_returns",
    "recoveries",
    "loans",
    "suppression",
    "suppression_events",
    "suppression_deductions",
    "lendable_upper",
    "lendable_history",
    "guarantee_checks",
)


class _UnionFind:
    def __init__(self, values: list[str]):
        self.parent = {value: value for value in values}

    def find(self, value: str) -> str:
        parent = self.parent[value]
        if parent != value:
            self.parent[value] = self.find(parent)
        return self.parent[value]

    def union(self, left: str, right: str) -> None:
        left_root = self.find(left)
        right_root = self.find(right)
        if left_root != right_root:
            self.parent[right_root] = left_root


def apply_quota_changes(
    scenario: dict[str, Any],
    changes: list[dict[str, Any]],
) -> dict[str, Any]:
    adjusted = copy.deepcopy(scenario)
    if not changes:
        raise InputError("at least one adjustment is required")
    tenant_entries = {
        tenant["tenant_id"]: tenant for tenant in adjusted["tenants"]
    }
    seen: set[tuple[str, str]] = set()
    for change in changes:
        tenant_id = change.get("tenant_id")
        field = change.get("field")
        value = change.get("value")
        if tenant_id not in tenant_entries:
            raise InputError(f"adjustment references unknown tenant: {tenant_id}")
        if field not in _ALLOWED_FIELDS:
            raise InputError(
                f"adjustment field must be one of {sorted(_ALLOWED_FIELDS)}"
            )
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise InputError("adjustment value must be a non-negative integer")
        key = (tenant_id, field)
        if key in seen:
            raise InputError(f"duplicate adjustment for {tenant_id}.{field}")
        seen.add(key)
        tenant_entries[tenant_id][field] = value
    adjusted["scenario_id"] = (
        f"{adjusted['scenario_id']}-adjusted-"
        f"{canonical_sha256(changes)[:12]}"
    )
    return adjusted


def affected_tenant_ids(
    scenario: dict[str, Any],
    changes: list[dict[str, Any]],
) -> list[str]:
    tenant_order = [tenant["tenant_id"] for tenant in scenario["tenants"]]
    union_find = _UnionFind(tenant_order)
    for event in scenario["events"]:
        if event.get("type") == "borrow_apply":
            lender = event.get("lender_id")
            borrower = event.get("borrower_id")
            if lender in union_find.parent and borrower in union_find.parent:
                union_find.union(lender, borrower)
    seeds = [change["tenant_id"] for change in changes]
    roots = {union_find.find(seed) for seed in seeds}
    return [
        tenant_id
        for tenant_id in tenant_order
        if union_find.find(tenant_id) in roots
    ]


def filter_scenario_to_tenants(
    scenario: dict[str, Any],
    tenant_ids: list[str],
) -> dict[str, Any]:
    scope = set(tenant_ids)
    filtered = copy.deepcopy(scenario)
    filtered["tenants"] = [
        tenant for tenant in filtered["tenants"]
        if tenant["tenant_id"] in scope
    ]
    filtered["device_groups"] = [
        group for group in filtered["device_groups"]
        if group["tenant_id"] in scope
    ]
    group_tenant = {
        group["group_id"]: group["tenant_id"]
        for group in scenario["device_groups"]
    }
    loan_tenants = {
        event.get("loan_id"): (event.get("lender_id"), event.get("borrower_id"))
        for event in scenario["events"]
        if event.get("type") == "borrow_apply" and event.get("loan_id")
    }
    filtered_events: list[dict[str, Any]] = []
    for event in filtered["events"]:
        event_type = event.get("type")
        keep = False
        if event_type == "report":
            keep = group_tenant.get(event.get("group_id")) in scope
        elif event_type == "borrow_apply":
            keep = (
                event.get("lender_id") in scope
                and event.get("borrower_id") in scope
            )
        elif event_type == "borrow_return":
            pair = loan_tenants.get(event.get("loan_id"))
            keep = pair is not None and pair[0] in scope and pair[1] in scope
        elif event_type == "recovery":
            keep = event.get("lender_id") in scope
        elif event_type == "settle":
            keep = (
                event.get("tenant_id") is None
                or event.get("tenant_id") in scope
            )
        if keep:
            filtered_events.append(event)
    filtered["events"] = filtered_events
    filtered["scenario_id"] = (
        f"{filtered['scenario_id']}-local-"
        f"{canonical_sha256(tenant_ids)[:12]}"
    )
    return filtered


def _record_in_scope(record: dict[str, Any], scope: set[str]) -> bool:
    return any(
        record.get(field) in scope
        for field in ("tenant_id", "lender_id", "borrower_id")
        if record.get(field) is not None
    )


def _filter_records(
    records: list[dict[str, Any]],
    scope: set[str],
) -> list[dict[str, Any]]:
    return [
        record for record in records if _record_in_scope(record, scope)
    ]


def compare_scoped_results(
    incremental: dict[str, Any],
    full: dict[str, Any],
    scope: set[str],
) -> dict[str, Any]:
    first_difference: dict[str, Any] | None = None
    matched: list[str] = []
    for category in _COMPARE_CATEGORIES:
        local_records = _filter_records(incremental[category], scope)
        full_records = _filter_records(full[category], scope)
        difference = first_record_difference(
            category,
            full_records,
            local_records,
        )
        if difference is not None:
            if first_difference is None:
                first_difference = difference
            break
        matched.append(category)
    return {
        "consistent": first_difference is None,
        "categories_checked": list(_COMPARE_CATEGORIES),
        "categories_matched": matched,
        "first_difference": first_difference,
    }


def run_incremental_adjustment(
    scenario: dict[str, Any],
    changes: list[dict[str, Any]],
) -> dict[str, Any]:
    adjusted = apply_quota_changes(scenario, changes)
    affected = affected_tenant_ids(adjusted, changes)
    scope = set(affected)
    local_result = ReplayEngine(
        load_scenario(filter_scenario_to_tenants(adjusted, affected))
    ).run()
    full_result = ReplayEngine(load_scenario(adjusted)).run()
    comparison = compare_scoped_results(local_result, full_result, scope)
    category_payload = {
        category: _filter_records(local_result[category], scope)
        for category in _COMPARE_CATEGORIES
    }
    affected_groups = [
        group["group_id"]
        for group in adjusted["device_groups"]
        if group["tenant_id"] in scope
    ]
    unaffected = [
        tenant["tenant_id"]
        for tenant in adjusted["tenants"]
        if tenant["tenant_id"] not in scope
    ]
    return {
        "schema_version": 1,
        "scenario_id": scenario["scenario_id"],
        "adjusted_scenario_id": adjusted["scenario_id"],
        "changes": changes,
        "affected_tenants": affected,
        "affected_device_groups": affected_groups,
        "unaffected_tenants": unaffected,
        "recompute_scope": {
            "mode": "local_connected_component",
            "tenant_count": len(affected),
            "device_group_count": len(affected_groups),
            "uses_full_scenario": False,
            "local_input_sha256": canonical_sha256(
                filter_scenario_to_tenants(adjusted, affected)
            ),
            "adjusted_input_sha256": canonical_sha256(adjusted),
        },
        "incremental": category_payload,
        "full_recompute_comparison": comparison,
    }
