"""把内部对象转换为可 JSON 持久化的原生结构。"""

from __future__ import annotations

from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any

from .config import INITIAL_NODES_FILE


def to_plain(obj: Any) -> Any:
    """递归把 dataclass、tuple 等转换为排序稳定的 JSON 原生类型。"""

    if is_dataclass(obj):
        return to_plain(asdict(obj))
    if isinstance(obj, dict):
        return {key: to_plain(obj[key]) for key in sorted(obj)}
    if isinstance(obj, (list, tuple)):
        return [to_plain(item) for item in obj]
    return obj


def load_initial_node_mapping(data_dir: str | Path) -> dict[str, str]:
    mapping: dict[str, str] = {}
    with (Path(data_dir) / INITIAL_NODES_FILE).open("r", encoding="utf-8", newline="") as handle:
        header = handle.readline().strip().split(",")
        if header != ["directory_label", "initial_node"]:
            raise ValueError("初始节点映射表头不符合 directory_label,initial_node")
        for line in handle:
            if not line.strip():
                continue
            label, node = line.rstrip("\n").split(",")
            mapping[label] = node
    return mapping
