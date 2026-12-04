"""查询模板解析：把站点前缀 / 时段闭区间 / 要素等值拆成谓词列表。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any

from .config import PREFIX_CHAR_RE, read_json
from .errors import StateError

TIME_FORMAT = "%Y-%m-%dT%H:%M"


@dataclass
class Predicate:
    column: str
    kind: str  # 'prefix' | 'closed_range' | 'equality'
    label: str
    active: bool = True
    value: Any = None
    value_to: Any = None
    sql: str = ""
    params: list[Any] = field(default_factory=list)
    cmp_weight: int = 1  # 键比较权重：等值/前缀 1 次边界比较；闭区间 2 次
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def parse_time_bound(text: Any, field_name: str, query_id: str) -> datetime:
    if not isinstance(text, str):
        raise StateError(f"查询 {query_id} 的 {field_name} 必须是 {TIME_FORMAT} 字符串。")
    try:
        return datetime.strptime(text, TIME_FORMAT)
    except ValueError as exc:
        raise StateError(
            f"查询 {query_id} 的 {field_name}={text!r} 时间格式非法，应为 {TIME_FORMAT}（如 2024-07-01T08:00）。"
        ) from exc


def parse_template(template: dict[str, Any]) -> list[Predicate]:
    """把一条查询模板展开为规范化谓词列表（顺序固定：站点 -> 时段 -> 要素）。"""
    if not isinstance(template, dict):
        raise StateError(f"查询模板必须是对象，收到 {type(template).__name__}。")
    query_id = template.get("query_id")
    if not isinstance(query_id, str) or not query_id.strip():
        raise StateError("每条查询模板都必须包含非空字符串 query_id。")
    query_id = query_id.strip()

    prefix = template.get("station_prefix")
    if not isinstance(prefix, str):
        raise StateError(f"查询 {query_id} 的 station_prefix 必须是字符串（可为空串）。")
    if not PREFIX_CHAR_RE.fullmatch(prefix):
        raise StateError(f"查询 {query_id} 的 station_prefix={prefix!r} 含非法字符。")

    time_from = template.get("time_from")
    time_to = template.get("time_to")
    start_dt = parse_time_bound(time_from, "time_from", query_id)
    end_dt = parse_time_bound(time_to, "time_to", query_id)
    if start_dt > end_dt:
        raise StateError(f"查询 {query_id} 的时段闭区间非法：time_from={time_from} 晚于 time_to={time_to}。")

    element = template.get("element")
    if not isinstance(element, str) or not element.strip():
        raise StateError(f"查询 {query_id} 的 element 必须是非空字符串。")
    element = element.strip()

    predicates: list[Predicate] = []

    if prefix == "":
        predicates.append(
            Predicate(
                column="station_code",
                kind="prefix",
                label="站点前缀匹配",
                active=False,
                value="",
                sql="",
                params=[],
                cmp_weight=0,
                description="station_prefix 为空串：未对 station_code 形成约束，属于退化查询。",
            )
        )
    else:
        predicates.append(
            Predicate(
                column="station_code",
                kind="prefix",
                label="站点前缀匹配",
                active=True,
                value=prefix,
                sql="station_code LIKE ?",
                params=[prefix + "%"],
                cmp_weight=1,
                description=f"station_code LIKE {prefix + '%'!r}（前缀范围，可走 B-tree 前缀边界）。",
            )
        )

    predicates.append(
        Predicate(
            column="obs_time",
            kind="closed_range",
            label="观测时段闭区间",
            active=True,
            value=time_from,
            value_to=time_to,
            sql="obs_time BETWEEN ? AND ?",
            params=[time_from, time_to],
            cmp_weight=2,
            description=f"obs_time BETWEEN {time_from!r} AND {time_to!r}（闭区间，含两端）。",
        )
    )

    predicates.append(
        Predicate(
            column="element",
            kind="equality",
            label="要素等值",
            active=True,
            value=element,
            sql="element = ?",
            params=[element],
            cmp_weight=1,
            description=f"element = {element!r}（等值约束）。",
        )
    )
    return predicates


def parse_templates_file(path: str) -> list[dict[str, Any]]:
    doc = read_json(path)
    if not isinstance(doc, list) or not doc:
        raise StateError(f"查询模板文件 {path} 必须是非空 JSON 数组。")
    templates: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in doc:
        if not isinstance(item, dict):
            raise StateError("查询模板数组中的每一项都必须是对象。")
        template = dict(item)
        query_id = template.get("query_id")
        if not isinstance(query_id, str) or not query_id.strip():
            raise StateError("存在缺少 query_id 的查询模板。")
        if query_id in seen:
            raise StateError(f"查询模板 query_id 重复：{query_id}。")
        seen.add(query_id)
        parse_template(template)  # 提前校验，非法模板直接拒绝
        templates.append(template)
    return templates


def active_predicates(predicates: list[Predicate]) -> list[Predicate]:
    return [predicate for predicate in predicates if predicate.active]


def where_clause(predicates: list[Predicate]) -> tuple[str, list[Any]]:
    """返回 ``WHERE`` 之后的条件串（不含 WHERE 关键字）与绑定参数。"""
    conditions: list[str] = []
    params: list[Any] = []
    for predicate in predicates:
        if not predicate.active:
            continue
        conditions.append(predicate.sql)
        params.extend(predicate.params)
    return " AND ".join(conditions), params


def predicates_by_column(predicates: list[Predicate]) -> dict[str, Predicate]:
    return {predicate.column: predicate for predicate in predicates if predicate.active}
