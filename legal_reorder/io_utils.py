"""JSON 数据加载与输入校验。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .errors import (
    AnchorOutOfRangeError,
    DuplicateIdError,
    EmptyInputError,
    TermNotFoundError,
)


def load_json(path: str | Path) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def load_fragments(path: str | Path) -> dict[str, Any]:
    """加载条文版本片段并做结构性校验。"""

    data = load_json(path)
    if not isinstance(data, dict) or "fragments" not in data:
        raise EmptyInputError(
            f"片段文件 {path} 结构非法，缺少 fragments 字段",
            hint="使用 {\"version_id\": ..., \"fragments\": [...]} 结构",
        )
    fragments = data.get("fragments")
    if not fragments:
        raise EmptyInputError(
            f"片段文件 {path} 中 fragments 为空",
            hint="至少提供一个条文片段，异常输入下不输出重排结论",
        )
    seen: set[str] = set()
    for fragment in fragments:
        sent_id = str(fragment.get("sent_id", "")).strip()
        if not sent_id:
            raise EmptyInputError(
                "存在缺少 sent_id 的片段", hint="每个片段必须带稳定句子编号"
            )
        if sent_id in seen:
            raise DuplicateIdError(
                f"句子编号重复：{sent_id}",
                hint="句子编号在同一版本内必须唯一",
            )
        seen.add(sent_id)
        if not str(fragment.get("text", "")).strip():
            raise EmptyInputError(
                f"片段 {sent_id} 文本为空", hint="空白片段无法切句"
            )
    data.setdefault("version_id", "unknown")
    return data


def load_terms(path: str | Path) -> dict[str, dict[str, Any]]:
    """加载术语表，返回 规范术语名 -> 条目，并构建表面形式索引。"""

    data = load_json(path)
    entries = data.get("terms", []) if isinstance(data, dict) else []
    table: dict[str, dict[str, Any]] = {}
    for entry in entries:
        name = entry["term"]
        surfaces = entry.get("surfaces", [name])
        table[name] = {"term": name, "surfaces": list(surfaces)}
    return table


def build_surface_index(
    term_table: dict[str, dict[str, Any]],
) -> dict[str, str]:
    """表面形式 -> 规范术语名。"""

    index: dict[str, str] = {}
    for name, entry in term_table.items():
        for surface in entry["surfaces"]:
            index[surface] = name
        index.setdefault(name, name)
    return index


def load_citations(path: str | Path | None) -> list[dict[str, Any]]:
    """加载案例引述；文件可选，缺失时返回空列表。"""

    if path is None:
        return []
    data = load_json(path)
    return data.get("citations", []) if isinstance(data, dict) else []


def load_annotations(path: str | Path) -> list[dict[str, Any]]:
    data = load_json(path)
    samples = data.get("samples", []) if isinstance(data, dict) else []
    if not samples:
        raise EmptyInputError(
            f"标注样本文件 {path} 中 samples 为空",
            hint="评估至少需要一个人工标注样本",
        )
    return samples


def assert_required_terms(
    term_table: dict[str, dict[str, Any]], required: list[str]
) -> None:
    """严格模式下校验术语表条目齐全。"""

    missing = sorted(name for name in required if name not in term_table)
    if missing:
        raise TermNotFoundError(
            "术语表缺失对应条目：" + "、".join(missing),
            hint="补全术语表或关闭严格术语校验后再运行",
        )


def validate_anchor_range(
    target_item: int | None, present_items: set[int], anchor_surface: str
) -> None:
    if target_item is None:
        return
    if target_item not in present_items:
        raise AnchorOutOfRangeError(
            f"引用锚点“{anchor_surface}”解析到条项 {target_item}，"
            "但输入片段中不存在该条项",
            hint="修正引用缩写或补齐对应条项片段，异常输入下不输出重排结论",
        )
