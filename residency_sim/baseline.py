"""Independent per-request full-reload baseline and comparison reporting."""

from __future__ import annotations

from typing import Any, Iterable

from .catalog import Catalog
from .request_model import Request
from .summary import build_output_summary


def _baseline_rank_versions(
    catalog: Catalog, domain: str, deadline_level: int
) -> list[str]:
    """A deliberately separate implementation of the documented selection rule."""

    candidates = []
    for model in catalog.versions.values():
        if domain not in model.domains:
            continue
        priority = model.deadline_priority.get(deadline_level, 10**9)
        candidates.append((priority, model.preference_rank, model.version))
    candidates.sort()
    return [version for _, _, version in candidates]


def baseline_for_request(catalog: Catalog, request: Request) -> dict[str, Any]:
    ranked = _baseline_rank_versions(
        catalog, request.domain, request.deadline_level
    )
    if not ranked:
        return {
            "request_id": request.request_id,
            "selected_version": None,
            "candidate_versions": [],
            "output_summary": None,
            "full_reload_groups": [],
        }
    selected_version = ranked[0]
    model = catalog.versions[selected_version]
    output_summary = build_output_summary(
        request, selected_version, model.groups
    )
    return {
        "request_id": request.request_id,
        "selected_version": selected_version,
        "candidate_versions": ranked,
        "output_summary": output_summary,
        "full_reload_groups": list(model.groups),
        "full_reload_parameter_bytes": sum(
            catalog.groups[group_id].parameter_bytes
            for group_id in model.groups
        ),
        "full_reload_activation_bytes": catalog.activation_bytes(
            selected_version, request.input_length
        ),
    }


def build_baseline(
    catalog: Catalog, requests: Iterable[Request]
) -> dict[str, dict[str, Any]]:
    return {
        request.request_id: baseline_for_request(catalog, request)
        for request in requests
    }


def compare_execution_to_baseline(
    catalog: Catalog,
    baseline: dict[str, dict[str, Any]],
    execution_records: Iterable[dict[str, Any]],
) -> dict[str, Any]:
    comparisons: list[dict[str, Any]] = []
    first_mismatch: dict[str, Any] | None = None
    mismatched_ids: list[str] = []

    for execution in execution_records:
        request_id = execution["request_id"]
        expected = baseline[request_id]
        actual_summary = execution["output_summary"]
        actual_version = execution["selected_version"]
        expected_summary = expected["output_summary"]
        version_match = actual_version == expected["selected_version"]
        summary_match = actual_summary == expected_summary
        matched = version_match and summary_match
        comparison = {
            "request_id": request_id,
            "execution_time": execution["time"],
            "execution_event_seq": execution["event_seq"],
            "match": matched,
            "version_match": version_match,
            "summary_match": summary_match,
            "actual": {
                "selected_version": actual_version,
                "output_summary": actual_summary,
            },
            "baseline": {
                "selected_version": expected["selected_version"],
                "output_summary": expected_summary,
            },
        }
        comparisons.append(comparison)
        if not matched:
            mismatched_ids.append(request_id)
            if first_mismatch is None:
                first_mismatch = {
                    "request_id": request_id,
                    "actual": comparison["actual"],
                    "baseline": comparison["baseline"],
                    "version_match": version_match,
                    "summary_match": summary_match,
                }

    return {
        "checked_request_count": len(comparisons),
        "all_match": not mismatched_ids,
        "mismatched_request_ids": mismatched_ids,
        "first_mismatch": first_mismatch,
        "comparisons": comparisons,
    }
