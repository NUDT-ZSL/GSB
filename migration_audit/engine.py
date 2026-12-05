"""Main adjudication pipeline: bind version, resolve, normalize, scan, aggregate."""

from __future__ import annotations

from typing import Any

from .aggregator import aggregate_partitions
from .catalog import Catalog, parse_logical_time
from .errors import AdjudicationError, ColumnUndefinedError
from .normalization import normalize_value
from .query_parser import parse_sql

CLIP_TIME = "CLIP_EFFECTIVE_TIME_AFTER_SESSION_ANCHOR"
CLIP_OWNER = "CLIP_DICTIONARY_OWNER_MISMATCH"

VISIBILITY_RULE = (
    "visible iff partition.effective_at <= session.started_at "
    "and partition.dictionary_version == session.bound_version"
)


def resolve_active_version_at(catalog: Catalog, started_at: str) -> int | None:
    """Resolve the active dictionary pointer from published/rollback events."""
    anchor = parse_logical_time(started_at)
    active_version: int | None = None
    dictionary_event_types = {"DICTIONARY_VERSION_PUBLISHED", "DICTIONARY_ROLLBACK"}
    for event in catalog.events:
        if parse_logical_time(event["occurred_at"]) <= anchor:
            if event.get("event_type") in dictionary_event_types and event.get("after_version") is not None:
                active_version = int(event["after_version"])
    if active_version is None:
        eligible = [
            int(version["version"])
            for version in catalog.versions
            if parse_logical_time(version["effective_at"]) <= anchor
        ]
        active_version = max(eligible) if eligible else None
    return active_version


def evaluate_visibility(partitions: list[dict[str, Any]], version: dict[str, Any],
                        session_started_at: str) -> dict[str, Any]:
    anchor = parse_logical_time(session_started_at)
    version_number = int(version["version"])
    decisions: list[dict[str, Any]] = []

    for partition in sorted(partitions, key=lambda item: item["partition_id"]):
        effective_at = parse_logical_time(partition["effective_at"])
        time_ok = effective_at <= anchor
        owner_ok = int(partition["dictionary_version"]) == version_number

        decision: dict[str, Any] = {
            "partition_id": partition["partition_id"],
            "partition_name": partition["partition_name"],
            "coverage": partition.get("coverage", {}),
            "effective_at": partition["effective_at"],
            "retired_at": partition.get("retired_at"),
            "dictionary_version": partition["dictionary_version"],
            "reorganization": partition.get("reorganization"),
            "predicate_time_ok": time_ok,
            "predicate_owner_ok": owner_ok,
            "visible": time_ok and owner_ok,
            "clip_reason_code": None,
            "clip_reason": None,
        }

        if not decision["visible"]:
            if not time_ok:
                decision["clip_reason_code"] = CLIP_TIME
                decision["clip_reason"] = (
                    f"分区生效逻辑时刻 {partition['effective_at']} 晚于会话时间锚点 "
                    f"{session_started_at}；会话绑定字典 v{version_number}"
                    f"（{version['version_code']}，生效 {version['effective_at']}）。"
                )
            else:
                decision["clip_reason_code"] = CLIP_OWNER
                decision["clip_reason"] = (
                    f"分区归属字典版本 v{partition['dictionary_version']}，"
                    f"与会话绑定版本 v{version_number}（{version['version_code']}）不一致；"
                    "区划重组分区必须按其版本归属判定可见性。"
                )
        decisions.append(decision)

    visible = [decision for decision in decisions if decision["visible"]]
    clipped = [decision for decision in decisions if not decision["visible"]]
    return {
        "rule": VISIBILITY_RULE,
        "anchor_time": session_started_at,
        "bound_version": version_number,
        "visible_partition_ids": [item["partition_id"] for item in visible],
        "clipped_partition_ids": [item["partition_id"] for item in clipped],
        "visible": visible,
        "clipped": clipped,
    }


class AdjudicationEngine:
    def __init__(self, catalog: Catalog):
        self.catalog = catalog

    def run_case(self, case: dict[str, Any]) -> dict[str, Any]:
        session = self.catalog.sessions_by_id[case["session_id"]]
        query = self.catalog.queries_by_id[case["query_id"]]
        version_number = int(session["bound_version"])
        version = self.catalog.versions_by_number[version_number]
        resolved_active_version = resolve_active_version_at(
            self.catalog, session["started_at"]
        )

        result: dict[str, Any] = {
            "case_id": case["case_id"],
            "scenario": case.get("scenario", ""),
            "query_id": case["query_id"],
            "session_id": case["session_id"],
            "binding": {
                "session_id": session["session_id"],
                "session_title": session.get("title"),
                "session_started_at": session["started_at"],
                "bound_version": version_number,
                "version_code": version["version_code"],
                "dictionary_effective_at": version["effective_at"],
                "binding_rule": session.get("binding_rule"),
                "declared_bound_version": version_number,
                "resolved_active_version": resolved_active_version,
                "binding_consistent": resolved_active_version == version_number,
            },
            "status": "OK",
            "parsed_sql_columns": [],
            "resolved_columns": [],
            "undefined_columns": [],
            "normalizations": [],
            "normalized_filters": {},
            "visibility": None,
            "rows": [],
            "partition_aggregates": [],
            "error": None,
        }
        normalization_records: list[dict[str, Any]] = []

        try:
            parsed = parse_sql(query["sql"])
            result["parsed_sql_columns"] = parsed.referenced_columns
            result["parsed_select_columns"] = parsed.select_columns
            result["parsed_group_by"] = parsed.group_by

            undefined = [
                column
                for column in parsed.referenced_columns
                if column not in self.catalog.column_index[version_number]
            ]
            result["undefined_columns"] = undefined
            if undefined:
                raise ColumnUndefinedError(
                    undefined[0],
                    version_number,
                    version["version_code"],
                    undefined,
                )

            resolved_columns = []
            for column_name in parsed.referenced_columns:
                column_definition = self.catalog.column_index[version_number][column_name]
                resolved_columns.append(
                    {
                        "name": column_name,
                        "data_type": column_definition.get("data_type"),
                        "code_domain": column_definition.get("code_domain"),
                        "description": column_definition.get("description"),
                        "introduced_in_version": column_definition.get("introduced_in_version"),
                    }
                )
            result["resolved_columns"] = resolved_columns

            normalized_filters: dict[str, list[str]] = {}
            for parameter_name, raw_value in query.get("parameters", {}).items():
                mapped_column = query["parameter_fields"][parameter_name]
                column_definition = self.catalog.column(version_number, mapped_column)
                domain_name = column_definition.get("code_domain")
                if not domain_name:
                    raise AdjudicationError(
                        f"参数 {parameter_name} 映射列 {mapped_column} 没有编码域",
                        {"field": parameter_name, "column": mapped_column},
                    )
                domain = self.catalog.domain(version_number, domain_name)
                outcome = normalize_value(
                    domain,
                    raw_value,
                    parameter_name,
                    version_number,
                    version["version_code"],
                    domain_name,
                )
                record = outcome.to_dict()
                record["mapped_column"] = mapped_column
                normalization_records.append(record)
                normalized_filters[mapped_column] = outcome.codes
            result["normalizations"] = normalization_records
            result["normalized_filters"] = normalized_filters

            visibility = evaluate_visibility(
                self.catalog.partitions,
                version,
                session["started_at"],
            )
            result["visibility"] = visibility

            rows, partition_aggregates = aggregate_partitions(
                self.catalog.facts_by_partition,
                visibility["visible_partition_ids"],
                query,
                normalized_filters,
            )
            result["rows"] = rows
            result["partition_aggregates"] = partition_aggregates

            if not rows:
                result["result_warnings"] = [
                    "查询在当前绑定版本的可见分区中没有命中聚合行；这是确定性空结果，不是解析失败。"
                ]
            else:
                result["result_warnings"] = []

        except AdjudicationError as exc:
            result["status"] = "ERROR"
            if exc.code == "E_PARAM_NORMALIZE":
                parameter_name = exc.details.get("field")
                exc.details.setdefault(
                    "column", query.get("parameter_fields", {}).get(parameter_name)
                )
            result["error"] = exc.to_dict()
            if normalization_records and not result["normalizations"]:
                result["normalizations"] = normalization_records
            result["result_warnings"] = []

        return result

    def run_all_cases(self) -> list[dict[str, Any]]:
        return [self.run_case(case) for case in self.catalog.cases]
