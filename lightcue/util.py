"""通用 IO 与规范化工具。"""
from __future__ import annotations

import json
import os
from typing import Any


def load_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def dump_json(path: str, payload: Any) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=False)
        handle.write("\n")


def canonical_json(payload: Any) -> str:
    """用于逐 cue / 结果集比对的规范化 JSON 字符串。"""
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_file(path: str) -> str:
    import hashlib

    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def cs_to_hms(t_cs: int) -> str:
    """把 centisecond tick 格式化为 HH:MM:SS.cs（两位小数秒）。"""
    if t_cs < 0:
        sign = "-"
        t_cs = -t_cs
    else:
        sign = ""
    total_cs = int(t_cs)
    hours, rem = divmod(total_cs, 3600 * 100)
    minutes, rem = divmod(rem, 60 * 100)
    seconds, cs = divmod(rem, 100)
    return f"{sign}{hours:02d}:{minutes:02d}:{seconds:02d}.{cs:02d}"


def round_float(value: float, digits: int = 6) -> float:
    """输出前收敛浮点噪声，保留可复核精度。"""
    return round(float(value), digits)
