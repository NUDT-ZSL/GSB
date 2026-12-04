"""JSON / JSONL 读写与路径解析辅助（仅标准库）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def load_json(path: str | Path) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def dump_json(path: str | Path, payload: Any, *, indent: int = 2) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=indent, sort_keys=False)
        handle.write("\n")
    return path


def load_jsonl(path: str | Path) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    with open(path, "r", encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:  # pragma: no cover - 防御
                raise ValueError(f"{path}:{line_no} 不是合法 JSON: {exc}") from exc
            events.append(record)
    return events


def dump_jsonl(path: str | Path, records: Iterable[dict[str, Any]]) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True))
            handle.write("\n")
    return path


def resolve_path(value: str | Path | None, base: str | Path | None = None) -> Path:
    """把配置中的相对路径解析为绝对路径。

    解析顺序：绝对路径原样返回；相对路径优先相对 ``base``（通常是配置文件目录或
    项目根），其次相对当前工作目录，最后相对项目根目录。
    """
    if value is None:
        raise ValueError("路径不能为空")
    path = Path(value)
    if path.is_absolute():
        return path
    candidates = []
    if base is not None:
        base_path = Path(base)
        if not base_path.is_dir():
            base_path = base_path.parent
        candidates.append(base_path / path)
    candidates.append(Path.cwd() / path)
    candidates.append(PROJECT_ROOT / path)
    for candidate in candidates:
        if candidate.exists():
            return candidate.resolve()
    return (candidates[0]).resolve()


def sha256_text(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_json(payload: Any) -> str:
    """稳定序列化：排序键、无多余空白，用于内容哈希与快照比对。"""
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
