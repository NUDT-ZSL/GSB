"""Query-set loading for JSON and plain SQL files."""

from __future__ import annotations

import json
import os
import re


def load_queries(path):
    with open(path, "r", encoding="utf-8") as handle:
        content = handle.read()
    lower = path.lower()
    if lower.endswith(".json") or content.lstrip().startswith(("{", "[")):
        return _load_json_queries(content)
    return _load_sql_queries(content)


def _load_json_queries(content):
    payload = json.loads(content)
    if isinstance(payload, dict) and "queries" in payload:
        items = payload["queries"]
    elif isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        items = []
        for query_id, value in payload.items():
            if query_id in ("seed", "description"):
                continue
            if isinstance(value, str):
                items.append({"id": query_id, "sql": value})
            elif isinstance(value, dict):
                item = dict(value)
                item.setdefault("id", query_id)
                items.append(item)
    else:
        raise ValueError("unsupported query set JSON shape")
    result = []
    for index, item in enumerate(items, 1):
        if isinstance(item, str):
            result.append({"id": "Q%03d" % index, "sql": item, "description": ""})
            continue
        if not isinstance(item, dict):
            raise ValueError("query entry %d is not an object or SQL string" % index)
        sql = item.get("sql") or item.get("query")
        if not sql:
            raise ValueError("query entry %d has no sql field" % index)
        result.append(
            {
                "id": str(item.get("id") or item.get("query_id") or "Q%03d" % index),
                "sql": str(sql),
                "description": str(item.get("description", "")),
            }
        )
    return result


def _load_sql_queries(content):
    statements = []
    start = 0
    index = 0
    in_string = False
    in_line_comment = False
    in_block_comment = False
    while index < len(content):
        char = content[index]
        nxt = content[index + 1] if index + 1 < len(content) else ""
        if in_line_comment:
            if char == "\n":
                in_line_comment = False
            index += 1
            continue
        if in_block_comment:
            if char == "*" and nxt == "/":
                in_block_comment = False
                index += 2
            else:
                index += 1
            continue
        if in_string:
            if char == "'" and nxt == "'":
                index += 2
                continue
            if char == "'":
                in_string = False
            index += 1
            continue
        if char == "-" and nxt == "-":
            in_line_comment = True
            index += 2
            continue
        if char == "/" and nxt == "*":
            in_block_comment = True
            index += 2
            continue
        if char == "'":
            in_string = True
            index += 1
            continue
        if char == ";":
            statement = content[start:index].strip()
            if statement:
                statements.append(statement)
            start = index + 1
        index += 1
    tail = content[start:].strip()
    if tail:
        statements.append(tail)
    result = []
    for index, statement in enumerate(statements, 1):
        match = re.search(r"--\s*(?:@?id|query_id)\s*:\s*([A-Za-z0-9_.-]+)", statement, re.IGNORECASE)
        result.append(
            {
                "id": match.group(1) if match else "Q%03d" % index,
                "sql": statement,
                "description": "",
            }
        )
    return result


def validate_query_ids(queries):
    seen = set()
    for query in queries:
        if query["id"] in seen:
            raise ValueError("duplicate query id: %s" % query["id"])
        seen.add(query["id"])
        if not str(query["sql"]).strip():
            raise ValueError("empty SQL for query %s" % query["id"])


def default_query_path(data_dir):
    return os.path.join(data_dir, "queries.json")

