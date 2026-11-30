"""结构化结果与校准报告输出，浮点固定 6 位小数、键排序、无时间戳。"""

from __future__ import annotations

import json

FIXED_DECIMALS = 6


class _FixedMarker(float):
    """携带固定小数位渲染语义的 float 子类。"""


def fixed(value):
    if value is None:
        return None
    rounded = round(float(value), FIXED_DECIMALS)
    if rounded == 0.0:
        rounded = 0.0  # 归一化负零 -0.0，保证逐字节稳定
    return _FixedMarker(rounded)


def _mark(value):
    if isinstance(value, (bool, str, int)) or value is None:
        return value
    if isinstance(value, float):
        return fixed(value)
    if isinstance(value, dict):
        return {key: _mark(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_mark(item) for item in value]
    if hasattr(value, "tolist") and callable(value.tolist):
        return _mark(value.tolist())
    raise TypeError(f"不支持的 JSON 类型: {type(value)!r}")


class _FixedEncoder(json.JSONEncoder):
    def encode(self, value):
        return self._encode(value, 0)

    def _encode(self, value, level: int) -> str:
        indent = "  " * (level + 1)
        closing = "  " * level
        if isinstance(value, _FixedMarker):
            return f"{float(value):.{FIXED_DECIMALS}f}"
        if isinstance(value, bool):
            return "true" if value else "false"
        if value is None:
            return "null"
        if isinstance(value, int):
            return str(value)
        if isinstance(value, float):
            text = f"{value:.{FIXED_DECIMALS}f}"
            if value == 0.0:
                text = text[1:]
            return text
        if isinstance(value, str):
            return json.dumps(value, ensure_ascii=False)
        if isinstance(value, (list, tuple)):
            if not value:
                return "[]"
            lines = [
                f"{indent}{self._encode(item, level + 1)}" for item in value
            ]
            return "[\n" + ",\n".join(lines) + "\n" + closing + "]"
        if isinstance(value, dict):
            if not value:
                return "{}"
            lines = []
            for key in sorted(value):
                rendered_key = json.dumps(str(key), ensure_ascii=False)
                lines.append(
                    f"{indent}{rendered_key}: {self._encode(value[key], level + 1)}"
                )
            return "{\n" + ",\n".join(lines) + "\n" + closing + "}"
        raise TypeError(f"不支持的 JSON 类型: {type(value)!r}")


def dumps(payload: dict) -> str:
    return _FixedEncoder().encode(_mark(payload))


def write_json(payload: dict, path: str) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(dumps(payload))
        handle.write("\n")
