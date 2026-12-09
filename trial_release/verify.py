from __future__ import annotations

import math
from typing import Any

from .config import (
    GRADIENT_MAX_ABS_LIMIT,
    OUTPUT_MAX_ABS_LIMIT,
    WEIGHTED_REL_ERROR_LIMIT,
)


def _finite(value: Any) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def _index_ledger(ledger: list[dict[str, Any]]) -> dict[tuple[str, int], list[dict[str, Any]]]:
    indexed: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for row in ledger:
        window_id = int(row.get("window_id", -1))
        record_type = str(row.get("record_type", ""))
        indexed.setdefault((record_type, window_id), []).append(row)
    return indexed


def audit_processed_step_ids(
    resolved: dict[str, Any],
    processed_ids: list[str],
) -> dict[str, Any]:
    admitted_ids = [step["step_id"] for step in resolved["admitted"]]
    admitted_set = set(admitted_ids)
    canceled_set = set(resolved.get("excluded_step_ids", []))
    counts: dict[str, int] = {}
    for step_id in processed_ids:
        counts[step_id] = counts.get(step_id, 0) + 1
    duplicates = sorted(step_id for step_id, count in counts.items() if count > 1)
    missing = [step_id for step_id in admitted_ids if counts.get(step_id, 0) == 0]
    canceled_included = sorted(step_id for step_id in processed_ids if step_id in canceled_set)
    unknown = sorted(step_id for step_id in processed_ids if step_id not in admitted_set and step_id not in canceled_set)
    affected_experiments: dict[str, dict[str, Any]] = {}
    attribution_by_step = {row["step_id"]: row for row in resolved["attribution"] if row.get("step_id")}
    for step_id in duplicates + canceled_included + unknown + missing:
        step = next((item for item in resolved["admitted"] if item["step_id"] == step_id), None)
        experiment_id = (step or {}).get("experiment_id") or attribution_by_step.get(step_id, {}).get("experiment_id") or "UNKNOWN"
        bucket = affected_experiments.setdefault(
            experiment_id,
            {"duplicate_step_ids": [], "canceled_step_ids": [], "missing_step_ids": [], "unknown_step_ids": []},
        )
        if step_id in duplicates:
            bucket["duplicate_step_ids"].append(step_id)
        if step_id in canceled_included:
            bucket["canceled_step_ids"].append(step_id)
        if step_id in missing:
            bucket["missing_step_ids"].append(step_id)
        if step_id in unknown:
            bucket["unknown_step_ids"].append(step_id)
    root_causes: list[dict[str, Any]] = []
    for experiment_id, bucket in sorted(affected_experiments.items()):
        for step_id in bucket["canceled_step_ids"]:
            row = attribution_by_step.get(step_id, {})
            root_causes.append(
                {
                    "experiment_id": experiment_id,
                    "step_id": step_id,
                    "fault_class": "canceled_step_misincluded",
                    "cancel_event_id": row.get("cancel_event_id"),
                    "evidence_event_id": row.get("event_id"),
                }
            )
        for step_id in bucket["duplicate_step_ids"]:
            quota_rows = [row for row in resolved["quota_ledger"] if row.get("step_id") == step_id]
            retransmit = any(row.get("retransmission_of") for row in quota_rows)
            root_causes.append(
                {
                    "experiment_id": experiment_id,
                    "step_id": step_id,
                    "fault_class": "post_cancel_retransmit_duplicate" if retransmit else "duplicate_delivery",
                    "quota_tokens": [row.get("quota_token") for row in quota_rows],
                    "cancel_event_id": next((row.get("cancel_event_id") for row in quota_rows if row.get("cancel_event_id")), None),
                }
            )
    return {
        "passed": not (duplicates or missing or canceled_included or unknown),
        "processed_count": len(processed_ids),
        "admitted_count": len(admitted_ids),
        "duplicate_step_ids": duplicates,
        "missing_step_ids": missing,
        "canceled_included_step_ids": canceled_included,
        "unknown_step_ids": unknown,
        "affected_experiments": affected_experiments,
        "root_causes": root_causes,
    }


def compare_stream_identity(ref: dict[str, Any], par: dict[str, Any]) -> dict[str, Any]:
    ref_outputs = sorted(ref["step_outputs"], key=lambda row: row["processing_seq"])
    par_outputs = sorted(par["step_outputs"], key=lambda row: row["processing_seq"])
    ref_ids = [row["step_id"] for row in ref_outputs]
    par_ids = [row["step_id"] for row in par_outputs]

    processed_audit = audit_processed_step_ids(par["resolved"], par_ids)
    ref_audit = audit_processed_step_ids(ref["resolved"], ref_ids)
    attribution_equal = ref["resolved"]["attribution"] == par["resolved"]["attribution"]
    quota_equal = ref["resolved"]["quota_ledger"] == par["resolved"]["quota_ledger"]
    cross_read_errors: list[dict[str, Any]] = []
    attribution_index = {
        row.get("canonical_step_id"): row for row in par["resolved"]["attribution"] if row.get("canonical_step_id")
    }
    for row in par_outputs:
        evidence = attribution_index.get(row["step_id"])
        if evidence is None or evidence.get("canonical_event_id") != row["admission_event_id"]:
            cross_read_errors.append(
                {
                    "step_id": row["step_id"],
                    "expected_event_id": row["admission_event_id"],
                    "attribution_event_id": (evidence or {}).get("canonical_event_id"),
                }
            )

    return {
        "passed": bool(
            ref_ids == par_ids
            and processed_audit["passed"]
            and ref_audit["passed"]
            and attribution_equal
            and quota_equal
            and not cross_read_errors
        ),
        "reference_id_order": ref_ids,
        "parallel_id_order": par_ids,
        "id_order_equal": ref_ids == par_ids,
        "reference_audit": ref_audit,
        "parallel_audit": processed_audit,
        "attribution_table_equal": attribution_equal,
        "quota_ledger_equal": quota_equal,
        "cross_read_errors": cross_read_errors,
    }


def compare_step_outputs(ref: dict[str, Any], par: dict[str, Any]) -> dict[str, Any]:
    ref_by_key = {(row["processing_seq"], row["step_id"]): row for row in ref["step_outputs"]}
    par_by_key = {(row["processing_seq"], row["step_id"]): row for row in par["step_outputs"]}
    keys = sorted(set(ref_by_key) & set(par_by_key))
    max_logit_diff = 0.0
    max_probability_diff = 0.0
    max_judgment_diff = 0.0
    max_position_diff = 0.0
    nonfinite: list[str] = []
    tolerance_mismatches: list[dict[str, Any]] = []

    for key in keys:
        left = ref_by_key[key]
        right = par_by_key[key]
        for field in ("prediction_logit", "prediction_probability"):
            if not _finite(left[field]) or not _finite(right[field]):
                nonfinite.append(key[1])
        max_logit_diff = max(max_logit_diff, abs(float(left["prediction_logit"]) - float(right["prediction_logit"])))
        max_probability_diff = max(
            max_probability_diff,
            abs(float(left["prediction_probability"]) - float(right["prediction_probability"])),
        )
        if left.get("weighted_judgment") is not None and right.get("weighted_judgment") is not None:
            diff = abs(float(left["weighted_judgment"]) - float(right["weighted_judgment"]))
            max_judgment_diff = max(max_judgment_diff, diff)
            if diff > OUTPUT_MAX_ABS_LIMIT:
                tolerance_mismatches.append({"step_id": key[1], "field": "weighted_judgment", "diff": diff})
        left_positions = left.get("position_logits", [])
        right_positions = right.get("position_logits", [])
        for left_value, right_value in zip(left_positions, right_positions):
            max_position_diff = max(max_position_diff, abs(float(left_value) - float(right_value)))

    all_values_finite = not nonfinite and all(
        _finite(value)
        for row in par["step_outputs"]
        for value in [row["prediction_logit"], row["prediction_probability"]]
    )
    return {
        "compared_steps": len(keys),
        "max_prediction_logit_abs_diff": max_logit_diff,
        "max_prediction_probability_abs_diff": max_probability_diff,
        "max_weighted_judgment_abs_diff": max_judgment_diff,
        "max_position_logit_abs_diff": max_position_diff,
        "nonfinite_step_ids": sorted(set(nonfinite)),
        "all_outputs_finite": all_values_finite,
        "tolerance_mismatches": tolerance_mismatches[:20],
        "passed": bool(
            len(keys) == len(ref["step_outputs"]) == len(par["step_outputs"])
            and all_values_finite
            and max_logit_diff <= OUTPUT_MAX_ABS_LIMIT
            and max_judgment_diff <= OUTPUT_MAX_ABS_LIMIT
            and not tolerance_mismatches
        ),
        "limit": OUTPUT_MAX_ABS_LIMIT,
    }


def _weighted_stat_values(stats: dict[str, Any], section: str, name: str) -> dict[str, float | None]:
    if section == "overall":
        source = stats.get("overall", {})
    else:
        source = stats.get(section, {}).get(name, {})
    return {
        "weighted_judgment": source.get("weighted_judgment"),
        "weighted_label_truth": source.get("weighted_label_truth"),
        "weighted_accuracy": source.get("weighted_accuracy"),
    }


def compare_weighted_stats(ref: dict[str, Any], par: dict[str, Any]) -> dict[str, Any]:
    max_relative_error = 0.0
    field_errors: list[dict[str, Any]] = []
    experiment_diffs: dict[str, dict[str, float]] = {}

    def compare_section(section: str, name: str = "overall") -> None:
        nonlocal max_relative_error
        values_ref = _weighted_stat_values(ref["stats"], section, name)
        values_par = _weighted_stat_values(par["stats"], section, name)
        for field, left in values_ref.items():
            right = values_par.get(field)
            if left is None and right is None:
                continue
            if left is None or right is None:
                field_errors.append({"section": section, "name": name, "field": field, "ref": left, "par": right})
                max_relative_error = 1.0
                continue
            denominator = max(abs(float(left)), 1.0e-12)
            relative_error = abs(float(left) - float(right)) / denominator
            max_relative_error = max(max_relative_error, relative_error)
            if relative_error > WEIGHTED_REL_ERROR_LIMIT:
                field_errors.append(
                    {
                        "section": section,
                        "name": name,
                        "field": field,
                        "ref": left,
                        "par": right,
                        "relative_error": relative_error,
                    }
                )

    compare_section("overall")
    for experiment in sorted(set(ref["stats"].get("experiments", {})) | set(par["stats"].get("experiments", {}))):
        compare_section("experiments", experiment)
        left = ref["stats"]["experiments"].get(experiment, {}).get("weighted_judgment")
        right = par["stats"]["experiments"].get(experiment, {}).get("weighted_judgment")
        if left is not None and right is not None:
            experiment_diffs[experiment] = {
                "ref": float(left),
                "parallel": float(right),
                "abs_diff": abs(float(left) - float(right)),
                "relative_error": abs(float(left) - float(right)) / max(abs(float(left)), 1e-12),
            }
    for tag in sorted(set(ref["stats"].get("profile_segments", {})) | set(par["stats"].get("profile_segments", {}))):
        compare_section("profile_segments", tag)

    stress_segments = par["stats"].get("profile_segments", {})
    stress_present = all(tag in stress_segments for tag in ("short_fragment", "high_padding"))
    return {
        "max_relative_error": max_relative_error,
        "limit": WEIGHTED_REL_ERROR_LIMIT,
        "field_errors": field_errors[:50],
        "experiment_diffs": experiment_diffs,
        "stress_segments_present": stress_present,
        "stress_segment_stats": {
            tag: stress_segments.get(tag)
            for tag in ("short_fragment", "high_padding", "single_fragment", "all_padding")
            if tag in stress_segments
        },
        "passed": max_relative_error <= WEIGHTED_REL_ERROR_LIMIT and not field_errors,
    }


def compare_gradient_accounts(ref: dict[str, Any], par: dict[str, Any]) -> dict[str, Any]:
    ref_ledger = ref["gradient_ledger"]
    par_ledger = par["gradient_ledger"]
    ledger_records_equal = ref_ledger == par_ledger

    ref_windows = {item["window_id"]: item["gradients"] for item in ref.get("window_gradients", [])}
    par_windows = {item["window_id"]: item["gradients"] for item in par.get("window_gradients", [])}
    window_ids = sorted(set(ref_windows) | set(par_windows))
    max_abs_diff = 0.0
    first_violation: dict[str, Any] | None = None
    per_window: list[dict[str, Any]] = []

    par_summaries = {
        row["window_id"]: row
        for row in par_ledger
        if row.get("record_type") == "window_reduction_account"
    }
    par_paths = [row for row in par_ledger if row.get("record_type") == "path_consumption"]

    for window_id in window_ids:
        window_max = 0.0
        violating_parameter = None
        first_over_parameter = None
        ref_grad = ref_windows.get(window_id, {})
        par_grad = par_windows.get(window_id, {})
        for name in ref_grad:
            if name not in par_grad:
                window_max = float("inf")
                violating_parameter = name
                break
            diff = float((ref_grad[name] - par_grad[name]).abs().max().item())
            if diff > GRADIENT_MAX_ABS_LIMIT and first_over_parameter is None:
                first_over_parameter = name
            if diff > window_max:
                window_max = diff
                violating_parameter = name
        max_abs_diff = max(max_abs_diff, window_max)
        per_window.append(
            {
                "window_id": window_id,
                "max_abs_diff": window_max,
                "max_parameter": violating_parameter,
                "first_over_limit_parameter": first_over_parameter,
            }
        )
        if first_violation is None and window_max > GRADIENT_MAX_ABS_LIMIT:
            summary = par_summaries.get(window_id, {})
            first_microbatch = (summary.get("path_ids") or [""])[0]
            path = next((row for row in par_paths if row.get("microbatch_id") == first_microbatch), {})
            first_violation = {
                "window_id": window_id,
                "parameter": first_over_parameter or violating_parameter,
                "max_abs_diff": window_max,
                "limit": GRADIENT_MAX_ABS_LIMIT,
                "microbatch_id": first_microbatch,
                "worker_rank": path.get("worker_rank"),
                "process_id": f"worker-{path.get('worker_rank')}" if path.get("worker_rank") is not None else "coordinator",
                "step_id": (path.get("step_ids") or [None])[0],
                "path_step_ids": path.get("step_ids", []),
                "fault_event": None,
            }
            fault_events = par.get("fault", {}).get("events") or []
            matching_fault = next(
                (
                    event
                    for event in fault_events
                    if int(event.get("window_id", -1)) == window_id
                    and event.get("type") in {"duplicate_shared_gradient", "missing_shared_gradient"}
                ),
                None,
            )
            if matching_fault is not None:
                first_violation["fault_event"] = matching_fault
                first_violation["microbatch_id"] = matching_fault.get("microbatch_id", first_violation["microbatch_id"])
                first_violation["worker_rank"] = matching_fault.get("worker_rank", first_violation["worker_rank"])
                first_violation["process_id"] = (
                    f"worker-{matching_fault['worker_rank']}"
                    if matching_fault.get("worker_rank") is not None
                    else first_violation["process_id"]
                )
                first_violation["step_id"] = matching_fault.get("first_step_id", first_violation["step_id"])

    account_mismatches: list[dict[str, Any]] = []
    ref_summaries = {
        row["window_id"]: row
        for row in ref_ledger
        if row.get("record_type") == "window_reduction_account"
    }
    for window_id in sorted(set(ref_summaries) | set(par_summaries)):
        left = ref_summaries.get(window_id, {})
        right = par_summaries.get(window_id, {})
        for field in (
            "consumption_path_count",
            "reduction_count",
            "shared_reduction_count",
            "fold_add_count",
            "consumer_path_counts",
            "effective_step_count",
            "valid_position_count",
            "padding_position_count",
            "tail_microbatch_step_count",
            "partial_microbatch_tail",
            "partial_window_tail",
            "final_window",
            "gradient_digest",
        ):
            if left.get(field) != right.get(field):
                account_mismatches.append(
                    {"window_id": window_id, "field": field, "reference": left.get(field), "parallel": right.get(field)}
                )

    return {
        "window_count": len(window_ids),
        "max_abs_gradient_diff": max_abs_diff if math.isfinite(max_abs_diff) else None,
        "limit": GRADIENT_MAX_ABS_LIMIT,
        "per_window_max_abs_diff": per_window,
        "ledger_records_equal": ledger_records_equal,
        "account_mismatches": account_mismatches,
        "first_violation": first_violation,
        "passed": bool(
            max_abs_diff <= GRADIENT_MAX_ABS_LIMIT
            and ledger_records_equal
            and not account_mismatches
            and len(window_ids) == len(ref.get("window_gradients", []))
            == len(par.get("window_gradients", []))
        ),
    }


def compare_optimizer_commits(ref: dict[str, Any], par: dict[str, Any]) -> dict[str, Any]:
    ref_commits = ref["commit_ledger"]
    par_commits = par["commit_ledger"]
    ref_by_window: dict[int, list[dict[str, Any]]] = {}
    par_by_window: dict[int, list[dict[str, Any]]] = {}
    for row in ref_commits:
        ref_by_window.setdefault(int(row["window_id"]), []).append(row)
    for row in par_commits:
        par_by_window.setdefault(int(row["window_id"]), []).append(row)

    duplicate_windows = [window_id for window_id, rows in par_by_window.items() if len(rows) > 1]
    missing_windows = [window_id for window_id in ref_by_window if window_id not in par_by_window]
    extra_windows = [window_id for window_id in par_by_window if window_id not in ref_by_window]
    ref_versions = [row["param_version_after"] for row in ref_commits]
    par_versions = [row["param_version_after"] for row in par_commits if row.get("commit_kind", "normal") == "normal"]
    version_sequence_equal = ref_versions == par_versions
    accounting_fields = (
        "record_type",
        "commit_sequence",
        "commit_kind",
        "injected_fault",
        "window_id",
        "optimizer",
        "learning_rate",
        "param_version_before",
        "param_version_after",
        "param_version_sequence",
        "microbatch_count",
        "effective_step_count",
        "tail_microbatch_step_count",
        "partial_microbatch_tail",
        "final_window",
        "reduction_account_id",
        "parameter_digest_before",
        "parameter_digest_after",
    )

    def accounting_row(row: dict[str, Any]) -> dict[str, Any]:
        return {field: row.get(field) for field in accounting_fields}

    par_normal_commits = [row for row in par_commits if row.get("commit_kind", "normal") == "normal" and not row.get("injected_fault")]
    ledger_equal = [accounting_row(row) for row in ref_commits] == [accounting_row(row) for row in par_normal_commits]

    first_drift: dict[str, Any] | None = None
    for window_id in sorted(set(ref_by_window) | set(par_by_window)):
        ref_count = len(ref_by_window.get(window_id, []))
        par_count = len(par_by_window.get(window_id, []))
        drift = None
        if par_count > 1:
            drift = "duplicate_commit"
        elif window_id in missing_windows:
            drift = "missing_commit"
        elif window_id in extra_windows:
            drift = "extra_window_commit"
        elif ref_by_window[window_id][0].get("param_version_after") != par_by_window[window_id][0].get("param_version_after"):
            drift = "parameter_version_drift"
        if drift is not None and first_drift is None:
            path = next(
                (
                    row
                    for row in par["gradient_ledger"]
                    if row.get("record_type") == "path_consumption" and row.get("window_id") == window_id
                ),
                {},
            )
            first_drift = {
                "window_id": window_id,
                "drift": drift,
                "reference_commit_count": ref_count,
                "parallel_commit_count": par_count,
                "reference_version_after": (ref_by_window.get(window_id) or [{}])[0].get("param_version_after"),
                "parallel_version_after": (par_by_window.get(window_id) or [{}])[0].get("param_version_after"),
                "microbatch_id": path.get("microbatch_id"),
                "worker_rank": path.get("worker_rank"),
                "step_id": (path.get("step_ids") or [None])[0],
            }

    tail_mismatches: list[dict[str, Any]] = []
    ref_summaries = {row["window_id"]: row for row in ref["gradient_ledger"] if row.get("record_type") == "window_reduction_account"}
    par_summaries = {row["window_id"]: row for row in par["gradient_ledger"] if row.get("record_type") == "window_reduction_account"}
    for window_id in sorted(set(ref_summaries) | set(par_summaries)):
        for field in ("tail_microbatch_step_count", "partial_microbatch_tail", "effective_step_count"):
            if ref_summaries.get(window_id, {}).get(field) != par_summaries.get(window_id, {}).get(field):
                tail_mismatches.append({"window_id": window_id, "field": field})

    return {
        "reference_commit_count": len(ref_commits),
        "parallel_commit_count": len(par_commits),
        "duplicate_windows": duplicate_windows,
        "missing_windows": missing_windows,
        "extra_windows": extra_windows,
        "reference_version_sequence": ref_versions,
        "parallel_version_sequence": par_versions,
        "version_sequence_equal": version_sequence_equal,
        "normal_commit_ledger_equal": ledger_equal,
        "reference_committed_by": sorted({row.get("committed_by") for row in ref_commits}),
        "parallel_committed_by": sorted({row.get("committed_by") for row in par_commits}),
        "tail_mismatches": tail_mismatches,
        "first_drift": first_drift,
        "passed": bool(
            not duplicate_windows
            and not missing_windows
            and not extra_windows
            and version_sequence_equal
            and ledger_equal
            and not tail_mismatches
            and len(ref_commits) == len([row for row in par_commits if not row.get("injected_fault")])
        ),
    }


def compare_runs(ref: dict[str, Any], par: dict[str, Any]) -> dict[str, Any]:
    identity = compare_stream_identity(ref, par)
    outputs = compare_step_outputs(ref, par)
    stats = compare_weighted_stats(ref, par)
    gradients = compare_gradient_accounts(ref, par)
    optimizer = compare_optimizer_commits(ref, par)
    checks = [
        {"requirement": "r1_exactly_once_and_step_outputs", "passed": identity["passed"] and outputs["passed"]},
        {"requirement": "r2_gradient_accounts_and_1e-5", "passed": gradients["passed"]},
        {"requirement": "r3_optimizer_commits_and_versions", "passed": optimizer["passed"]},
        {"requirement": "r4_weighted_stat_1e-3", "passed": stats["passed"]},
        {"requirement": "r8_no_nan_boundary_completion", "passed": outputs["all_outputs_finite"]},
    ]
    passed = all(check["passed"] for check in checks)
    first_failure = next((check for check in checks if not check["passed"]), None)
    return {
        "passed": passed,
        "first_failure": first_failure,
        "identity": identity,
        "outputs": outputs,
        "weighted_stats": stats,
        "gradients": gradients,
        "optimizer": optimizer,
        "checks": checks,
    }
