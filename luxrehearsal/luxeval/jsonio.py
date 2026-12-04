"""确定性 JSON 读写：固定缩进、固定结尾换行、原子写出。"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from typing import Any

from .errors import E_IO, EvalError


def loads_json(text: str, source: str) -> Any:
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise EvalError(
            E_IO,
            f"JSON 解析失败: {source}",
            [
                {
                    "location": source,
                    "field": "<json>",
                    "value": f"line {exc.lineno} col {exc.colno}",
                    "reason": exc.msg,
                }
            ],
        ) from exc


def load_json(path: str) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return loads_json(handle.read(), path)
    except FileNotFoundError as exc:
        raise EvalError(E_IO, f"输入文件不存在: {path}", [{"location": path, "reason": "missing"}]) from exc
    except OSError as exc:  # pragma: no cover - 权限等环境问题
        raise EvalError(E_IO, f"输入文件不可读: {path}: {exc}") from exc


def canonical_dumps(obj: Any) -> str:
    """规范化序列化：ensure_ascii=False、indent=2、键顺序保持插入顺序。

    调用方负责对列表排序；本函数不做 sort_keys，以保留报告的阅读顺序。
    """
    return json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def write_json(path: str, obj: Any) -> None:
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    payload = canonical_dumps(obj)
    fd, tmp_path = tempfile.mkstemp(prefix=".luxeval-", suffix=".json.tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, path)
    except OSError as exc:  # pragma: no cover
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise EvalError(E_IO, f"报告写出失败: {path}: {exc}") from exc


def sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
