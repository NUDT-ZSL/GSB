"""Flexible input readers for files stored in the repository."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .errors import DataError


def read_records(path: str | Path) -> list[dict[str, Any]]:
    file_path = Path(path)
    if not file_path.exists():
        raise DataError(f"输入文件不存在: {file_path}")
    text = file_path.read_text(encoding="utf-8")
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        parsed = None

    if isinstance(parsed, list):
        records = parsed
    elif isinstance(parsed, dict):
        records = None
        for key in ("records", "rows", "items", "data", "results", "queries"):
            candidate = parsed.get(key)
            if isinstance(candidate, list):
                records = candidate
                break
        if records is None:
            records = [parsed]
    else:
        records = []
        for line_number, line in enumerate(text.splitlines(), start=1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                raise DataError(
                    f"{file_path} 第 {line_number} 行不是合法 JSON: {exc}"
                ) from exc
            if not isinstance(record, dict):
                raise DataError(f"{file_path} 第 {line_number} 行必须是 JSON 对象")
            records.append(record)

    if not isinstance(records, list):
        raise DataError(f"{file_path} 中没有可读取的记录")
    for index, record in enumerate(records):
        if not isinstance(record, dict):
            raise DataError(f"{file_path} 第 {index + 1} 条记录必须是 JSON 对象")
    return records


def load_queries(path: str | Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    queries: list[dict[str, Any]] = []
    seen: dict[str, int] = {}
    for index, raw in enumerate(read_records(path), start=1):
        query_id = _as_identifier(
            raw.get("query_id", raw.get("id", raw.get("queryId"))), path, index, "query_id"
        )
        if query_id in seen:
            raise DataError(
                f"查询 ID 重复: {query_id}",
                [{"query_id": query_id, "records": [seen[query_id], index]}],
            )
        seen[query_id] = index
        task_type = _clean_text(
            raw.get("task_type", raw.get("action_task_type", raw.get("action_type")))
        )
        difficulty = _clean_text(
            raw.get("difficulty", raw.get("query_difficulty", raw.get("level")))
        )
        queries.append(
            {
                "query_id": query_id,
                "query_text": _clean_text(raw.get("query_text", raw.get("text", raw.get("query"))))
                or "",
                "task_type": task_type,
                "difficulty": difficulty,
            }
        )
    if not queries:
        raise DataError(f"查询文件为空: {path}")
    return queries, []


def load_relevance(path: str | Path) -> tuple[dict[str, dict[str, float]], list[dict[str, Any]]]:
    relevance: dict[str, dict[str, float]] = {}
    issues: list[dict[str, Any]] = []
    for index, raw in enumerate(read_records(path), start=1):
        query_id = _as_identifier(
            raw.get(
                "query_id",
                raw.get("id", raw.get("queryId", raw.get("qid"))),
            ),
            path,
            index,
            "query_id",
        )
        nested_labels = raw.get("labels") or raw.get("annotations")
        if isinstance(nested_labels, list):
            for label in nested_labels:
                if not isinstance(label, dict):
                    issues.append(
                        {"record": index, "query_id": query_id, "reason": "invalid_label"}
                    )
                    continue
                item_id, grade, issue = _parse_label(label, index)
                if issue:
                    issues.append(issue)
                    continue
                _merge_relevance(relevance, query_id, item_id, grade)
            continue

        item_id, grade, issue = _parse_label(raw, index)
        if issue:
            issues.append(issue)
            continue
        _merge_relevance(relevance, query_id, item_id, grade)
    return relevance, issues


def load_rankings(
    path: str | Path,
) -> tuple[dict[str, dict[str, list[str]]], list[dict[str, Any]]]:
    rankings: dict[str, dict[str, list[str]]] = {}
    issues: list[dict[str, Any]] = []
    seen_pairs: set[tuple[str, str]] = set()

    for index, raw in enumerate(read_records(path), start=1):
        strategy = raw.get("strategy", raw.get("strategy_id", raw.get("policy")))
        strategy = _clean_text(strategy)
        if not strategy:
            raise DataError(f"排序结果第 {index} 条缺少 strategy")

        query_id = raw.get("query_id", raw.get("id", raw.get("queryId")))
        ranked = raw.get("ranked_items")
        if ranked is None:
            ranked = raw.get("items", raw.get("ranking", raw.get("item_ids")))

        if query_id is None and isinstance(ranked, dict):
            for nested_query, nested_items in ranked.items():
                _store_ranking(
                    rankings,
                    seen_pairs,
                    strategy,
                    str(nested_query),
                    nested_items,
                    index,
                    issues,
                )
            continue

        query_id = _as_identifier(query_id, path, index, "query_id")
        _store_ranking(
            rankings,
            seen_pairs,
            strategy,
            query_id,
            ranked,
            index,
            issues,
        )
    return rankings, issues


def _store_ranking(
    rankings: dict[str, dict[str, list[str]]],
    seen_pairs: set[tuple[str, str]],
    strategy: str,
    query_id: str,
    raw_items: Any,
    record_index: int,
    issues: list[dict[str, Any]],
) -> None:
    if not isinstance(raw_items, list):
        raise DataError(
            f"排序结果第 {record_index} 条 ({strategy}/{query_id}) 的 ranked_items 必须是数组"
        )
    pair = (strategy, query_id)
    if pair in seen_pairs:
        raise DataError(f"排序结果中的策略/查询组合重复: {strategy}/{query_id}")
    seen_pairs.add(pair)

    items: list[str] = []
    for position, item in enumerate(raw_items, start=1):
        if isinstance(item, dict):
            item = item.get("item_id", item.get("id"))
        if item is None or isinstance(item, (dict, list, bool)):
            issues.append(
                {
                    "strategy": strategy,
                    "query_id": query_id,
                    "position": position,
                    "reason": "invalid_item_id",
                }
            )
            continue
        items.append(str(item))
    rankings.setdefault(strategy, {})[query_id] = items


def _parse_label(raw: dict[str, Any], index: int) -> tuple[str | None, float, dict[str, Any] | None]:
    item = raw.get(
        "item_id",
        raw.get("object_id", raw.get("itemId", raw.get("id"))),
    )
    if item is None or isinstance(item, (dict, list, bool)):
        return None, 0.0, {
            "record": index,
            "query_id": raw.get("query_id"),
            "reason": "missing_item_id",
        }
    grade_raw = raw.get(
        "relevance",
        raw.get("relevance_grade", raw.get("grade", raw.get("label"))),
    )
    if grade_raw is None or grade_raw == "":
        grade = 0.0
    else:
        try:
            grade = float(grade_raw)
        except (TypeError, ValueError):
            return None, 0.0, {
                "record": index,
                "query_id": raw.get("query_id"),
                "item_id": str(item),
                "reason": "invalid_relevance_grade",
            }
        if not grade == grade or grade in {float("inf"), float("-inf")}:
            return None, 0.0, {
                "record": index,
                "query_id": raw.get("query_id"),
                "item_id": str(item),
                "reason": "invalid_relevance_grade",
            }
        if grade < 0:
            grade = 0.0
    return str(item), grade, None


def _merge_relevance(
    relevance: dict[str, dict[str, float]], query_id: str, item_id: str, grade: float
) -> None:
    query_labels = relevance.setdefault(query_id, {})
    query_labels[item_id] = max(grade, query_labels.get(item_id, 0.0))


def _as_identifier(value: Any, path: str | Path, index: int, field: str) -> str:
    if value is None or isinstance(value, (dict, list, bool)):
        raise DataError(f"{path} 第 {index} 条缺少有效的 {field}")
    text = str(value).strip()
    if not text:
        raise DataError(f"{path} 第 {index} 条缺少有效的 {field}")
    return text


def _clean_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def write_json(path: str | Path, payload: Any) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )
