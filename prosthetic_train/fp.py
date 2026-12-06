"""整数定点基础设施。

所有物理量（力矩 N·m、角度 °、疲劳度）均以 ``SCALE=1000`` 缩放为整数存储：
例如 ``60000`` 表示 60.000 N·m，``120000`` 表示 120.000°。
仿真全过程只做整数加减乘除（整除向下取整），不使用浮点，保证可复核、可复现。
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from typing import Any

SCALE = 1000


def is_fixed_int(value: Any) -> bool:
    """定点字段必须是真正的 int（排除 bool 与浮点）。"""
    return isinstance(value, int) and not isinstance(value, bool)


def clamp_int(value: int, lo: int, hi: int) -> int:
    if value < lo:
        return lo
    if value > hi:
        return hi
    return value


def fixed_mul_div(value_fp: int, coefficient_fp: int, scale: int = SCALE) -> int:
    """定点乘法后按 scale 整除（向下取整）：``value * coeff // scale``。"""
    return value_fp * coefficient_fp // scale


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def dump_json(path: str, payload: Any) -> None:
    """确定性 JSON 落盘：固定缩进、不转义中文、末尾换行、原子替换。"""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n"
    fd, tmp_path = tempfile.mkstemp(prefix=".tmp-", dir=directory, suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp_path, path)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def read_text(path: str) -> str:
    with open(path, "r", encoding="utf-8") as handle:
        return handle.read()
