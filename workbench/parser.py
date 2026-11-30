"""Storyboard parser with explicit, non-silent business errors."""

from __future__ import annotations

import re
from collections import Counter
from typing import Any


PIPE_PATTERN = re.compile(r"\s*[|｜]\s*")
SHOT_NUMBER_PATTERN = re.compile(r"(?:镜头|镜号|shot|no\.?)?\s*#?\s*(\d+)", re.IGNORECASE)
SHOT_SIZES = (
    "大特写",
    "特写",
    "近景",
    "中近景",
    "中景",
    "中全景",
    "全景",
    "远景",
    "大远景",
)
EMPTY_SUBJECTS = {"", "-", "—", "无", "暂无", "未署名", "?", "？"}


def _error(
    business_code: str,
    code: str,
    message: str,
    shot: dict[str, Any],
) -> dict[str, Any]:
    return {
        "business_code": business_code,
        "code": code,
        "message": message,
        "ordinal": shot["ordinal"],
        "shot_number": shot["shot_number"],
        "source_line": shot["source_line"],
        "severity": "error",
    }


def _extract_shot_number(value: str) -> int | None:
    match = SHOT_NUMBER_PATTERN.search(value)
    if not match:
        return None
    return int(match.group(1))


def _normalize_shot_size(value: str) -> str:
    candidate = value.strip()
    for shot_size in SHOT_SIZES:
        if shot_size in candidate:
            return shot_size
    return candidate


def parse_storyboard(text: str, source_name: str | None = None) -> dict[str, Any]:
    """Parse pipe-delimited Chinese storyboard rows.

    Expected row format:
        镜头号 | 景别 | 主体角色 | 动作 | 场景地点 | 情绪标签

    Every content row is retained. Invalid and incomplete rows become shot records
    with explicit errors; they are never dropped.
    """

    shots: list[dict[str, Any]] = []
    global_errors: list[dict[str, Any]] = []
    ordinal = 0
    content_line_numbers: list[int] = []

    for line_number, raw_line in enumerate(text.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("//"):
            continue
        if stripped.startswith(">") or stripped.startswith("分镜表"):
            continue

        content_line_numbers.append(line_number)
        fields = PIPE_PATTERN.split(stripped)
        padded = (fields + [""] * 6)[:6]
        number_text, size_text, character_text, action_text, location_text, emotion_text = padded
        shot_number = _extract_shot_number(number_text)

        shot: dict[str, Any] = {
            "ordinal": ordinal,
            "shot_id": f"shot_{ordinal + 1:03d}",
            "shot_number": shot_number,
            "shot_number_text": number_text.strip(),
            "sizes": _normalize_shot_size(size_text),
            "character": character_text.strip(),
            "action": action_text.strip(),
            "location": location_text.strip(),
            "emotion": emotion_text.strip(),
            "source_line": line_number,
            "source_name": source_name,
            "raw_text": stripped,
            "errors": [],
        }

        if shot_number is None:
            shot["errors"].append(
                _error(
                    "SB003_MISSING_SHOT_NUMBER",
                    "MISSING_SHOT_NUMBER",
                    "镜头号缺失或无法解析。",
                    shot,
                )
            )
        if len(fields) != 6:
            shot["errors"].append(
                _error(
                    "SB004_INVALID_FIELD_COUNT",
                    "INVALID_FIELD_COUNT",
                    f"镜头字段数为 {len(fields)}，应为 6 个以 | 分隔的字段。",
                    shot,
                )
            )
        if shot["character"] in EMPTY_SUBJECTS:
            shot["errors"].append(
                _error(
                    "SB001_MISSING_SUBJECT",
                    "MISSING_SUBJECT",
                    "镜头缺少主体角色；该镜头保留并降级为场景参考生成。",
                    shot,
                )
            )

        shots.append(shot)
        ordinal += 1

    number_counts = Counter(
        shot["shot_number"] for shot in shots if shot["shot_number"] is not None
    )
    duplicate_numbers = sorted(
        number for number, count in number_counts.items() if count > 1
    )
    for shot in shots:
        if shot["shot_number"] in duplicate_numbers:
            shot["errors"].append(
                _error(
                    "SB002_DUPLICATE_SHOT_NUMBER",
                    "DUPLICATE_SHOT_NUMBER",
                    f"镜头号 {shot['shot_number']} 重复；按源行顺序保留并使用唯一内部序号。",
                    shot,
                )
            )

    for shot in shots:
        global_errors.extend(shot["errors"])

    error_counts = Counter(error["business_code"] for error in global_errors)
    return {
        "shots": shots,
        "errors": global_errors,
        "error_counts": dict(sorted(error_counts.items())),
        "duplicate_shot_numbers": duplicate_numbers,
        "content_line_numbers": content_line_numbers,
        "content_row_count": len(shots),
    }


def public_shot_summary(shot: dict[str, Any]) -> dict[str, Any]:
    return {
        "ordinal": shot["ordinal"],
        "shot_id": shot["shot_id"],
        "shot_number": shot["shot_number"],
        "sizes": shot["sizes"],
        "character": shot["character"] or None,
        "action": shot["action"],
        "location": shot["location"],
        "emotion": shot["emotion"],
        "source_line": shot["source_line"],
        "source_name": shot["source_name"],
        "errors": shot["errors"],
    }
