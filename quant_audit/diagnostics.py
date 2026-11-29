"""Shared diagnostic record construction and collection helpers."""

from __future__ import annotations

from typing import Any


def diagnostic(
    code: str,
    phase: str,
    message: str,
    *,
    severity: str = "error",
    request_id: str | None = None,
    section_id: str | None = None,
    layer: str | None = None,
    field: str | None = None,
    action: str = "recorded",
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "phase": phase,
        "code": code,
        "severity": severity,
        "message": message,
        "request_id": request_id,
        "section_id": section_id,
        "layer": layer,
        "field": field,
        "action": action,
        "details": details or {},
    }


def assign_diagnostic_ids(
    diagnostics: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    ordered = sorted(
        diagnostics,
        key=lambda item: (
            item.get("phase", ""),
            item.get("request_id") or "",
            item.get("section_id") or "",
            item.get("layer") or "",
            item.get("code", ""),
            item.get("message", ""),
        ),
    )
    result = []
    for index, item in enumerate(ordered, start=1):
        record = {"diagnostic_id": f"DIAG-{index:04d}", **item}
        result.append(record)
    return result


def summarize_diagnostics(
    diagnostics: list[dict[str, Any]]
) -> dict[str, Any]:
    by_phase: dict[str, int] = {}
    by_code: dict[str, int] = {}
    by_action: dict[str, int] = {}
    for item in diagnostics:
        by_phase[item["phase"]] = by_phase.get(item["phase"], 0) + 1
        by_code[item["code"]] = by_code.get(item["code"], 0) + 1
        by_action[item["action"]] = by_action.get(item["action"], 0) + 1
    return {
        "total": len(diagnostics),
        "by_phase": dict(sorted(by_phase.items())),
        "by_code": dict(sorted(by_code.items())),
        "by_action": dict(sorted(action_count for action_count in by_action.items())),
    }

