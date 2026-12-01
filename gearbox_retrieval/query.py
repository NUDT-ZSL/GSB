"""Work-order text parsing into shared recall/validation conditions."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from .constants import (
    CATEGORY_INFO,
    CATEGORY_NAMES,
    DOMAIN_KEYWORDS,
    KEYWORD_SYNONYMS,
    MODEL_ALIASES,
    VERSION_CEILING,
    VERSION_FLOOR,
)
from .errors import QueryError


def _compact(value: str) -> str:
    return (
        value.upper()
        .replace("－", "-")
        .replace("—", "-")
        .replace("–", "-")
        .replace("_", "")
        .replace(" ", "")
        .replace("-", "")
    )


_MODEL_INDEX: list[tuple[str, str, str]] = []
for _code, _aliases in MODEL_ALIASES.items():
    for _alias in _aliases:
        _MODEL_INDEX.append((_compact(_alias), _code, _alias))
_MODEL_INDEX.sort(key=lambda item: (-len(item[0]), item[1], item[2]))

_CATEGORY_INDEX: list[tuple[str, str, str]] = []
for _code, _info in CATEGORY_INFO.items():
    for _alias in _info["aliases"]:
        _CATEGORY_INDEX.append((str(_alias), _code, str(_alias)))
_CATEGORY_INDEX.sort(key=lambda item: (-len(item[0]), item[1], item[2]))


def _find_model(description: str) -> tuple[str, str] | None:
    compact = _compact(description)
    candidates: list[tuple[int, int, str, str]] = []
    for alias_compact, code, alias in _MODEL_INDEX:
        position = compact.find(alias_compact)
        if position >= 0:
            candidates.append((len(alias_compact), position, code, alias))
    if not candidates:
        return None
    # Longest alias wins.  Position and canonical code make the result stable
    # when two aliases of equal length are present.
    candidates.sort(key=lambda item: (-item[0], item[1], item[2], item[3]))
    return candidates[0][2], candidates[0][3]


def _find_category(description: str) -> tuple[str, str] | None:
    compact = _compact(description)
    candidates: list[tuple[int, int, str, str]] = []
    for alias, code, original in _CATEGORY_INDEX:
        position = compact.find(_compact(alias))
        if position >= 0:
            candidates.append((len(_compact(alias)), position, code, original))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (-item[0], item[1], item[2], item[3]))
    return candidates[0][2], candidates[0][3]


_NUMBER = r"(\d+(?:\.\d+)?)"
_VERSION_PREFIX = r"(?:(?<![A-Za-z0-9])V\s*|版本(?:号)?\s*[:：]?\s*)"
_RANGE_RE = re.compile(
    _VERSION_PREFIX
    + _NUMBER
    + r"\s*(?:-|~|—|–|至|到)\s*V?\s*"
    + _NUMBER,
    re.IGNORECASE,
)
_ABOVE_RE = re.compile(
    _VERSION_PREFIX + _NUMBER + r"\s*(?:及以上|以上|起|\+)",
    re.IGNORECASE,
)
_BELOW_RE = re.compile(
    _VERSION_PREFIX + _NUMBER + r"\s*(?:及以下|以下|以内)",
    re.IGNORECASE,
)
_EXACT_RE = re.compile(_VERSION_PREFIX + _NUMBER, re.IGNORECASE)


def _parse_version_text(text: str) -> tuple[float, float, str, bool] | None:
    matches: list[tuple[int, int, float, float, str]] = []
    for match in _RANGE_RE.finditer(text):
        low = float(match.group(1))
        high = float(match.group(2))
        matches.append((match.start(), match.end(), low, high, match.group(0)))
    for match in _ABOVE_RE.finditer(text):
        low = float(match.group(1))
        matches.append((match.start(), match.end(), low, VERSION_CEILING, match.group(0)))
    for match in _BELOW_RE.finditer(text):
        high = float(match.group(1))
        matches.append((match.start(), match.end(), VERSION_FLOOR, high, match.group(0)))
    for match in _EXACT_RE.finditer(text):
        value = float(match.group(1))
        matches.append((match.start(), match.end(), value, value, match.group(0)))
    if not matches:
        return None
    matches.sort(key=lambda item: (item[0], -(item[1] - item[0]), item[2], item[3]))
    start, end, low, high, raw = matches[0]
    del start, end
    if not math.isfinite(low) or not math.isfinite(high) or low > high:
        raise QueryError(
            "版本约束无法解析为有效区间",
            missing=["version"],
            details={"raw": raw},
        )
    return low, high, raw, True


def _coerce_version_range(
    constraint: Any,
) -> tuple[float, float, str | None, bool]:
    if constraint is None:
        return VERSION_FLOOR, VERSION_CEILING, None, False
    if isinstance(constraint, str):
        parsed = _parse_version_text(constraint)
        if parsed is None:
            raise QueryError(
                "版本约束无法识别",
                missing=["version"],
                details={"raw": constraint},
            )
        return parsed
    if isinstance(constraint, dict):
        try:
            low = float(
                constraint.get(
                    "min",
                    constraint.get("version_min", constraint.get("lower", VERSION_FLOOR)),
                )
            )
            high = float(
                constraint.get(
                    "max",
                    constraint.get("version_max", constraint.get("upper", VERSION_CEILING)),
                )
            )
        except (TypeError, ValueError) as exc:
            raise QueryError(
                "版本约束字段不是可比较数值",
                missing=["version"],
                details={"raw": constraint},
            ) from exc
        if not math.isfinite(low) or not math.isfinite(high) or low > high:
            raise QueryError(
                "版本约束上下界无效",
                missing=["version"],
                details={"raw": constraint},
            )
        raw = constraint.get("raw")
        return low, high, str(raw) if raw is not None else None, True
    if isinstance(constraint, (int, float)):
        value = float(constraint)
        if not math.isfinite(value):
            raise QueryError("版本值无效", missing=["version"])
        return value, value, str(constraint), True
    raise QueryError(
        "版本约束类型不支持",
        missing=["version"],
        details={"type": type(constraint).__name__},
    )


def _extract_keywords(
    description: str,
    *,
    model_alias: str,
    category_alias: str,
    version_raw: str | None,
) -> tuple[str, ...]:
    cleaned = description
    for value in (model_alias, category_alias, version_raw):
        if value:
            cleaned = cleaned.replace(value, " ")
    for source, target in KEYWORD_SYNONYMS.items():
        if source in cleaned and target not in cleaned:
            cleaned += " " + target

    found: list[tuple[int, str]] = []
    for keyword in DOMAIN_KEYWORDS:
        position = cleaned.find(keyword)
        if position >= 0:
            found.append((position, keyword))
    found.sort(key=lambda item: (item[0], item[1]))
    unique: list[str] = []
    for _, keyword in found:
        if keyword not in unique:
            unique.append(keyword)
    return tuple(unique)


@dataclass(frozen=True)
class QueryConditions:
    """The single condition object consumed by both recall and validation."""

    description: str
    model_code: str
    category_code: str
    version_min: float
    version_max: float
    version_specified: bool
    version_raw: str | None
    keywords: tuple[str, ...] = field(default_factory=tuple)
    model_alias: str | None = None
    category_alias: str | None = None

    @property
    def category_name(self) -> str:
        return CATEGORY_NAMES[self.category_code]

    @property
    def model(self) -> str:
        return self.model_code

    @property
    def category(self) -> str:
        return self.category_code

    @property
    def version_range(self) -> tuple[float, float]:
        return self.version_min, self.version_max

    @property
    def keyword_weights(self) -> dict[str, float]:
        return {keyword: 1.0 for keyword in self.keywords}

    def version_dict(self) -> dict[str, Any]:
        return {
            "min": round(self.version_min, 6),
            "max": round(self.version_max, 6),
            "specified": self.version_specified,
            "raw": self.version_raw,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "description": self.description,
            "model_code": self.model_code,
            "model_alias": self.model_alias,
            "category_code": self.category_code,
            "category_name": self.category_name,
            "category_alias": self.category_alias,
            "version": self.version_dict(),
            "version_min": round(self.version_min, 6),
            "version_max": round(self.version_max, 6),
            "keywords": list(self.keywords),
            "keyword_weights": self.keyword_weights,
        }

    def as_dict(self) -> dict[str, Any]:
        return self.to_dict()


def parse_query(
    description: str,
    *,
    version_constraint: Any = None,
) -> QueryConditions:
    """Extract and normalize model, category and a comparable version range.

    Missing model or category information raises :class:`QueryError` with the
    business code ``E_QUERY`` and the missing field names.
    """

    if not isinstance(description, str) or not description.strip():
        raise QueryError(
            "工单描述为空，无法抽取机型与部件类别",
            missing=["model", "category"],
        )
    if version_constraint is None:
        version_match = _parse_version_text(description)
        low, high, version_raw, specified = version_match or (
            VERSION_FLOOR,
            VERSION_CEILING,
            None,
            False,
        )
    else:
        low, high, version_raw, specified = _coerce_version_range(version_constraint)

    model = _find_model(description)
    category = _find_category(description)
    missing: list[str] = []
    if model is None:
        missing.append("model")
    if category is None:
        missing.append("category")
    if missing:
        labels = {"model": "机型", "category": "部件类别"}
        missing_text = "、".join(labels[name] for name in missing)
        raise QueryError(
            f"工单描述缺少必要要素：{missing_text}",
            missing=missing,
        )

    assert model is not None and category is not None
    model_code, model_alias = model
    category_code, category_alias = category
    keywords = _extract_keywords(
        description,
        model_alias=model_alias,
        category_alias=category_alias,
        version_raw=version_raw,
    )
    return QueryConditions(
        description=description.strip(),
        model_code=model_code,
        category_code=category_code,
        version_min=float(low),
        version_max=float(high),
        version_specified=bool(specified),
        version_raw=version_raw,
        keywords=keywords,
        model_alias=model_alias,
        category_alias=category_alias,
    )


def try_parse_query(
    description: str,
    *,
    version_constraint: Any = None,
) -> tuple[QueryConditions | None, dict[str, Any] | None]:
    """Non-raising convenience wrapper used by JSON-oriented callers."""

    try:
        return parse_query(description, version_constraint=version_constraint), None
    except QueryError as exc:
        return None, exc.to_dict()["error"]


def keyword_overlap(
    query_keywords: Iterable[str],
    query_weights: dict[str, float] | None,
    candidate_keywords: Iterable[str],
) -> tuple[float, list[str]]:
    """Weighted Dice overlap for the text route."""

    query_set = set(query_keywords)
    candidate_set = set(candidate_keywords)
    if not query_set or not candidate_set:
        return 0.0, []
    weights = query_weights or {keyword: 1.0 for keyword in query_set}
    common = sorted(query_set & candidate_set)
    common_weight = sum(weights.get(keyword, 1.0) for keyword in common)
    query_total = sum(weights.get(keyword, 1.0) for keyword in query_set)
    candidate_total = float(len(candidate_set))
    total = query_total + candidate_total
    if total <= 0:
        return 0.0, []
    return min(1.0, 2.0 * common_weight / total), common
