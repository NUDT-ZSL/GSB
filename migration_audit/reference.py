"""Independent oracle for column resolution, visibility and attribution.

This module deliberately reads the generated JSON/JSONL files and implements
the same contract with separate small functions.  It must not import
``engine``, ``attribution`` or ``trajectory``.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

TIME_REASON = "CLIP_EFFECTIVE_TIME_AFTER_SESSION_ANCHOR"
OWNER_REASON = "CLIP_DICTIONARY_OWNER_MISMATCH"
MERGE_CATEGORY = "PARTITION_MERGE_ROW_MIGRATION"
NEW_CODE_CATEGORY = "NEW_CODE_CALIBER"
PARAM_CATEGORY = "PARAM_NORMALIZATION_DIFF"


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _dt(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _tokens(text: str) -> list[str]:
    return re.findall(r"[A-Za-z_][A-Za-z0-9_]*", text)


def _split_commas(text: str) -> list[str]:
    result: list[str] = []
    depth = 0
    current: list[str] = []
    for char in text:
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        if char == "," and depth == 0:
            result.append("".join(current).strip())
            current = []
        else:
            current.append(char)
    if "".join(current).strip():
        result.append("".join(current).strip())
    return result


def reference_extract_columns(sql: str) -> list[str]:
    """A separate clause-aware column extractor used by the oracle."""
    text = re.sub(r"\s+", " ", sql).strip().rstrip(";")
    lower = text.upper()
    columns: list[str] = []

    def remember(name: str) -> None:
        if name and name not in columns and name.upper() not in {
            "SELECT", "FROM", "WHERE", "GROUP", "BY", "ORDER", "ASC", "DESC",
            "AND", "OR", "IN", "IS", "NULL", "AS", "COUNT", "SUM",
        }:
            columns.append(name)

    select_match = re.search(r"\bSELECT\b(.*?)\bFROM\b", text, re.I | re.S)
    if select_match:
        for item in _split_commas(select_match.group(1)):
            expression = re.split(r"\s+AS\s+", item, flags=re.I)[0]
            function = re.match(r"[A-Za-z_]\w*\s*\((.*)\)\s*$", expression, re.S)
            if function:
                if function.group(1).strip() != "*":
                    for token in _tokens(function.group(1)):
                        remember(token)
            else:
                tokens = _tokens(expression)
                if tokens:
                    remember(tokens[0])

    where_match = re.search(r"\bWHERE\b(.*?)(?:\bGROUP\s+BY\b|\bORDER\s+BY\b|$)", text, re.I | re.S)
    if where_match:
        where = re.sub(r"'[^']*'", "''", where_match.group(1))
        where = re.sub(r":[A-Za-z_]\w*", " ", where)
        for token in _tokens(where):
            remember(token)

    group_match = re.search(r"\bGROUP\s+BY\b(.*?)(?:\bORDER\s+BY\b|$)", text, re.I | re.S)
    if group_match:
        for item in _split_commas(group_match.group(1)):
            tokens = _tokens(item)
            if tokens:
                remember(tokens[0])

    order_match = re.search(r"\bORDER\s+BY\b(.*)$", text, re.I | re.S)
    if order_match:
        for item in _split_commas(order_match.group(1)):
            tokens = _tokens(item)
            if tokens:
                remember(tokens[0])
    return columns


def reference_normalize(domain: dict[str, Any], raw: Any) -> dict[str, Any]:
    values = list(raw) if isinstance(raw, (list, tuple)) else [raw]
    entries = domain.get("entries", [])
    by_alias: dict[str, dict[str, Any]] = {}
    for entry in entries:
        candidates = [entry.get("code"), entry.get("label"), *entry.get("aliases", [])]
        for candidate in candidates:
            if candidate is not None:
                by_alias.setdefault(str(candidate).strip().casefold(), entry)
    expansions = {
        str(alias).strip().casefold(): codes
        for alias, codes in (domain.get("alias_expansions") or {}).items()
    }

    codes: list[str] = []
    canonicals: list[str] = []
    kind = "DIRECT_CODE_OR_ALIAS"
    for value in values:
        key = str(value).strip().casefold()
        if key in expansions:
            kind = "ALIAS_EXPANSION"
            for code in expansions[key]:
                if code not in codes:
                    codes.append(code)
                    entry = next((item for item in entries if item["code"] == code), None)
                    canonical = entry.get("canonical", code) if entry else code
                    if canonical not in canonicals:
                        canonicals.append(canonical)
            continue
        entry = by_alias.get(key)
        if entry is None:
            raise KeyError(str(value))
        code = str(entry["code"])
        canonical = str(entry.get("canonical", code))
        if code not in codes:
            codes.append(code)
        if canonical not in canonicals:
            canonicals.append(canonical)
    return {"codes": codes, "canonical_keys": canonicals, "normalization_kind": kind}


def reference_visibility(partitions: list[dict[str, Any]], version_number: int,
                          started_at: str) -> dict[str, dict[str, Any]]:
    anchor = _dt(started_at)
    result: dict[str, dict[str, Any]] = {}
    for partition in partitions:
        time_ok = _dt(partition["effective_at"]) <= anchor
        owner_ok = int(partition["dictionary_version"]) == version_number
        if time_ok and owner_ok:
            reason = None
            visible = True
        elif not time_ok:
            reason = TIME_REASON
            visible = False
        else:
            reason = OWNER_REASON
            visible = False
        result[partition["partition_id"]] = {
            "visible": visible,
            "clip_reason_code": reason,
            "time_ok": time_ok,
            "owner_ok": owner_ok,
        }
    return result


def _row_matches(row: dict[str, Any], filters: dict[str, list[str]]) -> bool:
    return all(row.get(field) in set(codes) for field, codes in filters.items() if codes)


def _sum_metric(rows: list[dict[str, Any]], metric: dict[str, Any]) -> int:
    if metric.get("agg") == "COUNT_STAR":
        return len(rows)
    return sum(int(row.get(metric.get("column", "person_count"), 0) or 0) for row in rows)


def run_reference(storage_root: str | Path = "storage") -> dict[str, Any]:
    root = Path(storage_root)
    versions_doc = _read_json(root / "dictionary_versions.json")
    partitions_doc = _read_json(root / "partitions.json")
    events_doc = _read_json(root / "events.json")
    sessions_doc = _read_json(root / "sessions.json")
    queries_doc = _read_json(root / "queries.json")

    versions = {int(version["version"]): version for version in versions_doc["versions"]}
    columns_index = {
        number: {column["name"]: column for column in version.get("columns", [])}
        for number, version in versions.items()
    }
    partitions = sorted(partitions_doc["partitions"], key=lambda item: item["partition_id"])
    events = {event["event_id"]: event for event in events_doc["events"]}
    sessions = {session["session_id"]: session for session in sessions_doc["sessions"]}
    queries = {query["query_id"]: query for query in queries_doc["queries"]}

    facts: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for path in sorted((root / "partition_samples").glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                facts[row["partition_id"]].append(row)

    reference_cases: dict[str, dict[str, Any]] = {}
    case_results: dict[str, dict[str, Any]] = {}

    for case in queries_doc["cases"]:
        case_id = case["case_id"]
        query = queries[case["query_id"]]
        session = sessions[case["session_id"]]
        version_number = int(session["bound_version"])
        version = versions[version_number]
        parsed_columns = reference_extract_columns(query["sql"])
        undefined = [name for name in parsed_columns if name not in columns_index[version_number]]

        ref_case: dict[str, Any] = {
            "case_id": case_id,
            "query_id": query["query_id"],
            "session_id": session["session_id"],
            "binding_version": version_number,
            "status": "OK",
            "error_code": None,
            "error_column": None,
            "error_field": None,
            "parsed_columns": parsed_columns,
            "resolved_columns": [name for name in parsed_columns if name in columns_index[version_number]],
            "undefined_columns": undefined,
            "normalizations": [],
            "filters": {},
            "visibility": {},
            "partition_totals": {},
        }

        if undefined:
            ref_case["status"] = "ERROR"
            ref_case["error_code"] = "E_COL_UNDEFINED"
            ref_case["error_column"] = undefined[0]
            reference_cases[case_id] = ref_case
            case_results[case_id] = ref_case
            continue

        normalize_failed = False
        for parameter_name, raw in query.get("parameters", {}).items():
            mapped_column = query["parameter_fields"][parameter_name]
            domain_name = columns_index[version_number][mapped_column].get("code_domain")
            domain = version["code_domains"][domain_name]
            try:
                normalized = reference_normalize(domain, raw)
            except KeyError:
                ref_case["status"] = "ERROR"
                ref_case["error_code"] = "E_PARAM_NORMALIZE"
                ref_case["error_field"] = parameter_name
                normalize_failed = True
                break
            record = {
                "field": parameter_name,
                "mapped_column": mapped_column,
                "domain": domain_name,
                "codes": normalized["codes"],
                "canonical_keys": normalized["canonical_keys"],
                "normalization_kind": normalized["normalization_kind"],
            }
            ref_case["normalizations"].append(record)
            ref_case["filters"][mapped_column] = normalized["codes"]

        if normalize_failed:
            reference_cases[case_id] = ref_case
            case_results[case_id] = ref_case
            continue

        ref_case["visibility"] = reference_visibility(
            partitions, version_number, session["started_at"]
        )

        metric = next(item for item in query["metrics"] if item["name"] == "migration_count")
        for partition in partitions:
            partition_id = partition["partition_id"]
            if not ref_case["visibility"][partition_id]["visible"]:
                continue
            matching = [
                row for row in facts.get(partition_id, [])
                if _row_matches(row, ref_case["filters"])
            ]
            ref_case["partition_totals"][partition_id] = {
                "migration_count": _sum_metric(matching, metric),
                "fact_row_count": len(matching),
            }

        reference_cases[case_id] = ref_case
        case_results[case_id] = ref_case

    reference_comparisons: dict[str, dict[str, Any]] = {}
    for comparison in queries_doc.get("comparisons", []):
        before = case_results[comparison["before_case_id"]]
        after = case_results[comparison["after_case_id"]]
        metric_name = comparison["metric"]
        before_total = sum(item.get(metric_name, 0) for item in before["partition_totals"].values())
        after_total = sum(item.get(metric_name, 0) for item in after["partition_totals"].values())
        attribution_items: list[dict[str, Any]] = []

        for event_id in comparison.get("event_ids", []):
            event = events[event_id]
            query = queries[comparison["query_id"]]
            metric_def = next(item for item in query["metrics"] if item["name"] == metric_name)

            for edge in event.get("lineage", []) or []:
                source_id = edge["from_partition_id"]
                target_id = edge["to_partition_id"]
                source_value = int(before["partition_totals"].get(source_id, {}).get(metric_name, 0))
                migrated_rows = [
                    row for row in facts.get(target_id, [])
                    if row.get("source_partition_id") == source_id and _row_matches(row, after["filters"])
                ]
                migrated_value = _sum_metric(migrated_rows, metric_def)
                attribution_items.append({
                    "attribution_id": f"ATTR-{comparison['comparison_id']}-MERGE-{source_id}-{target_id}-{metric_name}",
                    "reason_category": MERGE_CATEGORY,
                    "before_partition_id": source_id,
                    "after_partition_id": target_id,
                    "value_before": source_value,
                    "value_after": migrated_value,
                    "delta": migrated_value - source_value,
                })

            for added_code in (event.get("changes", {}) or {}).get("added_code_values", []) or []:
                field_name = added_code["field"]
                code = added_code["code"]
                for target_id in sorted(after["visibility"]):
                    if not after["visibility"][target_id]["visible"]:
                        continue
                    matching = [
                        row for row in facts.get(target_id, [])
                        if row.get(field_name) == code and _row_matches(row, after["filters"])
                    ]
                    if not matching:
                        continue
                    value = _sum_metric(matching, metric_def)
                    attribution_items.append({
                        "attribution_id": f"ATTR-{comparison['comparison_id']}-NEWCODE-{field_name}-{code}-{target_id}-{metric_name}",
                        "reason_category": NEW_CODE_CATEGORY,
                        "before_partition_id": None,
                        "after_partition_id": target_id,
                        "value_before": 0,
                        "value_after": value,
                        "delta": value,
                    })

        expansion_records = [
            record for record in after["normalizations"]
            if record["normalization_kind"] == "ALIAS_EXPANSION"
        ]
        for record in expansion_records:
            source_ids = [
                partition_id for partition_id, totals in before["partition_totals"].items()
                if int(totals.get(metric_name, 0)) > 0
            ]
            edges = []
            edge_rows_by_target: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for target_id in after["partition_totals"]:
                for row in facts.get(target_id, []):
                    if row.get("source_partition_id") in source_ids and _row_matches(row, after["filters"]):
                        edge_rows_by_target[target_id].append(row)
            for target_id in sorted(edge_rows_by_target):
                rows = edge_rows_by_target[target_id]
                edges.append({
                    "partition_id": target_id,
                    "aggregate_total": _sum_metric(rows, next(item for item in queries[comparison["query_id"]]["metrics"] if item["name"] == metric_name)),
                    "matching_cells": len(rows),
                })
            attribution_items.append({
                "attribution_id": f"ATTR-{comparison['comparison_id']}-PARAM-EXPANSION-{record['field']}-{metric_name}",
                "reason_category": PARAM_CATEGORY,
                "before_partition_id": source_ids[0] if len(source_ids) == 1 else None,
                "after_partition_id": None,
                "value_before": before_total,
                "value_after": after_total,
                "delta": after_total - before_total,
                "partition_edges": edges,
            })

        attribution_items.sort(key=lambda item: item["attribution_id"])
        reference_comparisons[comparison["comparison_id"]] = {
            "comparison_id": comparison["comparison_id"],
            "before_case_id": comparison["before_case_id"],
            "after_case_id": comparison["after_case_id"],
            "before_total": before_total,
            "after_total": after_total,
            "delta": after_total - before_total,
            "partition_totals_before": before["partition_totals"],
            "partition_totals_after": after["partition_totals"],
            "attribution_items": attribution_items,
        }

    return {
        "reference_schema": "independent-visibility-and-attribution-v1",
        "seed": versions_doc.get("seed"),
        "cases": reference_cases,
        "comparisons": reference_comparisons,
    }
