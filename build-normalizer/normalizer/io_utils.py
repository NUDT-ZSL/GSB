"""本地文件读写与确定性序列化。"""

from __future__ import annotations

from pathlib import Path

import yaml


def write_yaml(path: str | Path, payload: object) -> None:
    """固定 dump 参数输出 YAML，保证同输入字节一致。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    text = yaml.safe_dump(
        payload,
        default_flow_style=False,
        sort_keys=True,
        allow_unicode=True,
        width=10000,
    )
    target.write_text(text, encoding="utf-8")


def read_yaml_documents(path: str | Path) -> list[dict]:
    """读取多文档 YAML 工作负载清单。"""
    with Path(path).open("r", encoding="utf-8") as handle:
        documents = [doc for doc in yaml.safe_load_all(handle) if doc is not None]
    return documents
