from __future__ import annotations

from typing import Any


def compare_evidence(
    base: dict[str, Any],
    target: dict[str, Any],
) -> dict[str, Any]:
    base_items = _affected_items(base)
    target_items = _affected_items(target)
    base_blocks = {_block_key(item): item for item in base_items if _is_block(item)}
    target_blocks = {_block_key(item): item for item in target_items if _is_block(item)}

    added_blocks = [
        target_blocks[key] for key in sorted(set(target_blocks) - set(base_blocks))
    ]
    removed_blocks = [
        base_blocks[key] for key in sorted(set(base_blocks) - set(target_blocks))
    ]
    base_consumers = _consumer_names(base.get("affected_consumers", []))
    target_consumers = _consumer_names(target.get("affected_consumers", []))
    changed: dict[str, Any] = {}
    for consumer in sorted(base_consumers | target_consumers):
        before = _consumer_items(base_items, consumer)
        after = _consumer_items(target_items, consumer)
        before_keys = {_item_key(item) for item in before}
        after_keys = {_item_key(item) for item in after}
        if before_keys == after_keys:
            continue
        changed[consumer] = {
            "added": [
                item for item in after if _item_key(item) in after_keys - before_keys
            ],
            "removed": [
                item for item in before if _item_key(item) in before_keys - after_keys
            ],
        }
    return {
        "added_blocks": added_blocks,
        "affected_consumers": {
            "added": sorted(target_consumers - base_consumers),
            "changed": changed,
            "removed": sorted(base_consumers - target_consumers),
        },
        "base": {
            "ci_commit": base.get("ci_commit"),
            "conclusion": base.get("gate", {}).get("conclusion"),
            "source": base.get("_evidence_source"),
        },
        "removed_blocks": removed_blocks,
        "target": {
            "ci_commit": target.get("ci_commit"),
            "conclusion": target.get("gate", {}).get("conclusion"),
            "source": target.get("_evidence_source"),
        },
    }


def _affected_items(evidence: dict[str, Any]) -> list[dict[str, Any]]:
    items = evidence.get("affected_items", [])
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


def _block_key(item: dict[str, Any]) -> str:
    return "|".join(
        [
            str(item.get("consumer", "")),
            str(item.get("operation", "")),
            str(item.get("location", "")),
            str(item.get("field_path", "")),
            str(item.get("compatibility_level", "")),
            str(item.get("reason_code", "")),
        ]
    )


def _is_block(item: dict[str, Any]) -> bool:
    return str(item.get("decision", "")) == "block"


def _item_key(item: dict[str, Any]) -> str:
    return "|".join(
        [
            str(item.get("consumer", "")),
            str(item.get("operation", "")),
            str(item.get("location", "")),
            str(item.get("field_path", "")),
            str(item.get("compatibility_level", "")),
            str(item.get("decision", "")),
            str(item.get("reason_code", "")),
        ]
    )


def _consumer_items(
    items: list[dict[str, Any]],
    consumer: str,
) -> list[dict[str, Any]]:
    return [item for item in items if item.get("consumer") == consumer]


def _consumer_names(raw: Any) -> set[str]:
    if isinstance(raw, dict):
        return {str(key) for key in raw}
    if isinstance(raw, list):
        return {
            str(item.get("consumer"))
            for item in raw
            if isinstance(item, dict) and item.get("consumer")
        }
    return set()
