from __future__ import annotations

from typing import Any

from .io_utils import canonical_fingerprint


def snapshot_record_map(snapshot: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    if not snapshot:
        return {}
    records = snapshot.get("records", [])
    return {
        str(record["record_id"]): record
        for record in records
        if isinstance(record, dict) and "record_id" in record
    }


def changed_paths(old: Any, new: Any, path: str = "") -> list[str]:
    current_path = path or "$"
    if type(old) is not type(new):
        return [current_path]
    if isinstance(old, dict):
        paths: list[str] = []
        for key in sorted(set(old) | set(new), key=str):
            child_path = f"{current_path}.{key}"
            if key not in old or key not in new:
                paths.append(child_path)
            else:
                paths.extend(changed_paths(old[key], new[key], child_path))
        return paths
    if isinstance(old, list):
        if len(old) != len(new) or canonical_fingerprint(old) != canonical_fingerprint(new):
            return [current_path]
        return []
    if old != new:
        return [current_path]
    return []


def build_snapshot_diff(
    previous: dict[str, Any] | None,
    current: dict[str, Any],
) -> dict[str, Any]:
    old_map = snapshot_record_map(previous)
    new_map = snapshot_record_map(current)
    added_ids = sorted(set(new_map) - set(old_map))
    removed_ids = sorted(set(old_map) - set(new_map))
    common_ids = sorted(set(old_map) & set(new_map))

    added = [new_map[record_id] for record_id in added_ids]
    removed = [old_map[record_id] for record_id in removed_ids]
    overwritten: list[dict[str, Any]] = []
    unchanged_count = 0
    for record_id in common_ids:
        old_record = old_map[record_id]
        new_record = new_map[record_id]
        if canonical_fingerprint(old_record) == canonical_fingerprint(new_record):
            unchanged_count += 1
            continue
        overwritten.append(
            {
                "record_id": record_id,
                "record_type": new_record.get("record_type") or old_record.get("record_type"),
                "changed_paths": changed_paths(old_record, new_record),
                "previous_record": old_record,
                "current_record": new_record,
            }
        )

    old_format = previous.get("snapshot_format_version") if previous else None
    new_format = current.get("snapshot_format_version")
    return {
        "schema_version": 1,
        "previous_snapshot_revision": previous.get("snapshot_revision") if previous else None,
        "current_snapshot_revision": current.get("snapshot_revision"),
        "snapshot_format_version_changed": old_format != new_format,
        "previous_snapshot_format_version": old_format,
        "current_snapshot_format_version": new_format,
        "summary": {
            "added_record_count": len(added),
            "overwritten_record_count": len(overwritten),
            "removed_record_count": len(removed),
            "unchanged_record_count": unchanged_count,
        },
        "added_records": added,
        "overwritten_records": overwritten,
        "removed_records": removed,
    }
