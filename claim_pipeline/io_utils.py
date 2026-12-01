"""JSON / CSV 读写与规范化序列化工具。"""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
from typing import Any, Iterable


def load_json(path: str | Path) -> Any:
    """以 UTF-8 读取 JSON 文件；文件不存在或 JSON 非法时抛出业务异常。"""
    from .errors import BusinessError, E_BAD_JSON, E_CONFIG_NOT_FOUND, E_MANIFEST_NOT_FOUND

    p = Path(path)
    if not p.exists():
        # 由调用方语义决定错误码，这里按文件名粗分
        code = E_CONFIG_NOT_FOUND if "config" in p.name else E_MANIFEST_NOT_FOUND
        raise BusinessError(code, f"文件不存在: {p}")
    try:
        text = p.read_text(encoding="utf-8")
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise BusinessError(E_BAD_JSON, f"JSON 解析失败 {p}: {exc}") from exc


def pretty_dumps(obj: Any) -> str:
    """稳定的、带缩进的 JSON 文本（末尾换行），用于落盘与 HTTP 响应。"""
    return json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=False) + "\n"


def canonical_dumps(obj: Any) -> str:
    """紧凑且键排序的规范化 JSON，用于哈希与逐字节一致性校验。"""
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_json(path: str | Path, obj: Any) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(pretty_dumps(obj), encoding="utf-8")
    return p


def write_csv(path: str | Path, rows: Iterable[dict], fieldnames: list[str]) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    # utf-8-sig 便于资料员用 Excel / WPS 直接打开中文表头
    with p.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return p


def resolve_data_path(path: str | Path, project_root: Path | None = None) -> Path:
    """解析请求中的路径：绝对路径原样使用；相对路径依次相对 CWD 与项目根。"""
    p = Path(path)
    if p.is_absolute():
        return p
    cwd_candidate = Path.cwd() / p
    if cwd_candidate.exists():
        return cwd_candidate.resolve()
    if project_root is not None:
        root_candidate = project_root / p
        if root_candidate.exists():
            return root_candidate.resolve()
    return (Path.cwd() / p).resolve()
