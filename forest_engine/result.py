"""Execution result container and JSON-safe views."""

from __future__ import annotations

import json
from typing import Any, Dict, List


def make_group_label(group_by: List[str], group_key: List[Any]) -> str:
    if not group_by:
        return "(global)"
    parts = []
    for name, value in zip(group_by, group_key):
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
        parts.append(f"{name}={encoded}")
    return "|".join(parts)


def canonical_key(group_key: List[Any]) -> str:
    return json.dumps(group_key, ensure_ascii=False, sort_keys=True, default=str)


class ExecutionResult:
    def __init__(
        self,
        *,
        path: str,
        payload: Dict[str, Any],
        batch_traces: List[List[Dict[str, Any]]],
        batch_counts: List[Dict[str, int]],
        row_groups: List[Dict[int, List[Any]]],
    ):
        self.path = path
        self.payload = payload
        self.batch_traces = batch_traces
        self.batch_counts = batch_counts
        self.row_groups = row_groups

    def to_dict(self) -> Dict[str, Any]:
        return self.payload

    def write_json(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(self.payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
