"""Explainable extraction of scan predicates from a telemetry SQL query.

The parser intentionally handles the predicate subset needed by the kernel:
collection-time comparisons/BETWEEN and station equality/IN. Every predicate
still receives a decision and a blocking reason. SQLite remains responsible for
evaluating residual predicates that cannot be pushed into the scan operator.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Iterable

from .timeutil import TimestampError, normalize_timestamp, parse_timestamp


class QueryParseError(ValueError):
    """Raised for unsupported or ambiguous query input."""


TIME_COLUMNS = {
    "collected_at",
    "collect_time",
    "collected_time",
    "sample_time",
    "telemetry_time",
    "acquired_at",
    "ts",
    "timestamp",
    "capture_time",
}
STATION_COLUMNS = {
    "station_id",
    "station",
    "station_code",
    "site_id",
    "sid",
}
STATUS_COLUMNS = {
    "device_status",
    "status",
    "state",
    "anomaly_flag",
    "abnormal_flag",
    "inspection_status",
    "alarm_state",
}
AGGREGATE_FUNCTIONS = {
    "avg",
    "sum",
    "count",
    "min",
    "max",
    "total",
    "group_concat",
    "stddev",
    "variance",
}

_IDENTIFIER = r'(?:"[^"]+"|`[^`]+`|\[[^\]]+\]|[A-Za-z_][A-Za-z0-9_$]*)'
_QUALIFIED_IDENTIFIER = rf"(?:{_IDENTIFIER}\s*\.\s*)?{_IDENTIFIER}"


START_PLACEHOLDERS = {
    "window_start",
    "start",
    "start_time",
    "start_ts",
    "runtime_start",
    "window_begin",
    "from_ts",
    "begin",
}
END_PLACEHOLDERS = {
    "window_end",
    "end",
    "end_time",
    "end_ts",
    "runtime_end",
    "window_finish",
    "to_ts",
    "finish",
}
STATION_PLACEHOLDERS = {
    "station_ids",
    "stations",
    "station_list",
    "site_ids",
    "sites",
}


@dataclass
class PushFilter:
    """A row-level filter that has been accepted for the scan operator."""

    predicate_ordinal: int
    kind: str
    raw_text: str
    description: str
    parameters: dict[str, object]
    evaluator: Callable[[dict[str, object], Callable[[str], datetime]], bool]

    def evaluate(
        self, row: dict[str, object], timestamp_parser: Callable[[str], datetime]
    ) -> bool:
        return bool(self.evaluator(row, timestamp_parser))


@dataclass
class PredicateDecision:
    ordinal: int
    raw_text: str
    kind: str
    pushable: bool
    block_reason: str | None
    reason_code: str | None
    blocking_detail: str | None
    rewritten_expression: str | None
    parameters: dict[str, object]
    source: str = "query"
    filter: PushFilter | None = field(default=None, repr=False)

    def as_dict(self) -> dict[str, object]:
        return {
            "ordinal": self.ordinal,
            "raw_text": self.raw_text,
            "kind": self.kind,
            "pushable": self.pushable,
            "decision": "pushdown" if self.pushable else "blocked",
            "block_reason": self.block_reason,
            "reason_code": self.reason_code,
            "blocking_detail": self.blocking_detail,
            "rewritten_expression": self.rewritten_expression,
            "parameters": self.parameters,
            "source": self.source,
        }


@dataclass
class ParsedQuery:
    sql: str
    where_clause: str
    decisions: list[PredicateDecision]

    @property
    def push_filters(self) -> list[PushFilter]:
        return [d.filter for d in self.decisions if d.pushable and d.filter is not None]

    def as_dict(self) -> dict[str, object]:
        return {
            "where_clause": self.where_clause,
            "predicates": [d.as_dict() for d in self.decisions],
        }


def _strip_sql_comments(sql: str) -> str:
    result: list[str] = []
    index = 0
    length = len(sql)
    while index < length:
        char = sql[index]
        if char == "'":
            end = index + 1
            while end < length:
                if sql[end] == "'":
                    if end + 1 < length and sql[end + 1] == "'":
                        end += 2
                        continue
                    break
                end += 1
            result.append(sql[index : min(end + 1, length)])
            index = min(end + 1, length)
            continue
        if char == "-" and index + 1 < length and sql[index + 1] == "-":
            end = sql.find("\n", index + 2)
            if end == -1:
                break
            result.append("\n")
            index = end + 1
            continue
        if char == "/" and index + 1 < length and sql[index + 1] == "*":
            end = sql.find("*/", index + 2)
            if end == -1:
                break
            result.append(" ")
            index = end + 2
            continue
        result.append(char)
        index += 1
    return "".join(result)


def _word_tokens(sql: str) -> list[tuple[str, int, int, int]]:
    tokens: list[tuple[str, int, int, int]] = []
    index = 0
    depth = 0
    length = len(sql)
    while index < length:
        char = sql[index]
        if char == "'":
            index += 1
            while index < length:
                if sql[index] == "'":
                    if index + 1 < length and sql[index + 1] == "'":
                        index += 2
                        continue
                    index += 1
                    break
                index += 1
            continue
        if char == "(":
            depth += 1
            index += 1
            continue
        if char == ")":
            depth = max(0, depth - 1)
            index += 1
            continue
        if char.isalpha() or char == "_":
            start = index
            index += 1
            while index < length and (sql[index].isalnum() or sql[index] in "_$"):
                index += 1
            tokens.append((sql[start:index].upper(), start, index, depth))
            continue
        index += 1
    return tokens


def extract_where_clause(sql: str) -> str:
    cleaned = _strip_sql_comments(sql).strip()
    tokens = _word_tokens(cleaned)
    where_token: tuple[str, int, int, int] | None = None
    for token in tokens:
        word, _start, _end, depth = token
        if depth == 0 and word == "WHERE":
            where_token = token
            break
    if where_token is None:
        return ""

    _word, _ws, where_end, _depth = where_token
    end = len(cleaned)
    for word, start, _token_end, depth in tokens:
        if start <= where_end or depth != 0:
            continue
        if word in {
            "ORDER",
            "GROUP",
            "LIMIT",
            "UNION",
            "EXCEPT",
            "INTERSECT",
            "HAVING",
            "WINDOW",
            "RETURNING",
        }:
            end = start
            break
    clause = cleaned[where_end:end].strip()
    if clause.endswith(";"):
        clause = clause[:-1].rstrip()
    return clause


def split_top_level_and(where_clause: str) -> list[str]:
    parts: list[str] = []
    start = 0
    index = 0
    depth = 0
    between_pending = 0
    length = len(where_clause)
    while index < length:
        char = where_clause[index]
        if char == "'":
            index += 1
            while index < length:
                if where_clause[index] == "'":
                    if index + 1 < length and where_clause[index + 1] == "'":
                        index += 2
                        continue
                    index += 1
                    break
                index += 1
            continue
        if char == "(":
            depth += 1
            index += 1
            continue
        if char == ")":
            depth = max(0, depth - 1)
            index += 1
            continue
        if (char.isalpha() or char == "_") and depth == 0:
            word_start = index
            index += 1
            while index < length and (
                where_clause[index].isalnum() or where_clause[index] in "_$"
            ):
                index += 1
            word = where_clause[word_start:index].upper()
            if word == "BETWEEN":
                between_pending += 1
            elif word == "AND":
                if between_pending:
                    between_pending -= 1
                else:
                    part = where_clause[start:word_start].strip()
                    if part:
                        parts.append(part)
                    start = index
            continue
        index += 1
    final = where_clause[start:].strip()
    if final:
        parts.append(final)
    return parts


def _unwrap_outer_parentheses(expression: str) -> str:
    text = expression.strip()
    while text.startswith("(") and text.endswith(")"):
        depth = 0
        wrapped = True
        for index, char in enumerate(text):
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0 and index != len(text) - 1:
                    wrapped = False
                    break
        if not wrapped:
            break
        text = text[1:-1].strip()
    return text


def _normalize_identifier(identifier: str) -> str:
    value = identifier.strip()
    if "." in value:
        value = value.rsplit(".", 1)[1].strip()
    if (
        (value.startswith('"') and value.endswith('"'))
        or (value.startswith("`") and value.endswith("`"))
        or (value.startswith("[") and value.endswith("]"))
    ):
        value = value[1:-1]
    return value.lower()


def _first_identifier(expression: str) -> str | None:
    match = re.search(_QUALIFIED_IDENTIFIER, expression, flags=re.IGNORECASE)
    if not match:
        return None
    return _normalize_identifier(match.group(0))


def _mask_sql_strings(expression: str) -> str:
    """Replace string-literal contents with spaces, preserving positions."""

    result: list[str] = []
    index = 0
    while index < len(expression):
        if expression[index] == "'":
            start = index
            index += 1
            while index < len(expression):
                if expression[index] == "'":
                    if index + 1 < len(expression) and expression[index + 1] == "'":
                        index += 2
                        continue
                    index += 1
                    break
                index += 1
            result.append(" " * (index - start))
            continue
        result.append(expression[index])
        index += 1
    return "".join(result)


def _all_identifiers(expression: str) -> set[str]:
    masked = _mask_sql_strings(expression)
    identifiers = {
        _normalize_identifier(match.group(0))
        for match in re.finditer(_QUALIFIED_IDENTIFIER, masked, flags=re.IGNORECASE)
    }
    return identifiers


def _contains_aggregate(expression: str) -> bool:
    masked = _mask_sql_strings(expression)
    for match in re.finditer(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(", masked):
        if match.group(1).lower() in AGGREGATE_FUNCTIONS:
            return True
    return False


def _has_status_column(expression: str) -> bool:
    return bool(_all_identifiers(expression) & STATUS_COLUMNS)


def _has_time_function_wrapper(expression: str, column: str) -> bool:
    masked = _mask_sql_strings(expression)
    return bool(
        re.search(
            rf"\b[A-Za-z_][A-Za-z0-9_]*\s*\(\s*(?:{_QUALIFIED_IDENTIFIER}\s*\.\s*)?"
            rf"{re.escape(column)}\s*\)",
            masked,
            flags=re.IGNORECASE,
        )
    )


def _unquote_sql_string(value: str) -> str:
    text = value.strip()
    if len(text) >= 2 and text[0] == "'" and text[-1] == "'":
        return text[1:-1].replace("''", "'")
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        return text[1:-1].replace('""', '"')
    return text


def _is_placeholder(value: str) -> bool:
    text = value.strip()
    return bool(re.fullmatch(r"[:@$][A-Za-z_][A-Za-z0-9_]*", text))


def _placeholder_name(value: str) -> str:
    return value.strip()[1:].lower()


def _operand_text(expression: str) -> str:
    return expression.strip()


def _split_in_values(content: str) -> list[str]:
    text = content.strip()
    if text.startswith("(") and text.endswith(")"):
        text = text[1:-1].strip()
    values: list[str] = []
    start = 0
    index = 0
    depth = 0
    while index < len(text):
        char = text[index]
        if char == "'":
            index += 1
            while index < len(text):
                if text[index] == "'":
                    if index + 1 < len(text) and text[index + 1] == "'":
                        index += 2
                        continue
                    index += 1
                    break
                index += 1
            continue
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        elif char == "," and depth == 0:
            value = text[start:index].strip()
            if value:
                values.append(value)
            start = index + 1
        index += 1
    final = text[start:].strip()
    if final:
        values.append(final)
    return values


def _resolve_time_operand(
    operand: str,
    runtime_start: datetime,
    runtime_end: datetime,
) -> datetime:
    text = _operand_text(operand)
    if _is_placeholder(text):
        name = _placeholder_name(text)
        if name in START_PLACEHOLDERS:
            return runtime_start
        if name in END_PLACEHOLDERS:
            return runtime_end
        raise QueryParseError(f"未知时间占位符: {text}")
    if text.upper() in {"CURRENT_TIMESTAMP", "CURRENT_DATE", "NOW()"}:
        raise QueryParseError(f"不支持非稳定时间表达式: {text}")
    literal = _unquote_sql_string(text)
    try:
        return parse_timestamp(literal)
    except TimestampError as exc:
        raise QueryParseError(f"无法解析时间字面量: {text}") from exc


def _resolve_station_operand(operand: str, station_ids: list[str]) -> list[str]:
    text = _operand_text(operand)
    if _is_placeholder(text):
        name = _placeholder_name(text)
        if name in STATION_PLACEHOLDERS:
            return list(station_ids)
        raise QueryParseError(f"未知站点占位符: {text}")
    return [_unquote_sql_string(text)]


def _sql_literal(value: object) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float)):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


def _time_filter_evaluator(
    column: str,
    operator: str,
    lower: datetime | None,
    upper: datetime | None,
    exclusive_lower: bool,
    exclusive_upper: bool,
) -> Callable[[dict[str, object], Callable[[str], datetime]], bool]:
    def evaluate(
        row: dict[str, object], timestamp_parser: Callable[[str], datetime]
    ) -> bool:
        row_time = timestamp_parser(str(row.get(column, "")))
        if operator == "BETWEEN":
            assert lower is not None and upper is not None
            return (
                (row_time > lower if exclusive_lower else row_time >= lower)
                and (row_time < upper if exclusive_upper else row_time <= upper)
            )
        if operator in {">=", ">"}:
            assert lower is not None
            return row_time > lower if exclusive_lower else row_time >= lower
        if operator in {"<=", "<"}:
            assert upper is not None
            return row_time < upper if exclusive_upper else row_time <= upper
        if operator == "=":
            assert lower is not None
            return row_time == lower
        return False

    return evaluate


def _parse_time_predicate(
    ordinal: int,
    raw: str,
    column: str,
    runtime_start: datetime,
    runtime_end: datetime,
) -> PredicateDecision | None:
    expression = _unwrap_outer_parentheses(raw)
    between_match = re.fullmatch(
        rf"({_QUALIFIED_IDENTIFIER})\s+BETWEEN\s+(.+?)\s+AND\s+(.+)",
        expression,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if between_match:
        bound_start = _resolve_time_operand(
            between_match.group(2), runtime_start, runtime_end
        )
        bound_end = _resolve_time_operand(between_match.group(3), runtime_start, runtime_end)
        rewritten = f"{column} >= ? AND {column} <= ?"
        parameters = {
            "lower": normalize_timestamp(bound_start),
            "upper": normalize_timestamp(bound_end),
            "lower_inclusive": True,
            "upper_inclusive": True,
        }
        evaluator = _time_filter_evaluator(
            column, "BETWEEN", bound_start, bound_end, False, False
        )
        scan_filter = PushFilter(
            ordinal,
            "collection_time_range",
            raw,
            rewritten,
            parameters,
            evaluator,
        )
        return PredicateDecision(
            ordinal,
            raw,
            "collection_time_range",
            True,
            None,
            None,
            None,
            rewritten,
            parameters,
            filter=scan_filter,
        )

    comparison_match = re.fullmatch(
        rf"({_QUALIFIED_IDENTIFIER})\s*(>=|<=|<>|!=|=|>|<)\s*(.+)",
        expression,
        flags=re.IGNORECASE | re.DOTALL,
    )
    reverse_match = None
    if not comparison_match:
        reverse_match = re.fullmatch(
            rf"(.+?)\s*(>=|<=|<>|!=|=|>|<)\s*({_QUALIFIED_IDENTIFIER})",
            expression,
            flags=re.IGNORECASE | re.DOTALL,
        )
    if comparison_match:
        operator = comparison_match.group(2)
        operand = comparison_match.group(3)
        reflected = False
    elif reverse_match and _normalize_identifier(reverse_match.group(3)) == column:
        operator = reverse_match.group(2)
        operand = reverse_match.group(1)
        reflected = True
    else:
        return None

    if operator in {"<>", "!="}:
        return None
    bound = _resolve_time_operand(operand, runtime_start, runtime_end)
    canonical_operator = operator
    if reflected:
        canonical_operator = {">=": "<=", "<=": ">=", ">": "<", "<": ">"}.get(
            operator, operator
        )
    lower = bound if canonical_operator in {">=", ">", "="} else None
    upper = bound if canonical_operator in {"<=", "<", "="} else None
    exclusive_lower = canonical_operator == ">"
    exclusive_upper = canonical_operator == "<"
    rewritten = f"{column} {canonical_operator} ?"
    parameters = {
        "value": normalize_timestamp(bound),
        "operator": canonical_operator,
    }
    evaluator = _time_filter_evaluator(
        column,
        canonical_operator,
        lower,
        upper,
        exclusive_lower,
        exclusive_upper,
    )
    scan_filter = PushFilter(
        ordinal,
        "collection_time_range",
        raw,
        rewritten,
        parameters,
        evaluator,
    )
    return PredicateDecision(
        ordinal,
        raw,
        "collection_time_range",
        True,
        None,
        None,
        None,
        rewritten,
        parameters,
        filter=scan_filter,
    )


def _parse_station_predicate(
    ordinal: int,
    raw: str,
    column: str,
    station_ids: list[str],
) -> PredicateDecision | None:
    expression = _unwrap_outer_parentheses(raw)
    equality_match = re.fullmatch(
        rf"({_QUALIFIED_IDENTIFIER})\s*=\s*(.+)", expression, flags=re.IGNORECASE
    )
    in_match = re.fullmatch(
        rf"({_QUALIFIED_IDENTIFIER})\s+IN\s*(.+)",
        expression,
        flags=re.IGNORECASE | re.DOTALL,
    )
    values: list[str] = []
    if equality_match:
        values = _resolve_station_operand(equality_match.group(2), station_ids)
        rewritten = f"{column} = ?"
    elif in_match:
        for value in _split_in_values(in_match.group(2)):
            values.extend(_resolve_station_operand(value, station_ids))
        if values:
            if len(values) > 1:
                rewritten = (
                    f"{column} IN (?, " + ", ".join("?" for _ in values[1:]) + ")"
                )
            else:
                rewritten = f"{column} IN (?)"
        else:
            rewritten = f"{column} IN (NULL)"
    else:
        return None

    value_set = {str(value) for value in values}
    parameters = {"values": sorted(value_set)}

    if equality_match and len(value_set) > 1:
        rewritten = (
            f"{column} IN (?, " + ", ".join("?" for _ in values[1:]) + ")"
        )

    def evaluate(
        row: dict[str, object], _timestamp_parser: Callable[[str], datetime]
    ) -> bool:
        return str(row.get(column, "")) in value_set

    scan_filter = PushFilter(
        ordinal,
        "station_equality",
        raw,
        rewritten,
        parameters,
        evaluate,
    )
    return PredicateDecision(
        ordinal,
        raw,
        "station_equality",
        True,
        None,
        None,
        None,
        rewritten,
        parameters,
        filter=scan_filter,
    )


def _blocked_decision(
    ordinal: int,
    raw: str,
    kind: str,
    reason_code: str,
    block_reason: str,
    detail: str,
) -> PredicateDecision:
    return PredicateDecision(
        ordinal=ordinal,
        raw_text=raw,
        kind=kind,
        pushable=False,
        block_reason=block_reason,
        reason_code=reason_code,
        blocking_detail=detail,
        rewritten_expression=None,
        parameters={},
    )


def _classify_predicate(
    ordinal: int,
    raw: str,
    runtime_start: datetime,
    runtime_end: datetime,
    station_ids: list[str],
) -> PredicateDecision:
    identifiers = _all_identifiers(raw)
    aggregate = _contains_aggregate(raw)
    status = bool(identifiers & STATUS_COLUMNS)
    time_columns = identifiers & TIME_COLUMNS
    station_columns = identifiers & STATION_COLUMNS

    if aggregate:
        return _blocked_decision(
            ordinal,
            raw,
            "other",
            "cross_partition_aggregate",
            "跨分区聚合值",
            "谓词包含聚合函数，结果依赖跨分区计算，不能转换为分区扫描过滤。",
        )
    if status:
        status_names = ", ".join(sorted(identifiers & STATUS_COLUMNS))
        return _blocked_decision(
            ordinal,
            raw,
            "status",
            "state_column",
            "状态列",
            f"谓词引用状态列 {status_names}；状态语义需在扫描后的关系算子中求值。",
        )

    if time_columns:
        if len(time_columns) > 1 or station_columns:
            return _blocked_decision(
                ordinal,
                raw,
                "other",
                "non_scan_column",
                "引用非扫描列",
                "时间谓词混合了多个扫描键或站点列，不能作为单一扫描下推项。",
            )
        column = next(iter(time_columns))
        if _has_time_function_wrapper(raw, column):
            return _blocked_decision(
                ordinal,
                raw,
                "other",
                "non_scan_column",
                "引用非扫描列",
                f"扫描列 {column} 被函数包裹，无法直接下推。",
            )
        parsed = _parse_time_predicate(
            ordinal, raw, column, runtime_start, runtime_end
        )
        if parsed is not None:
            return parsed

    if station_columns:
        if len(station_columns) > 1 or time_columns:
            return _blocked_decision(
                ordinal,
                raw,
                "other",
                "non_scan_column",
                "引用非扫描列",
                "站点谓词混合了多个扫描键或其他列，不能作为单一扫描下推项。",
            )
        column = next(iter(station_columns))
        parsed = _parse_station_predicate(ordinal, raw, column, station_ids)
        if parsed is not None:
            return parsed

    return _blocked_decision(
        ordinal,
        raw,
        "other",
        "non_scan_column",
        "引用非扫描列",
        "谓词不是采集时刻范围或站点等值，交给 SQLite 在扫描后求值。",
    )


def parse_query_predicates(
    sql: str,
    runtime_start: datetime,
    runtime_end: datetime,
    station_ids: Iterable[str],
) -> ParsedQuery:
    """Extract WHERE predicates and attach pushability decisions."""

    where_clause = extract_where_clause(sql)
    raw_predicates = split_top_level_and(where_clause) if where_clause else []
    decisions = [
        _classify_predicate(
            ordinal,
            raw,
            runtime_start,
            runtime_end,
            list(station_ids),
        )
        for ordinal, raw in enumerate(raw_predicates, start=1)
    ]
    return ParsedQuery(sql=sql, where_clause=where_clause, decisions=decisions)


def normalize_sql_timestamp_literals(sql: str) -> str:
    """Use a canonical space separator for timestamp literals in SQLite."""

    pattern = re.compile(
        r"'(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2}(?:\.\d+)?)'",
        flags=re.IGNORECASE,
    )
    return pattern.sub(r"'\1 \2'", sql)


def _replace_placeholders_outside_strings(
    sql: str, values: dict[str, object]
) -> str:
    result: list[str] = []
    index = 0
    length = len(sql)
    while index < length:
        char = sql[index]
        if char == "'":
            end = index + 1
            while end < length:
                if sql[end] == "'":
                    if end + 1 < length and sql[end + 1] == "'":
                        end += 2
                        continue
                    break
                end += 1
            result.append(sql[index : min(end + 1, length)])
            index = min(end + 1, length)
            continue
        if char in ":@$" and index + 1 < length and (
            sql[index + 1].isalpha() or sql[index + 1] == "_"
        ):
            end = index + 2
            while end < length and (sql[end].isalnum() or sql[end] in "_$"):
                end += 1
            name = sql[index + 1 : end].lower()
            if name not in values:
                raise QueryParseError(f"查询含未提供值的占位符: {sql[index:end]}")
            result.append(_sql_literal(values[name]))
            index = end
            continue
        result.append(char)
        index += 1
    return "".join(result)


def effective_query_sql(
    sql: str,
    runtime_start: datetime,
    runtime_end: datetime,
) -> str:
    """Resolve runtime placeholders and normalize time literals.

    Station list placeholders are replaced by a subquery over the in-memory
    ``__runtime_stations`` table created by the executor.
    """

    text = _strip_sql_comments(sql).strip()
    station_names = "|".join(sorted(STATION_PLACEHOLDERS))
    in_pattern = re.compile(
        rf"IN\s*\(\s*[:@$](?:{station_names})\s*\)", flags=re.IGNORECASE
    )
    text = in_pattern.sub(
        "IN (SELECT station_id FROM __runtime_stations)", text
    )
    in_pattern_no_parens = re.compile(
        rf"IN\s+([:@$](?:{station_names}))\b", flags=re.IGNORECASE
    )
    text = in_pattern_no_parens.sub(
        " IN (SELECT station_id FROM __runtime_stations)", text
    )

    scalar_values: dict[str, object] = {}
    for name in START_PLACEHOLDERS:
        scalar_values[name] = normalize_timestamp(runtime_start)
    for name in END_PLACEHOLDERS:
        scalar_values[name] = normalize_timestamp(runtime_end)
    text = _replace_placeholders_outside_strings(text, scalar_values)
    return normalize_sql_timestamp_literals(text)

