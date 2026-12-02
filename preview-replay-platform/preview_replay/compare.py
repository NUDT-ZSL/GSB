"""影子新版本 vs 基线旧版本两次独立回放的逐字段比对。"""

from __future__ import annotations

from typing import Any


def comparable_view(record: dict[str, Any]) -> dict[str, Any]:
    result = record["result"]
    return {
        "status": result["status"],
        "latency_ms": int(result["latency_ms"]),
        "preview_fingerprint": result.get("preview_fingerprint"),
        "write_kind": result.get("write_kind", "none"),
        "error_code": result.get("error_code"),
        "degraded": bool(result.get("degraded")),
    }


def compare_runs(shadow_result: dict[str, Any], baseline_result: dict[str, Any],
                 config: dict[str, Any]) -> dict[str, Any]:
    fields = list(config["diff"]["compare_fields"])
    shadow_by_id = {rec["request_id"]: rec for rec in shadow_result["records"]}
    baseline_by_id = {rec["request_id"]: rec for rec in baseline_result["records"]}

    diffs: list[dict[str, Any]] = []
    identical: list[str] = []
    field_frequency: dict[str, int] = {field: 0 for field in fields}

    for shadow_rec in shadow_result["records"]:
        rid = shadow_rec["request_id"]
        baseline_rec = baseline_by_id.get(rid)
        if baseline_rec is None:
            diffs.append({
                "request_id": rid,
                "channel": shadow_rec["channel"],
                "tenant_id": shadow_rec["tenant_id"],
                "changed_fields": [{"field": "_missing_baseline_record",
                                    "shadow_value": "present", "baseline_value": None}],
            })
            continue
        shadow_view = comparable_view(shadow_rec)
        baseline_view = comparable_view(baseline_rec)
        changed = []
        for field in fields:
            if shadow_view[field] != baseline_view[field]:
                changed.append({
                    "field": field,
                    "shadow_value": shadow_view[field],
                    "baseline_value": baseline_view[field],
                })
                field_frequency[field] += 1
        if changed:
            diffs.append({
                "request_id": rid,
                "channel": shadow_rec["channel"],
                "tenant_id": shadow_rec["tenant_id"],
                "arrival_ms": shadow_rec["arrival_ms"],
                "changed_fields": changed,
                "changed_field_names": [item["field"] for item in changed],
                "shadow_status": shadow_rec["result"]["status"],
                "baseline_status": baseline_rec["result"]["status"],
            })
        else:
            identical.append(rid)

    return {
        "schema": "plate-preview-diff/v1",
        "compared_fields": fields,
        "comparison_rule": "对同一 request_id 的两次独立回放结果，按声明字段逐字段严格相等比较；"
                           "任一字段不同即列入差异清单，全部相等则不计入",
        "total_requests": len(shadow_result["records"]),
        "diff_count": len(diffs),
        "identical_count": len(identical),
        "identical_request_ids": identical,
        "changed_field_frequency": field_frequency,
        "diffs": diffs,
    }
