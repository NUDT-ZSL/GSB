from __future__ import annotations

from pathlib import Path
from typing import Any

from .loader import load_structured_file
from .util import sha256_json


def load_external_examples(contract_dir: Path) -> dict[str, list[dict[str, Any]]]:
    root = contract_dir.resolve()
    files = sorted(
        [
            path
            for path in root.rglob("*")
            if path.is_file()
            and path.suffix.lower() in {".yaml", ".yml", ".json"}
            and (
                "example" in path.name.lower()
                or "sample" in path.name.lower()
            )
        ],
        key=lambda path: path.relative_to(root).as_posix(),
    )
    by_consumer: dict[str, list[dict[str, Any]]] = {}
    for path in files:
        try:
            document = load_structured_file(path)
        except Exception:
            continue
        raw_examples: Any
        if isinstance(document, dict):
            raw_examples = document.get(
                "examples",
                document.get("samples", document.get("cases")),
            )
        elif isinstance(document, list):
            raw_examples = document
        else:
            raw_examples = None
        if isinstance(raw_examples, dict):
            raw_examples = [
                dict(value, name=value.get("name", name))
                if isinstance(value, dict)
                else {"name": name, "value": value}
                for name, value in sorted(raw_examples.items(), key=lambda item: str(item[0]))
            ]
        if not isinstance(raw_examples, list):
            continue
        for index, raw_example in enumerate(raw_examples):
            if not isinstance(raw_example, dict):
                continue
            example = dict(raw_example)
            consumer_id = str(
                example.get(
                    "consumer",
                    example.get("consumer_id", document.get("consumer", "")
                    if isinstance(document, dict)
                    else ""),
                )
            )
            if not consumer_id:
                continue
            example.setdefault(
                "name",
                f"{path.stem}-{index + 1}",
            )
            example["_source_file"] = path.relative_to(root).as_posix()
            by_consumer.setdefault(consumer_id, []).append(example)
    for values in by_consumer.values():
        values.sort(key=lambda item: str(item.get("name", "")))
    return by_consumer


def examples_digest(examples: dict[str, list[dict[str, Any]]]) -> str:
    public = {
        consumer: [
            {key: value for key, value in example.items() if not key.startswith("_")}
            for example in values
        ]
        for consumer, values in sorted(examples.items())
    }
    return sha256_json(public)
