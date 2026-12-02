"""Validation issue collection and deterministic JSONL loading."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable


@dataclass
class IssueCollector:
    issues: list[dict[str, Any]] = field(default_factory=list)

    def add(
        self,
        error_code: str,
        detail: str,
        *,
        source_file: str,
        source_locator: str,
        source_line: int | None = None,
        severity: str = "error",
        record_id: str = "",
        entity_type: str = "",
        field: str = "",
        related_record: str = "",
        handled: bool = True,
    ) -> dict[str, Any]:
        issue = {
            "issue_id": f"ISS-{len(self.issues) + 1:05d}",
            "severity": severity,
            "error_code": error_code,
            "source_file": source_file,
            "source_locator": source_locator,
            "source_line": source_line,
            "record_id": record_id,
            "entity_type": entity_type,
            "field": field,
            "detail": detail,
            "related_record": related_record,
            "handled": 1 if handled else 0,
        }
        self.issues.append(issue)
        return issue

    def extend(self, issues: Iterable[dict[str, Any]]) -> None:
        for issue in issues:
            copied = dict(issue)
            copied["issue_id"] = f"ISS-{len(self.issues) + 1:05d}"
            self.issues.append(copied)

    def codes_for(self, *, source_file: str, record_id: str) -> list[str]:
        return sorted(
            {
                issue["error_code"]
                for issue in self.issues
                if issue["source_file"] == source_file
                and issue["record_id"] == record_id
            }
        )


@dataclass
class JsonlInput:
    path: Path
    rows: list[dict[str, Any]] = field(default_factory=list)
    malformed: list[dict[str, Any]] = field(default_factory=list)


def read_jsonl(
    path: str | Path,
    collector: IssueCollector,
    *,
    expected_kind: str,
) -> JsonlInput:
    """Read JSONL while retaining valid rows after malformed lines."""
    result = JsonlInput(Path(path))
    with open(path, "r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            text = line.strip()
            if not text:
                continue
            try:
                value = json.loads(text)
            except json.JSONDecodeError as exc:
                result.malformed.append(
                    {
                        "line": line_number,
                        "error": str(exc),
                    }
                )
                collector.add(
                    "E_BAD_JSON",
                    f"{expected_kind} line is not valid JSON: {exc.msg}",
                    source_file=Path(path).name,
                    source_locator=f"line:{line_number}",
                    source_line=line_number,
                    severity="error",
                    entity_type=expected_kind,
                    handled=True,
                )
                continue
            if not isinstance(value, dict):
                result.malformed.append(
                    {
                        "line": line_number,
                        "error": "row is not a JSON object",
                    }
                )
                collector.add(
                    "E_BAD_JSON",
                    f"{expected_kind} line must contain a JSON object",
                    source_file=Path(path).name,
                    source_locator=f"line:{line_number}",
                    source_line=line_number,
                    severity="error",
                    entity_type=expected_kind,
                    handled=True,
                )
                continue
            result.rows.append({"__line__": line_number, "__value__": value})
    return result


def locator(line: int, key: str | None = None) -> str:
    if key:
        return f"line:{line}#{key}"
    return f"line:{line}"


def required_missing(
    row: dict[str, Any],
    required_fields: Iterable[str],
) -> list[str]:
    return [
        field
        for field in required_fields
        if field not in row or row[field] is None or row[field] == ""
    ]
