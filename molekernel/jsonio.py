"""规范 JSON 读写。

统一键排序、缩进与结尾换行，保证固定种子下重复生成的清单与请求
逐字节一致，便于在同一输入上比对校验结论。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def dumps_canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, indent=2) + "\n"


def write_json(path: str | Path, obj: Any) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(dumps_canonical(obj), encoding="utf-8")
    return target


def read_json(path: str | Path) -> Any:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def read_jsonl(path: str | Path) -> list[dict[str, Any]]:
    """读取 JSON Lines；跳过空行，损坏的末行由调用方决定是否报错。"""

    records: list[dict[str, Any]] = []
    source = Path(path)
    if not source.exists():
        return records
    with source.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                records.append(json.loads(line))
    return records
