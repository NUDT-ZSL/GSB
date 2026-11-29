"""A deliberately small SQL parser for the materialized-view definitions.

Only the SELECT/FROM/WHERE/GROUP BY subset used by this project is supported.
The parser is intentionally strict: a definition that cannot be understood is
rejected instead of being silently mis-routed.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from typing import Iterable


AGGREGATE_FUNCTIONS = {"COUNT", "SUM", "AVG", "MIN", "MAX"}
IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class SQLDefinitionError(ValueError):
    """Raised when a view definition is outside the supported SQL subset."""


def _is_word_char(char: str) -> bool:
    return char.isalnum() or char == "_"


def _iter_sql(sql: str):
    """Yield (index, char, depth, quoted) for characters outside literals."""

    depth = 0
    quote: str | None = None
    i = 0
    while i < len(sql):
        char = sql[i]
        if quote is not None:
            if quote == "]":
                if char == "]":
                    quote = None
                i += 1
                continue
            if char == quote:
                if i + 1 < len(sql) and sql[i + 1] == quote:
                    i += 2
                    continue
                quote = None
            i += 1
            continue
        if char in ("'", '"', "`"):
            quote = char
            i += 1
            continue
        if char == "[":
            quote = "]"
            i += 1
            continue
        if char == "(":
            yield i, char, depth, False
            depth += 1
            i += 1
            continue
        if char == ")":
            depth -= 1
            yield i, char, depth, False
            i += 1
            continue
        yield i, char, depth, False
        i += 1


def split_top_level(text: str, delimiter: str = ",") -> list[str]:
    """Split on a one-character delimiter at parenthesis depth zero."""

    if len(delimiter) != 1:
        raise ValueError("delimiter must be one character")
    parts: list[str] = []
    start = 0
    for index, char, depth, _ in _iter_sql(text):
        if depth == 0 and char == delimiter:
            parts.append(text[start:index].strip())
            start = index + 1
    parts.append(text[start:].strip())
    return [part for part in parts if part]


def find_top_level_phrase(sql: str, phrase: str, start: int = 0) -> int:
    """Find a case-insensitive SQL phrase outside parentheses and literals."""

    upper_sql = sql.upper()
    upper_phrase = phrase.upper()
    length = len(upper_phrase)
    chars = list(_iter_sql(sql))
    by_index = {index: (depth, quoted) for index, _, depth, quoted in chars}
    for index in range(start, len(sql) - length + 1):
        if upper_sql[index : index + length] != upper_phrase:
            continue
        depth_info = by_index.get(index)
        if depth_info is None or depth_info[1] or depth_info[0] != 0:
            continue
        before_ok = index == 0 or not _is_word_char(sql[index - 1])
        after = index + length
        after_ok = after >= len(sql) or not _is_word_char(sql[after])
        if before_ok and after_ok:
            return index
    return -1


def split_top_level_phrase(text: str, phrase: str) -> list[str]:
    """Split a conjunction/other phrase at top-level occurrences."""

    parts: list[str] = []
    start = 0
    cursor = 0
    while cursor < len(text):
        index = find_top_level_phrase(text, phrase, cursor)
        if index < 0:
            break
        parts.append(text[start:index].strip())
        start = index + len(phrase)
        cursor = start
    parts.append(text[start:].strip())
    return [part for part in parts if part]


def normalize_expression(expression: str) -> str:
    expression = expression.strip()
    expression = re.sub(r"\s+", " ", expression)
    expression = re.sub(r"\s*,\s*", ",", expression)
    expression = re.sub(r"\s*\(\s*", "(", expression)
    expression = re.sub(r"\s*\)\s*", ")", expression)
    return expression.lower()


def column_name(expression: str) -> str | None:
    expression = expression.strip()
    match = re.fullmatch(
        r"(?:[A-Za-z_][A-Za-z0-9_]*\.)?([A-Za-z_][A-Za-z0-9_]*)",
        expression,
    )
    return match.group(1) if match else None


@dataclass(frozen=True)
class SelectItem:
    expression: str
    alias: str
    aggregate: str | None = None
    aggregate_argument: str | None = None

    @property
    def is_aggregate(self) -> bool:
        return self.aggregate is not None


@dataclass(frozen=True)
class WherePredicate:
    expression: str
    column: str | None
    operator: str
    values: tuple[object, ...] = field(default_factory=tuple)


@dataclass
class ViewDefinition:
    name: str
    sql: str
    select_items: list[SelectItem]
    from_sql: str
    where_sql: str
    group_expressions: list[str]
    key_names: list[str]
    key_expressions: list[str]
    aggregates: list[SelectItem]
    freshness_tolerance_sec: int
    cost_weight: float
    refresh_budget: float
    description: str = ""
    where_predicates: list[WherePredicate] = field(default_factory=list)

    @property
    def key_set(self) -> set[str]:
        return set(self.key_names)

    @property
    def metric_names(self) -> list[str]:
        return [item.alias for item in self.aggregates]

    @property
    def key_expr_by_name(self) -> dict[str, str]:
        return dict(zip(self.key_names, self.key_expressions))

    @property
    def aggregate_by_name(self) -> dict[str, SelectItem]:
        return {item.alias: item for item in self.aggregates}

    @property
    def output_names(self) -> list[str]:
        return list(self.key_names) + self.metric_names

    def row_membership_sql(self, candidate_table: str = "candidate_session") -> str:
        """SQL that evaluates the view's group keys for one candidate row."""

        from_sql = re.sub(
            r"\blab_sessions\s+([A-Za-z_][A-Za-z0-9_]*)",
            f"{candidate_table} \\1",
            self.from_sql,
            count=1,
            flags=re.IGNORECASE,
        )
        if from_sql == self.from_sql:
            raise SQLDefinitionError(
                f"view {self.name}: cannot replace source table lab_sessions"
            )
        key_select = ", ".join(
            f"{expression} AS {name}"
            for name, expression in zip(self.key_names, self.key_expressions)
        )
        return (
            f"SELECT {key_select} FROM {from_sql} "
            f"WHERE ({self.where_sql})"
        )


def _parse_select_item(text: str) -> SelectItem:
    item = text.strip()
    alias_match = re.search(
        r"\s+AS\s+([A-Za-z_][A-Za-z0-9_]*)\s*$", item, flags=re.IGNORECASE
    )
    if alias_match is None:
        raise SQLDefinitionError(f"select item must have an AS alias: {text!r}")
    alias = alias_match.group(1)
    if not IDENTIFIER_RE.fullmatch(alias):
        raise SQLDefinitionError(f"unsafe select alias: {alias!r}")
    expression = item[: alias_match.start()].strip()
    aggregate_match = re.fullmatch(
        r"([A-Za-z_][A-Za-z0-9_]*)\s*\((.*)\)", expression, flags=re.DOTALL
    )
    if aggregate_match and aggregate_match.group(1).upper() in AGGREGATE_FUNCTIONS:
        aggregate = aggregate_match.group(1).upper()
        argument = aggregate_match.group(2).strip()
        return SelectItem(
            expression=expression,
            alias=alias,
            aggregate=aggregate,
            aggregate_argument=argument,
        )
    return SelectItem(expression=expression, alias=alias)


def _strip_outer_parentheses(text: str) -> str:
    value = text.strip()
    while value.startswith("(") and value.endswith(")"):
        depth = 0
        balanced = True
        for index, char in enumerate(value):
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0 and index != len(value) - 1:
                    balanced = False
                    break
        if not balanced or depth != 0:
            break
        value = value[1:-1].strip()
    return value


def _parse_literal(text: str) -> object:
    value = text.strip()
    try:
        return ast.literal_eval(value)
    except (ValueError, SyntaxError):
        if re.fullmatch(r"-?\d+", value):
            return int(value)
        if re.fullmatch(r"-?\d+\.\d+", value):
            return float(value)
        return value


def parse_where_predicates(where_sql: str) -> list[WherePredicate]:
    """Parse the conjunctions emitted by the sample view definitions."""

    if not where_sql or where_sql.strip() in {"1=1", "(1=1)"}:
        return []
    predicates: list[WherePredicate] = []
    for raw_part in split_top_level_phrase(where_sql, "AND"):
        part = _strip_outer_parentheses(raw_part)
        match = re.fullmatch(
            r"(.+?)\s+IS\s+NOT\s+NULL", part, flags=re.IGNORECASE | re.DOTALL
        )
        if match:
            expression = match.group(1).strip()
            predicates.append(
                WherePredicate(expression, column_name(expression), "IS NOT NULL")
            )
            continue
        match = re.fullmatch(
            r"(.+?)\s+IS\s+NULL", part, flags=re.IGNORECASE | re.DOTALL
        )
        if match:
            expression = match.group(1).strip()
            predicates.append(
                WherePredicate(expression, column_name(expression), "IS NULL")
            )
            continue
        match = re.fullmatch(
            r"(.+?)\s+IN\s*\((.*)\)", part, flags=re.IGNORECASE | re.DOTALL
        )
        if match:
            expression = match.group(1).strip()
            values = tuple(
                _parse_literal(value)
                for value in split_top_level(match.group(2), ",")
            )
            predicates.append(
                WherePredicate(expression, column_name(expression), "IN", values)
            )
            continue
        match = re.fullmatch(
            r"(.+?)\s*(>=|<=|<>|!=|=|>|<)\s*(.+)",
            part,
            flags=re.IGNORECASE | re.DOTALL,
        )
        if match:
            expression = match.group(1).strip()
            operator = match.group(2)
            value = _parse_literal(match.group(3))
            predicates.append(
                WherePredicate(
                    expression, column_name(expression), operator, (value,)
                )
            )
            continue
        raise SQLDefinitionError(f"unsupported WHERE predicate: {raw_part!r}")
    return predicates


def parse_view_definition(definition: dict) -> ViewDefinition:
    name = str(definition["name"]).strip()
    if not IDENTIFIER_RE.fullmatch(name):
        raise SQLDefinitionError(f"unsafe view name: {name!r}")
    sql = str(definition["sql"]).strip().rstrip(";")
    if re.match(r"^SELECT\b", sql, flags=re.IGNORECASE) is None:
        raise SQLDefinitionError(f"view {name}: definition must be a SELECT")

    select_index = find_top_level_phrase(sql, "SELECT", 0)
    from_index = find_top_level_phrase(sql, "FROM", select_index + 6)
    if from_index < 0:
        raise SQLDefinitionError(f"view {name}: missing FROM")
    where_index = find_top_level_phrase(sql, "WHERE", from_index + 4)
    group_index = find_top_level_phrase(sql, "GROUP BY", from_index + 4)
    if group_index < 0:
        raise SQLDefinitionError(f"view {name}: missing GROUP BY")
    having_index = find_top_level_phrase(sql, "HAVING", group_index + 8)
    order_index = find_top_level_phrase(sql, "ORDER BY", group_index + 8)
    group_end = min(
        [index for index in (having_index, order_index) if index >= 0] or [len(sql)]
    )

    select_sql = sql[select_index + 6 : from_index].strip()
    from_sql = sql[from_index + 4 : where_index if where_index >= 0 else group_index].strip()
    where_sql = (
        sql[where_index + 5 : group_index].strip() if where_index >= 0 else "1=1"
    )
    group_sql = sql[group_index + 8 : group_end].strip()

    select_items = [_parse_select_item(part) for part in split_top_level(select_sql)]
    group_expressions = split_top_level(group_sql)
    if not group_expressions:
        raise SQLDefinitionError(f"view {name}: empty GROUP BY")
    if not select_items:
        raise SQLDefinitionError(f"view {name}: empty SELECT list")

    select_by_expression = {
        normalize_expression(item.expression): item for item in select_items
    }
    select_by_alias = {item.alias: item for item in select_items}
    key_items: list[SelectItem] = []
    key_expressions: list[str] = []
    for group_expression in group_expressions:
        normalized = normalize_expression(group_expression)
        key_item = select_by_expression.get(normalized)
        if key_item is None and group_expression in select_by_alias:
            key_item = select_by_alias[group_expression]
        if key_item is None:
            raise SQLDefinitionError(
                f"view {name}: GROUP BY expression is not selected: {group_expression!r}"
            )
        if key_item.is_aggregate:
            raise SQLDefinitionError(
                f"view {name}: aggregate cannot be a group key: {group_expression!r}"
            )
        key_items.append(key_item)
        key_expressions.append(
            key_item.expression
            if group_expression in select_by_alias
            else group_expression
        )

    key_aliases = {item.alias for item in key_items}
    aggregates = [item for item in select_items if item.is_aggregate]
    for item in select_items:
        if not item.is_aggregate and item.alias not in key_aliases:
            raise SQLDefinitionError(
                f"view {name}: non-aggregate column is not grouped: {item.alias}"
            )
    if not aggregates:
        raise SQLDefinitionError(f"view {name}: no aggregate expressions")

    tolerance = int(definition.get("freshness_tolerance_sec", 0))
    cost_weight = float(definition.get("cost_weight", 1.0))
    refresh_budget = float(definition.get("refresh_budget", 0.0))
    if tolerance < 0 or cost_weight < 0 or refresh_budget < 0:
        raise SQLDefinitionError(
            f"view {name}: freshness/cost values must be non-negative"
        )

    return ViewDefinition(
        name=name,
        sql=sql,
        select_items=select_items,
        from_sql=from_sql,
        where_sql=where_sql,
        group_expressions=group_expressions,
        key_names=[item.alias for item in key_items],
        key_expressions=key_expressions,
        aggregates=aggregates,
        freshness_tolerance_sec=tolerance,
        cost_weight=cost_weight,
        refresh_budget=refresh_budget,
        description=str(definition.get("description", "")),
        where_predicates=parse_where_predicates(where_sql),
    )


def parse_view_definitions(definitions: Iterable[dict]) -> list[ViewDefinition]:
    parsed = [parse_view_definition(definition) for definition in definitions]
    names = [view.name for view in parsed]
    if len(names) != len(set(names)):
        raise SQLDefinitionError("duplicate view names")
    return parsed
