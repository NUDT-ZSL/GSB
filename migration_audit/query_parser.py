"""Small deterministic parser for the constrained audit SQL dialect."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

SQL_KEYWORDS = {
    "SELECT", "FROM", "WHERE", "GROUP", "BY", "ORDER", "ASC", "DESC",
    "AND", "OR", "NOT", "IN", "IS", "NULL", "AS", "COUNT", "SUM", "AVG",
    "MIN", "MAX", "DISTINCT", "CASE", "WHEN", "THEN", "ELSE", "END",
}

IDENTIFIER_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


@dataclass
class ParsedQuery:
    table_name: str | None
    referenced_columns: list[str] = field(default_factory=list)
    select_columns: list[str] = field(default_factory=list)
    select_aliases: list[str] = field(default_factory=list)
    group_by: list[str] = field(default_factory=list)
    order_by: list[str] = field(default_factory=list)


def _section(sql: str, start_regex: str, end_regexes: list[str]) -> str:
    start_match = re.search(start_regex, sql, flags=re.IGNORECASE)
    if not start_match:
        return ""
    body = sql[start_match.end():]
    ends: list[int] = []
    for pattern in end_regexes:
        match = re.search(pattern, body, flags=re.IGNORECASE)
        if match:
            ends.append(match.start())
    end = min(ends) if ends else len(body)
    return body[:end].strip()


def _split_top_level_commas(text: str) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    depth = 0
    quote: str | None = None
    for char in text:
        if quote:
            current.append(char)
            if char == quote:
                quote = None
            continue
        if char in ("'", '"', "`"):
            quote = char
            current.append(char)
        elif char == "(":
            depth += 1
            current.append(char)
        elif char == ")":
            depth = max(0, depth - 1)
            current.append(char)
        elif char == "," and depth == 0:
            parts.append("".join(current).strip())
            current = []
        else:
            current.append(char)
    if "".join(current).strip():
        parts.append("".join(current).strip())
    return parts


def _identifiers(text: str, *, exclude_keywords: bool = True) -> list[str]:
    found = IDENTIFIER_RE.findall(text)
    result: list[str] = []
    for identifier in found:
        if exclude_keywords and identifier.upper() in SQL_KEYWORDS:
            continue
        result.append(identifier)
    return result


def parse_sql(sql: str) -> ParsedQuery:
    normalized = sql.strip().rstrip(";")
    select_body = _section(normalized, r"\bSELECT\b", [r"\bFROM\b"])
    from_body = _section(
        normalized,
        r"\bFROM\b",
        [r"\bWHERE\b", r"\bGROUP\s+BY\b", r"\bORDER\s+BY\b"],
    )
    where_body = _section(
        normalized,
        r"\bWHERE\b",
        [r"\bGROUP\s+BY\b", r"\bORDER\s+BY\b"],
    )
    group_body = _section(
        normalized,
        r"\bGROUP\s+BY\b",
        [r"\bORDER\s+BY\b"],
    )
    order_body = _section(normalized, r"\bORDER\s+BY\b", [])

    table_tokens = _identifiers(from_body)
    table_name = table_tokens[0] if table_tokens else None

    parsed = ParsedQuery(table_name=table_name)
    referenced: list[str] = []

    def add_reference(name: str) -> None:
        if name and name not in referenced:
            referenced.append(name)

    for item in _split_top_level_commas(select_body):
        if not item:
            continue
        alias_match = re.search(r"\s+AS\s+([A-Za-z_][A-Za-z0-9_]*)\s*$", item, flags=re.IGNORECASE)
        expression = item[:alias_match.start()] if alias_match else item
        alias = alias_match.group(1) if alias_match else None
        if alias:
            parsed.select_aliases.append(alias)

        function_match = re.match(
            r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*\((.*)\)\s*$",
            expression,
            flags=re.DOTALL,
        )
        if function_match:
            function_name = function_match.group(1)
            args = function_match.group(2).strip()
            if function_name.upper() not in SQL_KEYWORDS:
                add_reference(function_name)
            if args != "*":
                for column in _identifiers(args):
                    add_reference(column)
                if alias is None:
                    parsed.select_columns.append(function_name)
        else:
            columns = _identifiers(expression)
            if columns:
                column = columns[0]
                parsed.select_columns.append(column)
                add_reference(column)

    where_clean = re.sub(r"'[^']*'", "''", where_body)
    where_clean = re.sub(r":([A-Za-z_][A-Za-z0-9_]*)", "", where_clean)
    for column in _identifiers(where_clean):
        add_reference(column)

    for item in _split_top_level_commas(group_body):
        tokens = _identifiers(item)
        if tokens:
            column = tokens[0]
            parsed.group_by.append(column)
            add_reference(column)

    for item in _split_top_level_commas(order_body):
        tokens = _identifiers(item)
        if tokens:
            column = tokens[0]
            parsed.order_by.append(column)
            add_reference(column)

    parsed.referenced_columns = referenced
    return parsed
