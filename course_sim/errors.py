"""Error types shared by the course simulator."""

from __future__ import annotations

from typing import Iterable, Mapping


class SchemaError(ValueError):
    """A project file did not satisfy the course simulator schema.

    ``issues`` always contains at least one ``{"path": ..., "message": ...}``
    item so a caller can point directly at the offending field.
    """

    code = "E_SCHEMA"

    def __init__(self, issues: Iterable[Mapping[str, str]]):
        normalized = [
            {"path": str(item.get("path", "$")), "message": str(item.get("message", ""))}
            for item in issues
        ]
        if not normalized:
            normalized = [{"path": "$", "message": "invalid project"}]
        self.issues = normalized
        self.paths = [item["path"] for item in normalized]
        self.path = self.paths[0]
        summary = "; ".join(f"{item['path']}: {item['message']}" for item in normalized)
        super().__init__(f"{self.code}: {summary}")

    def to_dict(self) -> dict:
        return {
            "ok": False,
            "code": self.code,
            "message": "课程工程包不符合 schema",
            "issues": self.issues,
            "paths": self.paths,
        }
