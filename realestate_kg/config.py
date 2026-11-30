from __future__ import annotations

import json
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .models import TextRecord
from .util import content_fingerprint, read_json, read_jsonl


@dataclass(frozen=True)
class DataBundle:
    base_dir: Path
    config: dict[str, Any]
    dictionary: dict[str, Any]
    entity_types: dict[str, Any]
    relation_patterns: dict[str, Any]
    texts: tuple[TextRecord, ...]
    annotations: dict[str, Any] | None

    @property
    def relation_by_label(self) -> dict[str, dict[str, Any]]:
        return {
            item["label"]: item
            for item in self.relation_patterns.get("relations", [])
        }

    @property
    def relation_order(self) -> list[str]:
        return [
            item["label"]
            for item in self.relation_patterns.get("relations", [])
        ]

    @property
    def type_records(self) -> dict[str, dict[str, Any]]:
        return {
            item["label"]: item
            for item in self.entity_types.get("types", [])
        }


def _read_text_payload(path: Path) -> list[dict[str, Any]]:
    first_non_space = ""
    with path.open("r", encoding="utf-8") as handle:
        for char in handle.read():
            if not char.isspace():
                first_non_space = char
                break
    if first_non_space == "[":
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, list):
            raise ValueError(f"{path} 必须是 JSON 数组或 JSON Lines")
        return value
    return read_jsonl(path)


def load_text_records(
    path: Path,
    order: str = "sorted",
    seed: int = 0,
) -> tuple[TextRecord, ...]:
    payload = _read_text_payload(path)
    records: list[TextRecord] = []
    seen_ids: dict[str, str] = {}
    for index, item in enumerate(payload):
        if not isinstance(item, dict):
            raise ValueError(f"{path} 第 {index + 1} 条文本必须是对象")
        text_id = str(item.get("text_id", "")).strip()
        text = str(item.get("text", ""))
        if not text_id:
            raise ValueError(f"{path} 第 {index + 1} 条文本缺少 text_id")
        content_key = content_fingerprint(text)
        if text_id in seen_ids:
            if seen_ids[text_id] == content_key:
                # Exact repeated input lines are idempotent.
                continue
            raise ValueError(f"text_id 重复且内容不同：{text_id}")
        seen_ids[text_id] = content_key
        records.append(
            TextRecord(
                text_id=text_id,
                text=text,
                kind=str(item.get("kind", "listing")),
                content_key=content_key,
                input_index=index,
            )
        )

    if order == "reverse":
        records.reverse()
    elif order == "shuffle":
        random.Random(seed).shuffle(records)
    elif order not in {"sorted", "input"}:
        raise ValueError(f"未知输入次序：{order}")

    # Processing and all outputs are independent of physical input order.
    records.sort(key=lambda item: (item.text_id, item.input_index))
    return tuple(records)


def load_bundle(
    base_dir: Path,
    *,
    texts_path: Path | None = None,
    annotations_path: Path | None = None,
    order: str = "sorted",
    seed: int = 0,
) -> DataBundle:
    config_path = base_dir / "data" / "config.json"
    config = read_json(config_path)
    configured_paths = config.get("paths", {})

    def resolve(value: str) -> Path:
        candidate = Path(value)
        return candidate if candidate.is_absolute() else base_dir / candidate

    dictionary_path = resolve(configured_paths["dictionary"])
    entity_types_path = resolve(configured_paths["entity_types"])
    relation_patterns_path = resolve(configured_paths["relation_patterns"])
    resolved_texts_path = texts_path or resolve(configured_paths["texts"])
    resolved_annotations_path = annotations_path or resolve(
        configured_paths.get("annotations", "data/annotations.json")
    )

    annotations = (
        read_json(resolved_annotations_path)
        if resolved_annotations_path.exists()
        else None
    )
    return DataBundle(
        base_dir=base_dir,
        config=config,
        dictionary=read_json(dictionary_path),
        entity_types=read_json(entity_types_path),
        relation_patterns=read_json(relation_patterns_path),
        texts=load_text_records(resolved_texts_path, order=order, seed=seed),
        annotations=annotations,
    )
