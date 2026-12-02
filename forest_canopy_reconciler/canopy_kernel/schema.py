"""领域字段别名、排序与稳定标识工具。"""

from __future__ import annotations

import hashlib
import json
from typing import Any

PLOT_ID = "plot_id"
SPECIES_ID = "species_id"

FIELD_DBH = "dbh_cm"
FIELD_CROWN = "crown_width_m"
FIELD_HEALTH = "health_grade"

FIELD_ALIASES: dict[str, str] = {
    FIELD_DBH: FIELD_DBH,
    "dbh": FIELD_DBH,
    "dbh_cm": FIELD_DBH,
    "diameter": FIELD_DBH,
    "diameter_cm": FIELD_DBH,
    "diameter_at_breast_height_cm": FIELD_DBH,
    "胸径": FIELD_DBH,
    "胸径(cm)": FIELD_DBH,
    "胸径（cm）": FIELD_DBH,
    FIELD_CROWN: FIELD_CROWN,
    "crown": FIELD_CROWN,
    "crown_width": FIELD_CROWN,
    "crown_width_m": FIELD_CROWN,
    "冠幅": FIELD_CROWN,
    "冠幅(m)": FIELD_CROWN,
    "冠幅（m）": FIELD_CROWN,
    FIELD_HEALTH: FIELD_HEALTH,
    "health": FIELD_HEALTH,
    "health_status": FIELD_HEALTH,
    "health_grade": FIELD_HEALTH,
    "健康": FIELD_HEALTH,
    "健康等级": FIELD_HEALTH,
}

FIELD_LABELS = {
    FIELD_DBH: "胸径（cm）",
    FIELD_CROWN: "冠幅（m）",
    FIELD_HEALTH: "健康等级",
}

CORE_FIELDS = (FIELD_DBH, FIELD_CROWN, FIELD_HEALTH)


def normalize_field_name(field_name: Any) -> str:
    if not isinstance(field_name, str) or not field_name.strip():
        raise ValueError("字段名必须是非空字符串")
    stripped = field_name.strip()
    return FIELD_ALIASES.get(stripped.lower(), FIELD_ALIASES.get(stripped, stripped))


def field_label(field_name: str) -> str:
    return FIELD_LABELS.get(field_name, field_name)


def object_key(plot_id: str, species_id: str) -> str:
    return f"{plot_id}::{species_id}"


def parse_object_key(key: str) -> tuple[str, str]:
    plot_id, species_id = key.split("::", 1)
    return plot_id, species_id


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def stable_hash(*parts: Any, length: int = 16) -> str:
    digest = hashlib.sha256(canonical_json(parts).encode("utf-8")).hexdigest()
    return digest[:length]


def json_scalar_sort_key(value: Any) -> tuple[int, str]:
    """为 JSON 标量提供稳定排序键。"""
    if value is None:
        return (0, "null")
    if isinstance(value, bool):
        return (1, f"bool:{value}")
    if isinstance(value, (int, float)):
        return (2, f"number:{float(value):.12f}")
    return (3, str(value))
