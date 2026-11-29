"""Dependency-derived partial recomputation and full-result comparison."""

from __future__ import annotations

import json
from typing import Any

from .engine import (
    build_report,
    request_dependency_keys,
    simulate_selected_requests,
)
from .model import DonationModel

_MISSING = object()


def _canonical(value: Any) -> str:
    if value is _MISSING:
        return '"<missing>"'
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def changed_policy_selectors(
    baseline_model: DonationModel, adjusted_model: DonationModel
) -> list[dict[str, Any]]:
    changes: list[dict[str, Any]] = []
    base_channels = baseline_model.channel_weight_signature()
    adjusted_channels = adjusted_model.channel_weight_signature()
    for channel_id in sorted(set(base_channels) | set(adjusted_channels)):
        before = base_channels.get(channel_id, {})
        after = adjusted_channels.get(channel_id, {})
        if _canonical(before) == _canonical(after):
            continue
        changed_clients = sorted(
            client_id
            for client_id in set(before) | set(after)
            if _canonical(before.get(client_id, {}))
            != _canonical(after.get(client_id, {}))
        )
        changes.append(
            {
                "kind": "channel_weights",
                "selector": f"channel:{channel_id}",
                "channel_id": channel_id,
                "changed_client_ids": changed_clients,
            }
        )

    base_interfaces = baseline_model.interface_signature()
    adjusted_interfaces = adjusted_model.interface_signature()
    for key in sorted(set(base_interfaces) | set(adjusted_interfaces)):
        before = base_interfaces.get(key)
        after = adjusted_interfaces.get(key)
        instance_id = (before or after)["instance_id"]
        interface_type = (before or after)["interface_type"]
        selector = f"instance:{instance_id}/interface:{interface_type}"
        before_encodings = (
            before["available_encodings"] if before is not None else _MISSING
        )
        after_encodings = (
            after["available_encodings"] if after is not None else _MISSING
        )
        if _canonical(before_encodings) != _canonical(after_encodings):
            changes.append(
                {
                    "kind": "interface_encodings",
                    "selector": selector,
                    "instance_id": instance_id,
                    "interface_type": interface_type,
                    "before": (
                        before_encodings if before_encodings is not _MISSING else None
                    ),
                    "after": (
                        after_encodings if after_encodings is not _MISSING else None
                    ),
                }
            )
        before_fallback = (
            before["allow_plaintext_fallback"] if before is not None else _MISSING
        )
        after_fallback = (
            after["allow_plaintext_fallback"] if after is not None else _MISSING
        )
        if _canonical(before_fallback) != _canonical(after_fallback):
            changes.append(
                {
                    "kind": "interface_fallback",
                    "selector": selector,
                    "instance_id": instance_id,
                    "interface_type": interface_type,
                    "before": (
                        before_fallback if before_fallback is not _MISSING else None
                    ),
                    "after": (
                        after_fallback if after_fallback is not _MISSING else None
                    ),
                }
            )
    return sorted(changes, key=lambda item: (item["selector"], item["kind"]))


def _diff_values(
    expected: Any,
    actual: Any,
    path: str,
    output: list[dict[str, Any]],
) -> None:
    if isinstance(expected, dict) and isinstance(actual, dict):
        for key in sorted(set(expected) | set(actual)):
            child = f"{path}.{key}" if path else key
            left = expected.get(key, _MISSING)
            right = actual.get(key, _MISSING)
            _diff_values(left, right, child, output)
        return
    if isinstance(expected, list) and isinstance(actual, list):
        limit = max(len(expected), len(actual))
        for index in range(limit):
            left = expected[index] if index < len(expected) else _MISSING
            right = actual[index] if index < len(actual) else _MISSING
            _diff_values(left, right, f"{path}[{index}]", output)
        return
    if expected is _MISSING and actual is _MISSING:
        return
    if expected is _MISSING or actual is _MISSING or expected != actual:
        output.append(
            {
                "field": path or "$",
                "full_value": (
                    "<missing>" if expected is _MISSING else expected
                ),
                "incremental_value": (
                    "<missing>" if actual is _MISSING else actual
                ),
            }
        )


def _request_field_differences(
    full_results: list[dict[str, Any]],
    compared_results: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    full_by_id = {item["request_id"]: item for item in full_results}
    compared_by_id = {item["request_id"]: item for item in compared_results}
    differences: list[dict[str, Any]] = []
    for request_id in sorted(set(full_by_id) | set(compared_by_id)):
        fields: list[dict[str, Any]] = []
        _diff_values(
            full_by_id.get(request_id, _MISSING),
            compared_by_id.get(request_id, _MISSING),
            "",
            fields,
        )
        if fields:
            differences.append(
                {
                    "request_id": request_id,
                    "difference_count": len(fields),
                    "fields": fields,
                }
            )
    return differences


def run_incremental_comparison(
    baseline_model: DonationModel,
    adjusted_model: DonationModel,
    baseline_report: dict[str, Any],
) -> dict[str, Any]:
    selectors = changed_policy_selectors(baseline_model, adjusted_model)
    changed_keys = {item["selector"] for item in selectors}
    dependencies = request_dependency_keys(baseline_model)
    affected_ids = [
        request["id"]
        for request in baseline_model.requests
        if any(key in changed_keys for key in dependencies.get(request["id"], []))
    ]
    affected_set = set(affected_ids)
    baseline_by_id = {
        item["request_id"]: item for item in baseline_report["request_results"]
    }
    recomputed = simulate_selected_requests(adjusted_model, affected_set)
    recomputed_by_id = {item["request_id"]: item for item in recomputed}
    combined: list[dict[str, Any]] = []
    reused_ids: list[str] = []
    for request in adjusted_model.requests:
        request_id = request["id"]
        if request_id in affected_set:
            combined.append(recomputed_by_id[request_id])
        else:
            combined.append(baseline_by_id[request_id])
            reused_ids.append(request_id)

    full_results = simulate_selected_requests(adjusted_model)
    differences = _request_field_differences(full_results, combined)
    baseline_changed_fields = _request_field_differences(full_results, baseline_report["request_results"])
    changed_request_ids = sorted(
        item["request_id"] for item in baseline_changed_fields
    )
    unaffected_changes = sorted(set(changed_request_ids) - affected_set)
    incremental_report = build_report(adjusted_model, combined)
    full_report = build_report(adjusted_model, full_results)

    recomputed_ids = sorted(recomputed_by_id)
    only_affected_recomputed = set(recomputed_ids) == affected_set
    consistent = (
        not differences
        and not unaffected_changes
        and only_affected_recomputed
        and len(combined) == len(full_results)
    )
    conclusion = (
        "增量重算与全量重算逐请求逐字段一致，受影响集合覆盖全部实际变化。"
        if consistent
        else "增量重算与全量重算存在偏差，请检查差异清单及未覆盖变化。"
    )
    return {
        "changed_policy_selectors": selectors,
        "affected_request_count": len(affected_ids),
        "affected_request_ids": affected_ids,
        "recomputed_request_count": len(recomputed_ids),
        "recomputed_request_ids": recomputed_ids,
        "reused_request_count": len(reused_ids),
        "reused_request_ids": reused_ids,
        "full_recomputed_count": len(full_results),
        "compared_request_count": len(combined),
        "changed_request_count": len(changed_request_ids),
        "changed_request_ids": changed_request_ids,
        "unaffected_request_changes": unaffected_changes,
        "differences": differences,
        "consistent": consistent,
        "conclusion": conclusion,
        "recomputed_request_results": recomputed,
        "incremental_report_summary": incremental_report["summary"],
        "adjusted_full_report": full_report,
    }
