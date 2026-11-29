"""Audit orchestration: calibration, full and incremental inference paths."""

from __future__ import annotations

from typing import Any

from .attribution import build_attributions
from .calibration import build_calibration_plans
from .diagnostics import diagnostic
from .incremental import (
    baseline_assignments,
    build_incremental_report,
    compare_result_maps,
    full_assignments,
    incremental_assignments,
)
from .inference import infer_with_plan
from .summary import build_accuracy_summary


def _full_request_results(
    requests: list[dict[str, Any]],
    assignments: dict[str, str | None],
    model: dict[str, Any],
    plans: dict[str, dict[str, Any]],
    invalid_plans: dict[str, dict[str, Any]],
    tolerance_levels: dict[str, Any],
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    results: dict[str, dict[str, Any]] = {}
    diagnostics = []
    for request in sorted(requests, key=lambda item: item["request_id"]):
        set_id = assignments.get(request["request_id"])
        plan = plans.get(set_id) if set_id is not None else None
        invalid = invalid_plans.get(set_id) if set_id is not None else None
        result, request_diagnostics = infer_with_plan(
            request,
            model,
            plan,
            invalid,
            tolerance_levels,
        )
        results[request["request_id"]] = result
        diagnostics.extend(request_diagnostics)
    return results, diagnostics


def _harmonize_diagnostic(item: dict[str, Any]) -> dict[str, Any]:
    return diagnostic(
        item["code"],
        item["phase"],
        item["message"],
        severity=item.get("severity", "error"),
        request_id=item.get("request_id"),
        section_id=item.get("section_id"),
        layer=item.get("layer"),
        field=item.get("field"),
        action=item.get("action", "recorded"),
        details={
            **item.get("details", {}),
            **(
                {"source_version": item["source_version"]}
                if item.get("source_version") is not None
                else {}
            ),
        },
    )


def run_audit(
    dataset: dict[str, Any],
    normalized_output: dict[str, Any],
    normalization_diagnostics: list[dict[str, Any]],
) -> dict[str, Any]:
    model = normalized_output["model"]
    requests = dataset["requests"]
    calibration_sets = dataset["calibration_sets"]
    events = dataset["events"]
    tolerance_levels = model["tolerance_levels"]
    plans, invalid_plans, calibration_diagnostics = build_calibration_plans(
        calibration_sets, model
    )

    full_assignments_by_request = full_assignments(
        requests, calibration_sets, events
    )
    full_results_by_id, full_request_diagnostics = _full_request_results(
        requests,
        full_assignments_by_request,
        model,
        plans,
        invalid_plans,
        tolerance_levels,
    )
    request_results = sorted(
        full_results_by_id.values(), key=lambda item: item["request_id"]
    )

    baseline_assign = baseline_assignments(requests, calibration_sets)
    incremental_results_by_id, _ = _full_request_results(
        requests,
        baseline_assign,
        model,
        plans,
        invalid_plans,
        tolerance_levels,
    )
    incremental_assign, event_runs, recomputed = incremental_assignments(
        requests, calibration_sets, events
    )
    request_by_id = {request["request_id"]: request for request in requests}
    for event_run in event_runs:
        new_set_id = event_run["calibration_set_id"]
        for request_id in event_run["affected_request_ids"]:
            incremental_assign[request_id] = new_set_id
            request = request_by_id[request_id]
            plan = plans.get(new_set_id)
            invalid = invalid_plans.get(new_set_id)
            result, _ = infer_with_plan(
                request,
                model,
                plan,
                invalid,
                tolerance_levels,
            )
            incremental_results_by_id[request_id] = result
        event_run["comparison_at_event"] = compare_result_maps(
            incremental_results_by_id,
            full_results_by_id,
            event_run["affected_request_ids"],
        )

    incremental_report = build_incremental_report(
        requests,
        events,
        event_runs,
        incremental_results_by_id,
        full_results_by_id,
        recomputed,
    )
    assignment_differences = []
    for request in sorted(requests, key=lambda item: item["request_id"]):
        request_id = request["request_id"]
        if incremental_assign.get(request_id) != full_assignments_by_request.get(
            request_id
        ):
            assignment_differences.append(
                {
                    "request_id": request_id,
                    "incremental_calibration_set_id": incremental_assign.get(
                        request_id
                    ),
                    "full_calibration_set_id": full_assignments_by_request.get(
                        request_id
                    ),
                }
            )
    incremental_report["assignment_comparison"] = {
        "consistent": not assignment_differences,
        "difference_count": len(assignment_differences),
        "first_difference": (
            assignment_differences[0] if assignment_differences else None
        ),
    }

    attributions = build_attributions(request_results)
    accuracy_summary = build_accuracy_summary(request_results, tolerance_levels)
    failed_requests = [
        result
        for result in request_results
        if result["status"] == "ok" and not result["tolerance_met"]
    ]
    skipped_requests = [
        result for result in request_results if result["status"] != "ok"
    ]

    all_diagnostics = []
    all_diagnostics.extend(
        _harmonize_diagnostic(item) for item in normalization_diagnostics
    )
    all_diagnostics.extend(calibration_diagnostics)
    all_diagnostics.extend(full_request_diagnostics)

    calibration_plan_list = [
        plans[set_id] for set_id in sorted(plans)
    ]
    invalid_plan_list = [
        {
            "calibration_set_id": set_id,
            **invalid_plans[set_id],
        }
        for set_id in sorted(invalid_plans)
    ]
    return {
        "request_results": request_results,
        "failed_requests": failed_requests,
        "skipped_requests": skipped_requests,
        "attributions": attributions,
        "accuracy_summary": accuracy_summary,
        "incremental_report": incremental_report,
        "diagnostics": all_diagnostics,
        "calibration_plans": calibration_plan_list,
        "invalid_calibration_plans": invalid_plan_list,
        "plans_by_id": plans,
        "invalid_plans_by_id": invalid_plans,
        "full_results_by_id": full_results_by_id,
        "incremental_results_by_id": incremental_results_by_id,
        "full_assignments": full_assignments_by_request,
        "incremental_assignments": incremental_assign,
    }

