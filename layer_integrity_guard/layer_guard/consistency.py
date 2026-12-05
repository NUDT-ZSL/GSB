from __future__ import annotations

from pathlib import Path
from typing import Any

from .utils import canonicalize_for_compare, diff_values, load_json


def _terminal_map(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    if "terminal_reports" in report:
        return {item["terminal_id"]: item for item in report["terminal_reports"]}
    if "terminal_id" in report:
        return {report["terminal_id"]: report}
    return {}


def _stable_layer_view(terminal: dict[str, Any]) -> list[dict[str, Any]]:
    verification = terminal.get("verification") or {}
    return [
        {
            "position": item["position"],
            "layer_id": item["layer_id"],
            "status": item["status"],
            "failure_type": item.get("failure_type"),
            "blocked_by_dependency": item.get("blocked_by_dependency"),
            "root_cause_layer_id": item.get("root_cause_layer_id"),
            "diagnosis_id": item.get("diagnosis_id"),
        }
        for item in verification.get("sequence", [])
    ]


def compare_reports(report_a: dict[str, Any], report_b: dict[str, Any]) -> dict[str, Any]:
    canonical_a = canonicalize_for_compare(report_a)
    canonical_b = canonicalize_for_compare(report_b)
    full_differences = diff_values(canonical_a, canonical_b)

    terminals_a = _terminal_map(report_a)
    terminals_b = _terminal_map(report_b)
    terminal_ids = sorted(set(terminals_a) | set(terminals_b))
    required_checks: dict[str, Any] = {}

    section_specs = {
        "layer_results": lambda terminal: _stable_layer_view(terminal),
        "first_failure": lambda terminal: (terminal.get("verification") or {}).get("first_failure"),
        "rollback_candidate": lambda terminal: {
            "status": (terminal.get("rollback") or {}).get("status"),
            "reason_code": (terminal.get("rollback") or {}).get("reason_code"),
            "candidate": (terminal.get("rollback") or {}).get("candidate"),
        },
        "admission_verdict": lambda terminal: {
            "verdict": (terminal.get("admission") or {}).get("verdict"),
            "verdict_code": (terminal.get("admission") or {}).get("verdict_code"),
            "basis_failure_types": (terminal.get("admission") or {}).get("basis_failure_types"),
            "recommended_version": (terminal.get("admission") or {}).get("recommended_version"),
        },
    }

    required_differences: list[dict[str, Any]] = []
    for section_name, extractor in section_specs.items():
        section_result: dict[str, Any] = {}
        for terminal_id in terminal_ids:
            left = terminals_a.get(terminal_id, {})
            right = terminals_b.get(terminal_id, {})
            left_value = canonicalize_for_compare(extractor(left)) if left else None
            right_value = canonicalize_for_compare(extractor(right)) if right else None
            differences = diff_values(left_value, right_value, f"terminals.{terminal_id}.{section_name}")
            section_result[terminal_id] = {
                "match": not differences,
                "difference_count": len(differences),
                "differences": differences,
            }
            required_differences.extend(differences)
        required_checks[section_name] = {
            "match": all(item["match"] for item in section_result.values()),
            "terminals": section_result,
        }

    return {
        "consistent": not required_differences,
        "required_checks": required_checks,
        "required_difference_count": len(required_differences),
        "full_business_difference_count": len(full_differences),
        "differences": required_differences,
        "full_canonical_differences": full_differences,
        "ignored_volatile_fields": sorted(
            {
                "generated_at",
                "report_id",
                "elapsed_ms",
                "check_elapsed_ms",
                "wall_elapsed_ms",
                "verification_elapsed_ms",
                "layer_check_time_sum_ms",
            }
        ),
    }


def compare_report_files(path_a: str | Path, path_b: str | Path) -> dict[str, Any]:
    return compare_reports(load_json(path_a), load_json(path_b))
