"""JSON / JSONL 读写、确定性序列化与文件指纹（仅标准库）。"""

from __future__ import annotations

import hashlib
import json
import os
from typing import Any, Iterable, Iterator, Tuple


def ensure_dir(path: str) -> str:
    os.makedirs(path, exist_ok=True)
    return path


def canonical_dumps(obj: Any) -> str:
    """确定性 JSON 文本：排序键、无多余空白差异、中文不转义。"""
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2, default=_json_default)


def _json_default(value: Any) -> Any:
    if isinstance(value, (set, tuple)):
        return list(value)
    raise TypeError(f"不可序列化对象: {type(value)!r}")


def write_json(path: str, obj: Any) -> None:
    ensure_dir(os.path.dirname(os.path.abspath(path)))
    text = canonical_dumps(obj) + "\n"
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def write_jsonl(path: str, rows: Iterable[Any]) -> int:
    ensure_dir(os.path.dirname(os.path.abspath(path)))
    count = 0
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True, default=_json_default))
            handle.write("\n")
            count += 1
    return count


def read_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def read_jsonl_lines(path: str) -> Iterator[Tuple[int, str]]:
    """逐行产出 ``(行号从 1 开始, 原始行文本)``，保留坏行供解析器登记。"""
    with open(path, "r", encoding="utf-8") as handle:
        for lineno, raw in enumerate(handle, start=1):
            yield lineno, raw.rstrip("\n")


def read_jsonl(path: str) -> list:
    rows = []
    for _, line in read_jsonl_lines(path):
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def stable_id(*parts: Any) -> str:
    """由若干稳定字段生成短标识（内容寻址，不依赖随机/时钟）。"""
    raw = "|".join(str(p) for p in parts)
    return "ID-" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12].upper()
