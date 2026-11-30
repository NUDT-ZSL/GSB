"""Finding construction and deterministic ordering."""

from __future__ import annotations

from typing import Any, Iterable

from .constants import STAGE_ORDER, error_code


def make_finding(
    code: str,
    stage: str,
    field: str,
    expected: Any = None,
    actual: Any = None,
    detail: str = "",
    dependency: dict[str, Any] | None = None,
) -> dict[str, Any]:
    finding: dict[str, Any] = {
        "code": code,
        "stage": stage,
        "error_code": error_code(code),
        "field": field,
        "expected": expected,
        "actual": actual,
        "detail": detail,
    }
    if dependency is not None:
        finding["dependency"] = {
            "name": dependency.get("name", ""),
            "version": dependency.get("version", ""),
            "license": dependency.get("license", ""),
        }
        if dependency.get("allowlist_clause") is not None:
            finding["dependency"]["allowlist_clause"] = dependency.get(
                "allowlist_clause"
            )
        if dependency.get("reason") is not None:
            finding["dependency"]["reason"] = dependency.get("reason")
    return finding


def finding_sort_key(finding: dict[str, Any]) -> tuple:
    stage = finding.get("stage", "")
    try:
        stage_index = STAGE_ORDER.index(stage)
    except ValueError:
        stage_index = len(STAGE_ORDER)
    dependency = finding.get("dependency") or {}
    return (
        stage_index,
        finding.get("code", ""),
        finding.get("field", ""),
        str(dependency.get("name", "")),
        str(dependency.get("version", "")),
        finding.get("detail", ""),
    )


def sort_findings(findings: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(findings, key=finding_sort_key)
