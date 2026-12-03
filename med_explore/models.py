"""Validation and parsing for resources, queries and historical exposures."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import date
from typing import Any, Mapping

from .errors import KernelError
from .topics import TopicLexicon


@dataclass(frozen=True)
class Resource:
    resource_id: str
    body_part: str
    signs: tuple[str, ...]
    quality_score: float
    uploaded_at: date
    title: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "resource_id": self.resource_id,
            "body_part": self.body_part,
            "signs": list(self.signs),
            "quality_score": self.quality_score,
            "uploaded_at": self.uploaded_at.isoformat(),
            "title": self.title,
        }


@dataclass(frozen=True)
class Query:
    query_id: str
    text: str
    query_date: date
    body_parts: tuple[str, ...]
    signs: tuple[str, ...]
    mentions: tuple[dict[str, Any], ...]


def _parse_date(value: Any) -> date:
    if not isinstance(value, str) or not value.strip():
        raise KernelError("E_INVALID_DATE", "日期必须是非空 ISO 日期字符串")
    text = value.strip()
    try:
        return date.fromisoformat(text[:10])
    except ValueError as exc:
        raise KernelError("E_INVALID_DATE", f"日期格式无效: {value}") from exc


def parse_resource(
    raw: Mapping[str, Any],
    lexicon: TopicLexicon,
    index: int,
) -> Resource:
    if not isinstance(raw, Mapping):
        raise KernelError("E_RESOURCE_INVALID", "资源条目必须是对象", index=index)

    resource_id = raw.get("resource_id")
    if not isinstance(resource_id, str) or not resource_id.strip():
        raise KernelError(
            "E_RESOURCE_MISSING_ID",
            "缺少非空 resource_id",
            index=index,
        )

    body_part = raw.get("body_part")
    if not isinstance(body_part, str) or not body_part.strip():
        raise KernelError(
            "E_RESOURCE_MISSING_BODY",
            "缺少非空 body_part",
            resource_id=resource_id,
        )

    signs_raw = raw.get("signs")
    if not isinstance(signs_raw, list) or not signs_raw:
        raise KernelError(
            "E_RESOURCE_MISSING_SIGNS",
            "缺少非空 signs 标注",
            resource_id=resource_id,
        )
    signs: list[str] = []
    for sign in signs_raw:
        if not isinstance(sign, str) or not sign.strip():
            raise KernelError(
                "E_RESOURCE_INVALID_SIGNS",
                "signs 只能包含非空字符串",
                resource_id=resource_id,
            )
        canonical = lexicon.canonical_sign(sign)
        if canonical not in signs:
            signs.append(canonical)

    quality_raw = raw.get("quality_score")
    if isinstance(quality_raw, bool) or not isinstance(quality_raw, (int, float)):
        code = (
            "E_RESOURCE_MISSING_QUALITY"
            if "quality_score" not in raw
            else "E_RESOURCE_INVALID_QUALITY"
        )
        raise KernelError(code, "quality_score 必须是 0 到 1 的数值", resource_id=resource_id)
    quality = float(quality_raw)
    if not math.isfinite(quality) or quality < 0 or quality > 1:
        raise KernelError(
            "E_RESOURCE_INVALID_QUALITY",
            "quality_score 必须是 0 到 1 的数值",
            resource_id=resource_id,
            value=quality_raw,
        )

    uploaded_raw = raw.get("uploaded_at")
    if uploaded_raw is None:
        raise KernelError(
            "E_RESOURCE_MISSING_UPLOAD_TIME",
            "缺少 uploaded_at",
            resource_id=resource_id,
        )
    try:
        uploaded_at = _parse_date(uploaded_raw)
    except KernelError as exc:
        raise KernelError(
            "E_RESOURCE_INVALID_UPLOAD_TIME",
            "uploaded_at 必须是有效 ISO 日期",
            resource_id=resource_id,
            value=uploaded_raw,
        ) from exc

    title = raw.get("title", "")
    if not isinstance(title, str):
        title = str(title)

    return Resource(
        resource_id=resource_id.strip(),
        body_part=lexicon.canonical_body(body_part),
        signs=tuple(signs),
        quality_score=quality,
        uploaded_at=uploaded_at,
        title=title,
    )


def parse_query(
    raw: Mapping[str, Any],
    lexicon: TopicLexicon,
    default_date: date | None,
) -> Query:
    if not isinstance(raw, Mapping):
        raise KernelError("E_QUERY_INVALID", "查询条目必须是对象")

    query_id = raw.get("query_id")
    if not isinstance(query_id, str) or not query_id.strip():
        raise KernelError("E_QUERY_MISSING_ID", "缺少非空 query_id")

    text = raw.get("query_text", raw.get("text"))
    if not isinstance(text, str) or not text.strip():
        raise KernelError(
            "E_QUERY_INVALID_TEXT",
            "query_text 必须是非空字符串",
            query_id=query_id,
        )

    date_raw = raw.get("query_date", default_date)
    if date_raw is None:
        raise KernelError(
            "E_QUERY_MISSING_DATE",
            "query_date 缺失且未提供默认日期",
            query_id=query_id,
        )
    try:
        query_date = _parse_date(date_raw if isinstance(date_raw, str) else date_raw.isoformat())
    except (KernelError, AttributeError) as exc:
        raise KernelError(
            "E_QUERY_INVALID_DATE",
            "query_date 必须是有效 ISO 日期",
            query_id=query_id,
        ) from exc

    body_parts, signs, mentions = lexicon.extract(text)
    if not body_parts:
        raise KernelError(
            "E_QUERY_MISSING_BODY",
            "查询中未识别出已知解剖部位",
            query_id=query_id,
        )
    if not signs:
        raise KernelError(
            "E_QUERY_MISSING_SIGN",
            "查询中未识别出已知影像征象主题",
            query_id=query_id,
        )

    return Query(
        query_id=query_id.strip(),
        text=text,
        query_date=query_date,
        body_parts=tuple(body_parts),
        signs=tuple(signs),
        mentions=tuple(mentions),
    )


def parse_historical_exposure(
    raw: Mapping[str, Any],
    valid_resource_ids: set[str],
    default_date: date | None,
    index: int,
) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise KernelError("E_EXPOSURE_INVALID", "曝光记录必须是对象", index=index)
    resource_id = raw.get("resource_id")
    if not isinstance(resource_id, str) or not resource_id.strip():
        raise KernelError(
            "E_EXPOSURE_MISSING_RESOURCE",
            "曝光记录缺少 resource_id",
            index=index,
        )
    resource_id = resource_id.strip()
    if resource_id not in valid_resource_ids:
        raise KernelError(
            "E_EXPOSURE_UNKNOWN_RESOURCE",
            "曝光记录引用了未知或已跳过的资源",
            index=index,
            resource_id=resource_id,
        )

    date_raw = raw.get("query_date", raw.get("date", default_date))
    if date_raw is None:
        raise KernelError(
            "E_EXPOSURE_MISSING_DATE",
            "曝光记录缺少 query_date",
            index=index,
            resource_id=resource_id,
        )
    try:
        query_date = _parse_date(date_raw if isinstance(date_raw, str) else date_raw.isoformat())
    except (KernelError, AttributeError) as exc:
        raise KernelError(
            "E_EXPOSURE_INVALID_DATE",
            "曝光记录日期无效",
            index=index,
            resource_id=resource_id,
        ) from exc

    position = raw.get("position")
    if isinstance(position, bool) or not isinstance(position, int) or position < 1:
        raise KernelError(
            "E_EXPOSURE_INVALID_POSITION",
            "position 必须是正整数",
            index=index,
            resource_id=resource_id,
        )

    clicked = raw.get("clicked", 0)
    if isinstance(clicked, bool):
        clicked = int(clicked)
    if not isinstance(clicked, int) or clicked not in (0, 1):
        raise KernelError(
            "E_EXPOSURE_INVALID_CLICK",
            "clicked 必须是 0 或 1",
            index=index,
            resource_id=resource_id,
        )

    explored = raw.get("is_exploration", raw.get("explored", False))
    if isinstance(explored, int) and not isinstance(explored, bool):
        if explored not in (0, 1):
            raise KernelError(
                "E_EXPOSURE_INVALID_FLAG",
                "explored/is_exploration 必须是布尔值或 0/1",
                index=index,
                resource_id=resource_id,
            )
        explored = bool(explored)
    elif not isinstance(explored, bool):
        raise KernelError(
            "E_EXPOSURE_INVALID_FLAG",
            "explored/is_exploration 必须是布尔值或 0/1",
            index=index,
            resource_id=resource_id,
        )

    theme_tags = raw.get("theme_tags", [])
    if not isinstance(theme_tags, list) or any(
        not isinstance(tag, str) for tag in theme_tags
    ):
        raise KernelError(
            "E_EXPOSURE_INVALID_THEMES",
            "theme_tags 必须是字符串列表",
            index=index,
            resource_id=resource_id,
        )

    event_key = raw.get("exposure_id")
    if not isinstance(event_key, str) or not event_key.strip():
        seed = json.dumps(
            [resource_id, query_date.isoformat(), position, raw.get("query_id", "")],
            ensure_ascii=False,
            sort_keys=True,
        )
        event_key = "history:" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:24]
    else:
        event_key = "history:" + event_key.strip()

    return {
        "event_key": event_key,
        "resource_id": resource_id,
        "query_id": str(raw.get("query_id", "")),
        "query_date": query_date.isoformat(),
        "position": position,
        "is_exploration": explored,
        "cost": 0.0,
        "clicked": clicked,
        "theme_tags": theme_tags,
        "score": None,
        "selection_score": None,
        "source": "historical",
    }


def parse_date_input(value: Any, field_name: str) -> date:
    try:
        if isinstance(value, date):
            return value
        return _parse_date(value)
    except KernelError as exc:
        raise KernelError(
            "E_INVALID_DATE",
            f"{field_name} 必须是有效 ISO 日期",
            field=field_name,
            value=value,
        ) from exc
