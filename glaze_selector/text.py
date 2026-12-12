from __future__ import annotations

import math
import re
import unicodedata
from functools import lru_cache
from typing import Any, Iterable


_SUBSCRIPT = str.maketrans("₀₁₂₃₄₅₆₇₈₉", "0123456789")
_SEPARATORS = re.compile(r"[\s_\-—:：/\\|,，;；()（）\[\]【】{}]+")


@lru_cache(maxsize=32768)
def _norm_key_cached(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).translate(_SUBSCRIPT)
    text = text.strip().lower()
    text = text.replace("℃", "c").replace("°c", "c").replace("%", "pct")
    return _SEPARATORS.sub("", text)


def norm_key(value: Any) -> str:
    """Normalize a field or material name for tolerant matching."""
    if value is None:
        return ""
    return _norm_key_cached(str(value))


def norm_text(value: Any) -> str:
    return norm_key(value)


def first(row: dict[str, Any], aliases: Iterable[str], default: Any = None) -> Any:
    for alias in aliases:
        key = norm_key(alias)
        if key in row:
            value = row[key]
            if value not in (None, ""):
                return value
    return default


def all_values(row: dict[str, Any], aliases: Iterable[str]) -> list[Any]:
    wanted = {norm_key(alias) for alias in aliases}
    return [
        value
        for key, value in row.items()
        if key in wanted and value not in (None, "")
    ]


def as_float(value: Any, default: float | None = None) -> float | None:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        result = float(value)
        return result if math.isfinite(result) else default
    text = str(value).strip()
    if not text:
        return default
    text = (
        text.replace(",", "")
        .replace("，", "")
        .replace("公斤", "")
        .replace("千克", "")
        .replace("kg", "")
        .replace("KG", "")
        .replace("元", "")
        .replace("¥", "")
        .replace("￥", "")
        .strip()
    )
    match = re.search(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?", text)
    if not match:
        return default
    try:
        result = float(match.group(0))
    except ValueError:
        return default
    return result if math.isfinite(result) else default


def as_int(value: Any, default: int | None = None) -> int | None:
    result = as_float(value)
    if result is None:
        return default
    return int(round(result))


def as_bool(value: Any, default: bool = False) -> bool:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = norm_key(value)
    if text in {
        "1",
        "true",
        "yes",
        "y",
        "on",
        "是",
        "有",
        "含",
        "含铅",
        "允许",
        "允许含铅",
    }:
        return True
    if text in {
        "0",
        "false",
        "no",
        "n",
        "off",
        "否",
        "无",
        "不含",
        "无铅",
        "不允许",
        "禁止",
    }:
        return False
    return default


def parse_number_pair(value: Any) -> tuple[float, float] | None:
    if value is None or value == "":
        return None
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        low, high = as_float(value[0]), as_float(value[1])
        if low is not None and high is not None:
            return (min(low, high), max(low, high))
    if isinstance(value, dict):
        normalized = {norm_key(key): item for key, item in value.items()}
        low = as_float(first(normalized, ("min", "low", "from", "下限", "最低")))
        high = as_float(first(normalized, ("max", "high", "to", "上限", "最高")))
        if low is not None and high is not None:
            return (min(low, high), max(low, high))
    text = unicodedata.normalize("NFKC", str(value))
    numbers = [
        float(item)
        for item in re.findall(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)", text)
    ]
    if len(numbers) >= 2:
        return (min(numbers[0], numbers[1]), max(numbers[0], numbers[1]))
    if len(numbers) == 1:
        return (numbers[0], numbers[0])
    return None


def parse_price(value: Any) -> float | None:
    price = as_float(value)
    if price is None:
        return None
    text = str(value).lower()
    if "吨" in text or "/t" in text or "per ton" in text or "tonne" in text:
        price /= 1000.0
    return price


def parse_stock_kg(value: Any) -> float | None:
    stock = as_float(value)
    if stock is None:
        return None
    text = str(value).lower()
    if "吨" in text or text.endswith("t") or "/t" in text or "tonne" in text:
        stock *= 1000.0
    return stock


def parse_mapping(value: Any) -> dict[str, float]:
    """Parse a component mapping from JSON, CSV-cell JSON, or compact text."""
    if value is None or value == "":
        return {}
    if isinstance(value, dict):
        source = {norm_key(key): item for key, item in value.items()}
    elif isinstance(value, (list, tuple)):
        result: dict[str, float] = {}
        for item in value:
            if isinstance(item, dict):
                item = {norm_key(key): entry for key, entry in item.items()}
                key = first(
                    item,
                    (
                        "material_id",
                        "component",
                        "oxide",
                        "name",
                        "原料",
                        "组分",
                        "氧化物",
                        "名称",
                    ),
                )
                amount = first(
                    item,
                    (
                        "ratio",
                        "amount",
                        "parts",
                        "value",
                        "配比",
                        "比例",
                        "含量",
                        "份数",
                    ),
                )
                number = as_float(amount)
                if key is not None and number is not None:
                    result[str(key)] = result.get(str(key), 0.0) + number
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                number = as_float(item[1])
                if number is not None:
                    result[str(item[0])] = result.get(str(item[0]), 0.0) + number
        return result
    else:
        text = str(value).strip()
        if text.startswith("{") or text.startswith("["):
            import json

            try:
                return parse_mapping(json.loads(text))
            except (json.JSONDecodeError, TypeError):
                pass
        source = {}
        for part in re.split(r"[;；|,\n]+", text):
            pair = re.split(r"[:=：]", part, maxsplit=1)
            if len(pair) != 2:
                continue
            number = as_float(pair[1])
            if number is not None and pair[0].strip():
                source[pair[0].strip()] = number
        if source:
            return source
        return {}

    result: dict[str, float] = {}
    for key, amount in source.items():
        number = as_float(amount)
        if number is not None and number >= 0:
            result[str(key)] = result.get(str(key), 0.0) + number
    return result


def parse_color(row: dict[str, Any], prefix: str = "") -> tuple[float, float, float]:
    """Return L*, a*, b*, accepting Lab or LCh aliases."""
    p = prefix
    lightness = first(
        row,
        (
            f"{p}l",
            f"{p}lab_l",
            f"{p}color_l",
            f"{p}lightness",
            f"{p}value",
            "lightness",
            "l_star",
            "cie_l",
            "measured_l",
            "chromaticity_l",
            "color_lightness",
            "lab_lightness",
            "明度",
            "明度值",
            "亮度",
            "l值",
            "目标明度",
        ),
    )
    a_value = first(
        row,
        (
            f"{p}a",
            f"{p}lab_a",
            f"{p}color_a",
            "a_star",
            "cie_a",
            "measured_a",
            "chromaticity_a",
            "lab_a",
            "a值",
        ),
    )
    b_value = first(
        row,
        (
            f"{p}b",
            f"{p}lab_b",
            f"{p}color_b",
            "b_star",
            "cie_b",
            "measured_b",
            "chromaticity_b",
            "lab_b",
            "b值",
        ),
    )
    hue = first(
        row,
        (
            f"{p}hue",
            f"{p}hue_deg",
            f"{p}hue_angle",
            f"{p}色相",
            f"{p}h",
            "色相",
            "色相角",
            "目标色相",
        ),
    )
    chroma = first(
        row,
        (
            f"{p}chroma",
            f"{p}chroma_c",
            f"{p}saturation",
            f"{p}彩度",
            f"{p}饱和度",
            f"{p}c",
            "彩度",
            "饱和度",
            "目标彩度",
        ),
    )
    l_number = as_float(lightness)
    a_number = as_float(a_value)
    b_number = as_float(b_value)
    if l_number is not None and a_number is not None and b_number is not None:
        return l_number, a_number, b_number
    if l_number is not None and hue is not None and chroma is not None:
        hue_number = as_float(hue)
        chroma_number = as_float(chroma)
        if hue_number is not None and chroma_number is not None:
            angle = math.radians(hue_number)
            return (
                l_number,
                chroma_number * math.cos(angle),
                chroma_number * math.sin(angle),
            )
    return float("nan"), float("nan"), float("nan")


def parse_transparency(value: Any) -> float | None:
    if value is None or value == "":
        return None
    number = as_float(value)
    text = norm_key(value)
    if any(token in text for token in ("不透明", "opaque", "失透")):
        return 0.0
    if any(token in text for token in ("半透明", "semitransparent", "semitranslucent")):
        return 1.0
    if any(token in text for token in ("微透明", "slightlytransparent")):
        return 1.5
    if any(token in text for token in ("透明", "transparent", "clear")):
        return 2.0
    if number is None:
        return None
    if 0.0 <= number <= 1.0:
        return number * 2.0
    return number
