"""Per-partition difference attribution across dictionary/partition events."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from .aggregator import partition_metric_total, row_matches_filters, rows_metric_total

MERGE_CATEGORY = "PARTITION_MERGE_ROW_MIGRATION"
NEW_CODE_CATEGORY = "NEW_CODE_CALIBER"
PARAM_CATEGORY = "PARAM_NORMALIZATION_DIFF"


def _case_total(case_result: dict[str, Any], metric_name: str) -> int | float:
    return sum(int(row["metrics"].get(metric_name, 0) or 0) for row in case_result.get("rows", []))


def _metric_definition(query: dict[str, Any], metric_name: str) -> dict[str, str]:
    for metric in query.get("metrics", []):
        if metric["name"] == metric_name:
            return metric
    return {"name": metric_name, "agg": "SUM", "column": "person_count"}


def _normalization_map(case_result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {record["field"]: record for record in case_result.get("normalizations", [])}


def _build_partition_comparison(catalog: Any, before: dict[str, Any],
                                after: dict[str, Any], metric_name: str) -> list[dict[str, Any]]:
    before_decisions = {
        item["partition_id"]: item
        for item in ((before.get("visibility") or {}).get("visible", [])
                      + (before.get("visibility") or {}).get("clipped", []))
    }
    after_decisions = {
        item["partition_id"]: item
        for item in ((after.get("visibility") or {}).get("visible", [])
                      + (after.get("visibility") or {}).get("clipped", []))
    }
    comparison: list[dict[str, Any]] = []
    for partition in catalog.partitions:
        partition_id = partition["partition_id"]
        before_decision = before_decisions.get(partition_id, {})
        after_decision = after_decisions.get(partition_id, {})
        comparison.append(
            {
                "partition_id": partition_id,
                "partition_name": partition["partition_name"],
                "dictionary_version": partition["dictionary_version"],
                "effective_at": partition["effective_at"],
                "before": {
                    "visible": before_decision.get("visible", False),
                    "clip_reason_code": before_decision.get("clip_reason_code"),
                    "aggregate_total": (
                        partition_metric_total(before.get("partition_aggregates", []), partition_id, metric_name)
                        if before.get("status") == "OK" and before_decision.get("visible")
                        else None
                    ),
                },
                "after": {
                    "visible": after_decision.get("visible", False),
                    "clip_reason_code": after_decision.get("clip_reason_code"),
                    "aggregate_total": (
                        partition_metric_total(after.get("partition_aggregates", []), partition_id, metric_name)
                        if after.get("status") == "OK" and after_decision.get("visible")
                        else None
                    ),
                },
            }
        )
    return comparison


def build_comparison(comparison: dict[str, Any], cases_by_id: dict[str, dict[str, Any]],
                     catalog: Any) -> dict[str, Any]:
    before = cases_by_id[comparison["before_case_id"]]
    after = cases_by_id[comparison["after_case_id"]]
    query = catalog.queries_by_id[comparison["query_id"]]
    metric_name = comparison["metric"]
    metric_def = _metric_definition(query, metric_name)

    before_total = _case_total(before, metric_name) if before.get("status") == "OK" else None
    after_total = _case_total(after, metric_name) if after.get("status") == "OK" else None
    total_delta = (after_total - before_total) if before_total is not None and after_total is not None else None

    report: dict[str, Any] = {
        "comparison_id": comparison["comparison_id"],
        "title": comparison.get("title", ""),
        "query_id": comparison["query_id"],
        "before_case_id": comparison["before_case_id"],
        "after_case_id": comparison["after_case_id"],
        "event_ids": comparison.get("event_ids", []),
        "metric": metric_name,
        "before_binding": before.get("binding"),
        "after_binding": after.get("binding"),
        "before_status": before.get("status"),
        "after_status": after.get("status"),
        "before_total": before_total,
        "after_total": after_total,
        "total_delta": total_delta,
        "partition_comparison": _build_partition_comparison(catalog, before, after, metric_name),
        "normalization_diff": [],
        "attribution_items": [],
        "reconciliation": {},
    }

    if before.get("status") != "OK" or after.get("status") != "OK":
        report["attribution_error"] = {
            "before_error": before.get("error"),
            "after_error": after.get("error"),
        }
        return report

    before_norm = _normalization_map(before)
    after_norm = _normalization_map(after)
    for parameter_name in sorted(set(before_norm) | set(after_norm)):
        bn = before_norm.get(parameter_name)
        an = after_norm.get(parameter_name)
        if bn and an and (bn.get("codes") != an.get("codes")
                          or bn.get("canonical_keys") != an.get("canonical_keys")):
            report["normalization_diff"].append(
                {
                    "parameter": parameter_name,
                    "mapped_column": an.get("mapped_column", bn.get("mapped_column")),
                    "before": {
                        "domain": bn.get("domain"),
                        "codes": bn.get("codes"),
                        "canonical_keys": bn.get("canonical_keys"),
                        "normalization_kind": bn.get("normalization_kind"),
                    },
                    "after": {
                        "domain": an.get("domain"),
                        "codes": an.get("codes"),
                        "canonical_keys": an.get("canonical_keys"),
                        "normalization_kind": an.get("normalization_kind"),
                    },
                    "canonical_aligned": bn.get("canonical_keys") == an.get("canonical_keys"),
                }
            )

    attribution_items: list[dict[str, Any]] = []
    comparison_id = comparison["comparison_id"]

    for event_id in comparison.get("event_ids", []):
        event = catalog.events_by_id.get(event_id)
        if not event:
            continue

        for edge in event.get("lineage", []) or []:
            source_id = edge["from_partition_id"]
            target_id = edge["to_partition_id"]
            source_value = partition_metric_total(
                before.get("partition_aggregates", []), source_id, metric_name
            )
            target_rows = catalog.facts_by_partition.get(target_id, [])
            migrated_rows = [
                row for row in target_rows
                if row.get("source_partition_id") == source_id
                and row_matches_filters(row, after.get("normalized_filters", {}))
            ]
            migrated_value = rows_metric_total(migrated_rows, metric_def)
            target_total = partition_metric_total(
                after.get("partition_aggregates", []), target_id, metric_name
            )
            attribution_items.append(
                {
                    "attribution_id": f"ATTR-{comparison_id}-MERGE-{source_id}-{target_id}-{metric_name}",
                    "comparison_id": comparison_id,
                    "reason_category": MERGE_CATEGORY,
                    "event_id": event_id,
                    "query_id": comparison["query_id"],
                    "metric": metric_name,
                    "before_partition_id": source_id,
                    "after_partition_id": target_id,
                    "dimension_key": None,
                    "value_before": source_value,
                    "value_after": migrated_value,
                    "delta": migrated_value - source_value,
                    "evidence": {
                        "lineage_id": edge.get("lineage_id"),
                        "strategy": edge.get("strategy"),
                        "source_visible_in_before": source_id in before["visibility"]["visible_partition_ids"],
                        "target_visible_in_after": target_id in after["visibility"]["visible_partition_ids"],
                        "migrated_matching_cells": len(migrated_rows),
                        "target_partition_total": target_total,
                        "guardrail": "旧源分区在切换后被版本归属裁剪，目标分区按血缘承接，避免双计。",
                    },
                }
            )

        for added_code in (event.get("changes", {}) or {}).get("added_code_values", []) or []:
            field_name = added_code["field"]
            code = added_code["code"]
            for target_id in sorted(after["visibility"]["visible_partition_ids"]):
                matching_rows = [
                    row for row in catalog.facts_by_partition.get(target_id, [])
                    if row.get(field_name) == code
                    and row_matches_filters(row, after.get("normalized_filters", {}))
                ]
                if not matching_rows:
                    continue
                code_value = rows_metric_total(matching_rows, metric_def)
                attribution_items.append(
                    {
                        "attribution_id": f"ATTR-{comparison_id}-NEWCODE-{field_name}-{code}-{target_id}-{metric_name}",
                        "comparison_id": comparison_id,
                        "reason_category": NEW_CODE_CATEGORY,
                        "event_id": event_id,
                        "query_id": comparison["query_id"],
                        "metric": metric_name,
                        "before_partition_id": None,
                        "after_partition_id": target_id,
                        "dimension_key": {"code_field": field_name, "code": code},
                        "value_before": 0,
                        "value_after": code_value,
                        "delta": code_value,
                        "evidence": {
                            "code_label": added_code.get("label"),
                            "domain_change": added_code.get("domain"),
                            "matching_cells": len(matching_rows),
                            "before_version": event.get("before_version"),
                            "after_version": event.get("after_version"),
                        },
                    }
                )

    for normalization_diff in report["normalization_diff"]:
        after_norm_record = after_norm[normalization_diff["parameter"]]
        if after_norm_record.get("normalization_kind") != "ALIAS_EXPANSION":
            continue
        parameter_name = normalization_diff["parameter"]
        source_partition_ids = [
            partition_id
            for partition_id in before["visibility"]["visible_partition_ids"]
            if partition_metric_total(before.get("partition_aggregates", []), partition_id, metric_name) > 0
        ]
        edge_rows_by_target: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for target_id in after["visibility"]["visible_partition_ids"]:
            for row in catalog.facts_by_partition.get(target_id, []):
                if row.get("source_partition_id") in source_partition_ids and row_matches_filters(
                    row, after.get("normalized_filters", {})
                ):
                    edge_rows_by_target[target_id].append(row)
        edges = []
        for target_id in sorted(edge_rows_by_target):
            rows = edge_rows_by_target[target_id]
            province_codes = sorted({str(row.get("inflow_province_code")) for row in rows})
            edges.append(
                {
                    "partition_id": target_id,
                    "aggregate_total": rows_metric_total(rows, metric_def),
                    "matching_cells": len(rows),
                    "normalized_province_codes": province_codes,
                }
            )
        attribution_items.append(
            {
                "attribution_id": f"ATTR-{comparison_id}-PARAM-EXPANSION-{parameter_name}-{metric_name}",
                "comparison_id": comparison_id,
                "reason_category": PARAM_CATEGORY,
                "event_id": comparison.get("event_ids", [])[0] if comparison.get("event_ids") else None,
                "query_id": comparison["query_id"],
                "metric": metric_name,
                "before_partition_id": source_partition_ids[0] if len(source_partition_ids) == 1 else None,
                "before_partition_ids": source_partition_ids,
                "after_partition_id": None,
                "dimension_key": {"parameter": parameter_name},
                "value_before": before_total,
                "value_after": after_total,
                "delta": total_delta,
                "partition_edges": edges,
                "evidence": {
                    "normalization_diff": normalization_diff,
                    "mapping_type": "VERSION_CODE_DOMAIN_ALIAS_EXPANSION",
                    "guardrail": "同一原始写法在V1解析为旧大区码，在V2展开为成员省码；按目标分区逐边归因。",
                },
            }
        )

    attribution_items.sort(key=lambda item: item["attribution_id"])
    report["attribution_items"] = attribution_items

    merge_delta = sum(
        int(item["delta"] or 0)
        for item in attribution_items
        if item["reason_category"] == MERGE_CATEGORY
    )
    new_code_delta = sum(
        int(item["delta"] or 0)
        for item in attribution_items
        if item["reason_category"] == NEW_CODE_CATEGORY
    )
    param_delta = sum(
        int(item["delta"] or 0)
        for item in attribution_items
        if item["reason_category"] == PARAM_CATEGORY
    )
    report["reconciliation"] = {
        "total_delta": total_delta,
        "merge_migration_net_delta": merge_delta,
        "new_code_caliber_delta": new_code_delta,
        "parameter_normalization_net_delta": param_delta,
        "unexplained_delta": (
            total_delta - merge_delta - new_code_delta - param_delta
            if total_delta is not None
            else None
        ),
        "category_counts": {
            MERGE_CATEGORY: sum(item["reason_category"] == MERGE_CATEGORY for item in attribution_items),
            NEW_CODE_CATEGORY: sum(item["reason_category"] == NEW_CODE_CATEGORY for item in attribution_items),
            PARAM_CATEGORY: sum(item["reason_category"] == PARAM_CATEGORY for item in attribution_items),
        },
    }
    return report


def build_all_comparisons(engine_cases: list[dict[str, Any]], catalog: Any) -> list[dict[str, Any]]:
    cases_by_id = {case["case_id"]: case for case in engine_cases}
    return [build_comparison(comparison, cases_by_id, catalog) for comparison in catalog.comparisons]
