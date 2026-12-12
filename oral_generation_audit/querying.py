from __future__ import annotations

import re
from typing import Any

from .catalog import CatalogHistory, CATEGORY_NOT_NULL, ISSUE_PRIORITY
from .common import canonical_object, parse_logic_time, pick, quote_identifier


SQL_KEYWORDS = {
    "COUNT", "SUM", "AVG", "AVERAGE", "MIN", "MAX", "CASE", "WHEN", "THEN", "ELSE", "END",
    "AND", "OR", "NOT", "NULL", "IS", "IN", "LIKE", "BETWEEN", "AS", "DISTINCT", "CAST",
    "INTEGER", "REAL", "TEXT", "NUMERIC", "WHERE", "GROUP", "BY", "ORDER", "ASC", "DESC",
    "SELECT", "FROM", "JOIN", "ON", "LIMIT", "OFFSET", "COALESCE", "ROUND", "ABS",
}

IDENTIFIER_PATTERN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def column_name(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if " " in text:
            text = text.split()[0]
        return text
    if isinstance(value, dict):
        return pick(value, ("column", "column_name", "field", "name", "目标列", "列名"))
    return str(value)


def expression_identifiers(expression: str) -> list[str]:
    result = []
    for match in IDENTIFIER_PATTERN.finditer(str(expression)):
        token = match.group(0)
        if token.upper() in SQL_KEYWORDS:
            continue
        if token not in result:
            result.append(token)
    return result


def normalize_query(record: dict[str, Any], line_number: int) -> dict[str, Any]:
    query_id = str(
        pick(record, ("query_id", "query_no", "id", "request_id", "查询号", "查询编号", "请求号"), f"Q-LINE-{line_number:06d}")
    )
    accepted_at = parse_logic_time(
        pick(record, ("accepted_at", "accept_time", "received_at", "logic_time", "logical_time", "受理时刻", "受理逻辑时刻", "时刻"))
    )
    object_raw = pick(record, ("object", "object_name", "table", "table_name", "target_object", "对象", "对象名", "目标对象"))
    nested = record.get("request") if isinstance(record.get("request"), dict) else None
    spec = record.get("spec") if isinstance(record.get("spec"), dict) else None
    query_spec = record.get("query_spec") if isinstance(record.get("query_spec"), dict) else None
    source_spec = spec or query_spec or nested or record
    return {
        "occurrence_id": line_number,
        "query_id": query_id,
        "accepted_at": accepted_at if accepted_at is not None else 0,
        "object_raw": object_raw,
        "object": canonical_object(object_raw) if object_raw is not None else None,
        "source": pick(source_spec, ("source", "from", "from_table", "数据源"), None),
        "name": pick(record, ("name", "query_name", "template", "查询名称"), f"query-{line_number}"),
        "group_by": source_spec.get("group_by") or source_spec.get("group") or [],
        "aggregations": source_spec.get("aggregations") or source_spec.get("aggregates") or source_spec.get("metrics") or [],
        "select": source_spec.get("select") or source_spec.get("columns") or [],
        "filters": source_spec.get("filters") or source_spec.get("where") or source_spec.get("predicates") or [],
        "order_by": source_spec.get("order_by") or source_spec.get("order") or [],
        "limit": source_spec.get("limit"),
        "sql": pick(source_spec, ("sql", "query_sql", "statement"), None),
        "raw": record,
    }


def extract_references(query: dict[str, Any]) -> list[str]:
    references: list[str] = []

    def add(value: Any) -> None:
        name = column_name(value)
        if name and name != "*" and name not in references:
            references.append(name)

    for item in query["group_by"]:
        add(item)
    for item in query["select"]:
        if isinstance(item, str):
            add(item)
        elif isinstance(item, dict):
            add(item)
            expression = item.get("expression")
            if expression:
                for token in expression_identifiers(str(expression)):
                    add(token)
    for item in query["aggregations"]:
        if isinstance(item, dict):
            column = item.get("column") or item.get("field")
            if column and str(column) != "*":
                add(column)
            expression = item.get("expression")
            if expression:
                for token in expression_identifiers(str(expression)):
                    add(token)
        else:
            add(item)
    for item in query["filters"]:
        if isinstance(item, dict):
            add(item.get("column") or item.get("field"))
    for item in query["order_by"]:
        if isinstance(item, dict):
            add(item.get("column") or item.get("field"))
        else:
            add(item)
    if query.get("sql"):
        for token in expression_identifiers(str(query["sql"])):
            if token not in references:
                references.append(token)
    return references


def adjudicate_query(query: dict[str, Any], history: CatalogHistory, constraint_status: dict[str, dict[str, Any]]) -> dict[str, Any]:
    bound_generation = history.bind_generation(query["accepted_at"])
    generation = history.generation(bound_generation) or {}
    obj = query["object"]
    catalog_counts = history.catalog_counts(bound_generation)
    catalog_ref = {
        "file": "generation_catalogs.jsonl",
        "generation_seq": bound_generation,
        "generation_id": generation.get("generation_id", f"G{bound_generation:03d}"),
    }
    object_resolution = history.resolve_object(obj, bound_generation) if obj else {"ok": False, "category": "E_OBJECT_UNKNOWN", "change_id": None}
    references = extract_references(query)
    resolutions: dict[str, dict[str, Any]] = {}
    issues: list[dict[str, Any]] = []
    affected_change_ids: set[str] = set()

    if not object_resolution.get("ok"):
        issues.append(dict(object_resolution, raw=query["object_raw"], context="object"))
        if object_resolution.get("change_id"):
            affected_change_ids.add(object_resolution["change_id"])
    else:
        for raw_name in references:
            resolution = history.resolve_column(obj, raw_name, bound_generation)
            if resolution.get("ok"):
                resolutions[raw_name] = resolution
                for change_id in history.related_change_ids(obj, raw_name, bound_generation):
                    affected_change_ids.add(change_id)
            else:
                issues.append(dict(resolution, raw=raw_name, context="column"))
                if resolution.get("change_id"):
                    affected_change_ids.add(resolution["change_id"])

        for constraint in history.constraints:
            constraint_generation = history._change_generation(constraint)
            status = constraint_status.get(constraint["change_id"], {})
            violation_count = int(status.get("violation_count", 0) or 0)
            if (
                bound_generation >= constraint_generation
                and constraint.get("object") == obj
                and constraint.get("column") in references
                and violation_count > 0
            ):
                issue = {
                    "ok": False,
                    "category": CATEGORY_NOT_NULL,
                    "change_id": constraint["change_id"],
                    "object": obj,
                    "column": constraint.get("column"),
                    "violation_count": violation_count,
                    "message": f"NOT NULL precondition failed with {violation_count} null values",
                }
                issues.append(issue)
                affected_change_ids.add(constraint["change_id"])

    if issues:
        primary = min(
            issues,
            key=lambda item: (
                ISSUE_PRIORITY.get(item.get("category", ""), 99),
                str(item.get("change_id") or "~"),
                str(item.get("column") or item.get("object") or ""),
            ),
        )
        basis_ids = sorted({str(item["change_id"]) for item in issues if item.get("change_id")})
        return {
            "query_id": query["query_id"],
            "occurrence_id": query["occurrence_id"],
            "accepted_at": query["accepted_at"],
            "bound_generation_seq": bound_generation,
            "bound_generation_id": generation.get("generation_id", f"G{bound_generation:03d}"),
            "bound_generation_released_at": generation.get("released_at"),
            "binding_rule": "latest_generation_with_release_at_or_before_accepted_at",
            "object": obj,
            "object_raw": query["object_raw"],
            "status": "rejected",
            "decision_category": primary["category"],
            "blocking_change_id": primary.get("change_id"),
            "basis_change_ids": basis_ids,
            "primary_issue": primary,
            "issues": issues,
            "resolved_columns": {name: item["storage_key"] for name, item in resolutions.items()},
            "affected_change_ids": sorted(affected_change_ids),
            "catalog_ref": catalog_ref,
            "catalog_counts": catalog_counts,
        }

    return {
        "query_id": query["query_id"],
        "occurrence_id": query["occurrence_id"],
        "accepted_at": query["accepted_at"],
        "bound_generation_seq": bound_generation,
        "bound_generation_id": generation.get("generation_id", f"G{bound_generation:03d}"),
        "bound_generation_released_at": generation.get("released_at"),
        "binding_rule": "latest_generation_with_release_at_or_before_accepted_at",
        "object": obj,
        "object_raw": query["object_raw"],
        "status": "executable",
        "decision_category": "OK",
        "blocking_change_id": None,
        "basis_change_ids": [],
        "primary_issue": None,
        "issues": [],
        "resolved_columns": {name: item["storage_key"] for name, item in resolutions.items()},
        "affected_change_ids": sorted(affected_change_ids),
        "catalog_ref": catalog_ref,
        "catalog_counts": catalog_counts,
    }


def _rewrite_expression(expression: str, resolutions: dict[str, dict[str, Any]]) -> str:
    def replace(match: re.Match[str]) -> str:
        token = match.group(0)
        if token in resolutions:
            return quote_identifier(resolutions[token]["storage_key"])
        return token

    return IDENTIFIER_PATTERN.sub(replace, str(expression))


def _output_alias(value: str) -> str:
    normalized = re.sub(r"[^A-Za-z0-9_]+", "_", value).strip("_")
    return normalized or "value"


def source_table(query: dict[str, Any], obj: str | None) -> str:
    source = str(query.get("source") or "").lower()
    if source in {"submission_fact", "submission_stats", "joined_submissions", "valid_submissions"}:
        return "submission_fact"
    if source in {"submission_record", "submissions", "submission_batch"}:
        return "submission_record"
    from .common import OBJECT_TABLES

    if obj == "submission_batch":
        return "submission_fact"
    return OBJECT_TABLES.get(obj or "", obj or "submission_record")


def build_query_sql(query: dict[str, Any], decision: dict[str, Any]) -> tuple[str, list[Any], list[dict[str, str]]]:
    resolutions = decision["resolved_columns"]
    detailed = {name: {"storage_key": storage} for name, storage in resolutions.items()}
    obj = decision.get("object")
    table = quote_identifier(source_table(query, obj))
    select_parts: list[str] = []
    output_fields: list[dict[str, str]] = []
    group_sql: list[str] = []

    for index, item in enumerate(query["group_by"]):
        raw_name = column_name(item) or f"group_{index}"
        alias = raw_name if isinstance(item, str) else str(item.get("alias") or raw_name)
        if raw_name not in detailed:
            raise ValueError(f"unresolved group column {raw_name}")
        expression = quote_identifier(detailed[raw_name]["storage_key"])
        output_key = _output_alias(alias)
        select_parts.append(f"{expression} AS {quote_identifier(output_key)}")
        group_sql.append(expression)
        output_fields.append({"output_key": output_key, "kind": "group", "source": raw_name})

    for index, item in enumerate(query["aggregations"]):
        if not isinstance(item, dict):
            raw_name = str(item)
            item = {"function": "COUNT", "column": raw_name}
        func = str(item.get("function") or item.get("func") or item.get("operator") or "COUNT").upper()
        alias = item.get("alias") or item.get("output") or f"{func.lower()}_{index + 1}"
        output_key = _output_alias(str(alias))
        expression_text = item.get("expression")
        if expression_text:
            expression = _rewrite_expression(str(expression_text), detailed)
            rendered = f"{func}({expression})"
        else:
            raw_column = item.get("column") or item.get("field") or "*"
            if str(raw_column) == "*":
                expression = "*"
            else:
                raw_column = str(raw_column)
                if raw_column not in detailed:
                    raise ValueError(f"unresolved aggregate column {raw_column}")
                expression = quote_identifier(detailed[raw_column]["storage_key"])
            rendered = f"{func}({expression})"
        if item.get("distinct"):
            rendered = f"{func}(DISTINCT {expression})"
        select_parts.append(f"{rendered} AS {quote_identifier(output_key)}")
        output_fields.append({"output_key": output_key, "kind": "aggregate", "source": str(item)[:120]})

    if not select_parts:
        for item in query["select"]:
            raw_name = column_name(item)
            if not raw_name or raw_name not in detailed:
                continue
            output_key = _output_alias(raw_name)
            select_parts.append(f"{quote_identifier(detailed[raw_name]['storage_key'])} AS {quote_identifier(output_key)}")
            output_fields.append({"output_key": output_key, "kind": "group", "source": raw_name})
            group_sql.append(quote_identifier(detailed[raw_name]["storage_key"]))

    where_parts: list[str] = []
    params: list[Any] = []
    for item in query["filters"]:
        if not isinstance(item, dict):
            continue
        raw_column = column_name(item.get("column") or item.get("field"))
        if not raw_column or raw_column not in detailed:
            continue
        column_sql = quote_identifier(detailed[raw_column]["storage_key"])
        operator = str(item.get("op") or item.get("operator") or "=").upper().replace(" ", "")
        value = item.get("value", item.get("values"))
        if operator in {"ISNULL", "IS_NULL"}:
            where_parts.append(f"{column_sql} IS NULL")
        elif operator in {"NOTNULL", "IS_NOT_NULL"}:
            where_parts.append(f"{column_sql} IS NOT NULL")
        elif operator in {"IN", "NOTIN"}:
            values = value if isinstance(value, list) else [value]
            placeholders = ",".join("?" for _ in values)
            keyword = "IN" if operator == "IN" else "NOT IN"
            where_parts.append(f"{column_sql} {keyword} ({placeholders})")
            params.extend(values)
        elif operator == "BETWEEN":
            values = value if isinstance(value, list) else [value, item.get("low"), item.get("high")]
            where_parts.append(f"{column_sql} BETWEEN ? AND ?")
            params.extend([values[0], values[1]])
        elif operator in {"LIKE", "NOTLIKE"}:
            keyword = "LIKE" if operator == "LIKE" else "NOT LIKE"
            where_parts.append(f"{column_sql} {keyword} ?")
            params.append(value)
        else:
            normalized_operator = {"EQ": "=", "EQUAL": "=", "NE": "!=", "NEQ": "!=", "LT": "<", "LE": "<=", "GT": ">", "GE": ">="}.get(operator, operator)
            if normalized_operator not in {"=", "!=", "<>", ">", ">=", "<", "<="}:
                normalized_operator = "="
            where_parts.append(f"{column_sql} {normalized_operator} ?")
            params.append(value)

    sql = f"SELECT {', '.join(select_parts)} FROM {table}"
    if where_parts:
        sql += " WHERE " + " AND ".join(where_parts)
    if group_sql:
        sql += " GROUP BY " + ", ".join(group_sql)

    order_parts: list[str] = []
    for item in query["order_by"]:
        raw_name = column_name(item)
        direction = "ASC"
        if isinstance(item, dict):
            direction = str(item.get("direction") or item.get("dir") or "ASC").upper()
        elif isinstance(item, str) and " " in item:
            direction = item.split()[1].upper()
        direction = "DESC" if direction.startswith("DESC") else "ASC"
        if raw_name and raw_name in detailed:
            order_parts.append(f"{quote_identifier(detailed[raw_name]['storage_key'])} {direction}")
        elif raw_name:
            output_key = _output_alias(raw_name)
            order_parts.append(f"{quote_identifier(output_key)} {direction}")
    if order_parts:
        sql += " ORDER BY " + ", ".join(order_parts)
    if query.get("limit") is not None:
        sql += " LIMIT ?"
        params.append(int(query["limit"]))
    return sql, params, output_fields


def execute_query(conn: Any, query: dict[str, Any], decision: dict[str, Any]) -> dict[str, Any]:
    sql, params, fields = build_query_sql(query, decision)
    cursor = conn.execute(sql, params)
    columns = [description[0] for description in cursor.description or []]
    rows = [dict(zip(columns, row)) for row in cursor.fetchall()]
    return {"sql": sql, "params": params, "columns": columns, "group_rows": rows, "output_fields": fields}
