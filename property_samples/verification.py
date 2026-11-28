from __future__ import annotations

import copy
import random
import shutil
import tempfile
from pathlib import Path
from typing import Any

from .engine import load_workspace, recompute_workspace
from .io_utils import read_json, read_jsonl, write_json
from .paths import PipelinePaths
from .reference import (
    reference_apply_events,
    reference_build,
    reference_hash,
)


def _sample_signature(sample: dict[str, Any]) -> tuple[Any, ...]:
    return (
        sample.get("ordinal"),
        sample.get("sample_id"),
        sample.get("source_ticket_no"),
        sample.get("source_report_seq"),
        sample.get("facility_id"),
        sample.get("facility_version"),
        sample.get("window_start"),
        sample.get("window_end"),
        sample.get("content_hash"),
    )


def _compare_sequences(
    actual: list[dict[str, Any]], expected: list[dict[str, Any]]
) -> dict[str, Any]:
    actual_signatures = [_sample_signature(row) for row in actual]
    expected_signatures = [_sample_signature(row) for row in expected]
    mismatches: list[dict[str, Any]] = []
    limit = max(len(actual_signatures), len(expected_signatures))
    for index in range(limit):
        left = actual_signatures[index] if index < len(actual_signatures) else None
        right = (
            expected_signatures[index] if index < len(expected_signatures) else None
        )
        if left != right:
            mismatches.append(
                {
                    "position": index + 1,
                    "actual": left,
                    "expected": right,
                }
            )
            if len(mismatches) >= 5:
                break
    return {
        "passed": not mismatches and len(actual) == len(expected),
        "actual_count": len(actual),
        "expected_count": len(expected),
        "mismatches": mismatches,
    }


def _error_signature(error: dict[str, Any]) -> tuple[Any, ...]:
    return (
        error.get("error_code"),
        error.get("ticket_no"),
        error.get("report_seq"),
        error.get("facility_id"),
        error.get("source_line"),
    )


def _compare_errors(
    actual: list[dict[str, Any]], expected: list[dict[str, Any]]
) -> dict[str, Any]:
    left = [_error_signature(row) for row in actual]
    right = [_error_signature(row) for row in expected]
    return {
        "passed": left == right,
        "actual_count": len(left),
        "expected_count": len(right),
        "actual": left,
        "expected": right,
    }


def _check_state_order(state: dict[str, Any]) -> dict[str, Any]:
    samples = state.get("samples", [])
    expected = sorted(
        samples,
        key=lambda row: (
            row["reported_at"],
            row["facility_id"],
            row["window_start"],
            row["window_end"],
            row["sample_id"],
        ),
    )
    ordinal_ok = all(
        sample.get("ordinal") == index
        for index, sample in enumerate(samples, start=1)
    )
    ids_ok = [row["sample_id"] for row in samples] == [
        row["sample_id"] for row in expected
    ]
    group_keys = [
        (row["facility_id"], row["window_start"], row["window_end"])
        for row in samples
    ]
    unique_groups = len(group_keys) == len(set(group_keys))
    windows_by_facility: dict[str, list[str]] = {}
    for sample in samples:
        windows_by_facility.setdefault(sample["facility_id"], []).append(
            sample["window_start"]
        )
    facility_windows_ordered = all(
        windows == sorted(windows) for windows in windows_by_facility.values()
    )
    return {
        "passed": (
            ordinal_ok and ids_ok and unique_groups and facility_windows_ordered
        ),
        "ordinals_contiguous": ordinal_ok,
        "sort_order_matches": ids_ok,
        "one_sample_per_facility_window": unique_groups,
        "same_facility_windows_ordered": facility_windows_ordered,
        "sample_count": len(samples),
    }


def _check_revision_report(
    previous: dict[str, Any],
    current: dict[str, Any],
    report: dict[str, Any],
) -> dict[str, Any]:
    old_samples = previous["samples"]
    new_samples = current["samples"]
    old_by_id = {sample["sample_id"]: sample for sample in old_samples}
    new_by_id = {sample["sample_id"]: sample for sample in new_samples}
    old_ordinals = {
        sample["sample_id"]: sample["ordinal"] for sample in old_samples
    }
    new_ordinals = {
        sample["sample_id"]: sample["ordinal"] for sample in new_samples
    }
    all_ids = set(old_by_id) | set(new_by_id)
    direct = {
        sample_id
        for sample_id in all_ids
        if (
            old_by_id.get(sample_id, {}).get("content_hash")
            != new_by_id.get(sample_id, {}).get("content_hash")
        )
    }
    order_induced = {
        sample_id
        for sample_id in new_by_id
        if sample_id not in direct
        and old_ordinals.get(sample_id) != new_ordinals.get(sample_id)
    }
    regenerated = {sample_id for sample_id in direct if sample_id in new_by_id}
    removed = {sample_id for sample_id in direct if sample_id not in new_by_id}
    closure = set(report.get("closure", {}).get("closure_sample_ids", []))
    reported_direct = set(
        report.get("closure", {}).get("direct_sample_ids", [])
    )
    reported_order = set(
        report.get("closure", {}).get("order_induced_sample_ids", [])
    )
    reported_regenerated = set(
        report.get("closure", {}).get("regenerated_sample_ids", [])
    )
    reported_removed = set(
        report.get("closure", {}).get("removed_sample_ids", [])
    )
    reported_hash_changes = {
        row["sample_id"] for row in report.get("hash_changes", [])
    }
    unchanged_hashes_preserved = all(
        old_by_id[sample_id]["content_hash"]
        == new_by_id[sample_id]["content_hash"]
        for sample_id in all_ids - direct
        if sample_id in old_by_id and sample_id in new_by_id
    )
    details = {
        "direct_matches": reported_direct == direct,
        "order_induced_matches": reported_order == order_induced,
        "regenerated_matches": reported_regenerated == regenerated,
        "removed_matches": reported_removed == removed,
        "closure_matches": closure == direct | order_induced,
        "hash_change_list_matches": reported_hash_changes == direct,
        "unchanged_hashes_preserved": unchanged_hashes_preserved,
        "actual_counts": {
            "direct": len(direct),
            "order_induced": len(order_induced),
            "regenerated": len(regenerated),
            "removed": len(removed),
        },
        "reported_counts": report.get("counts", {}),
        "from_revision": report.get("from_revision"),
        "to_revision": report.get("to_revision"),
    }
    passed = (
        details["direct_matches"]
        and details["order_induced_matches"]
        and details["regenerated_matches"]
        and details["removed_matches"]
        and details["closure_matches"]
        and details["hash_change_list_matches"]
        and details["unchanged_hashes_preserved"]
        and report.get("counts", {}).get("direct_hash_changes") == len(direct)
        and report.get("counts", {}).get("order_induced_samples")
        == len(order_induced)
        and report.get("counts", {}).get("regenerated_samples")
        == len(regenerated)
        and report.get("counts", {}).get("removed_samples") == len(removed)
    )
    return {"passed": passed, **details}


def _check_revision_history(paths: PipelinePaths) -> dict[str, Any]:
    revision_files = sorted(paths.state_dir.glob("revision-*.json"))
    revisions = [read_json(path) for path in revision_files]
    checks: list[dict[str, Any]] = []
    passed = True
    for previous, current in zip(revisions, revisions[1:]):
        revision = int(current["revision"])
        report_path = paths.revision_report(revision)
        if not report_path.exists():
            checks.append(
                {
                    "revision": revision,
                    "passed": False,
                    "error": f"missing report {report_path}",
                }
            )
            passed = False
            continue
        report = read_json(report_path)
        check = _check_revision_report(previous, current, report)
        check["revision"] = revision
        checks.append(check)
        passed = passed and check["passed"]
    return {"passed": passed, "revision_count": len(revisions), "checks": checks}


def _check_hash_stability(
    tickets: list[dict[str, Any]],
    ledger: list[dict[str, Any]],
    events: list[dict[str, Any]],
    applied_event_ids: list[str],
    expected: list[dict[str, Any]],
) -> dict[str, Any]:
    shuffled_tickets = copy.deepcopy(tickets)
    shuffled_ledger = copy.deepcopy(ledger)
    rng = random.Random(884422)
    rng.shuffle(shuffled_tickets)
    rng.shuffle(shuffled_ledger)
    tickets_after, ledger_after = reference_apply_events(
        shuffled_tickets, shuffled_ledger, events, applied_event_ids
    )
    result = reference_build(tickets_after, ledger_after)
    expected_signatures = [
        (
            sample["sample_id"],
            sample["content_hash"],
            sample["source_ticket_no"],
            sample["window_start"],
            sample["window_end"],
        )
        for sample in expected
    ]
    actual_signatures = [
        (
            sample["sample_id"],
            sample["content_hash"],
            sample["source_ticket_no"],
            sample["window_start"],
            sample["window_end"],
        )
        for sample in result["samples"]
    ]
    return {
        "passed": expected_signatures == actual_signatures,
        "expected_count": len(expected_signatures),
        "actual_count": len(actual_signatures),
        "note": "reference parser/hash rerun with reversed input ordering",
    }


def _check_resume(
    paths: PipelinePaths,
    expected_samples: list[dict[str, Any]],
    applied_event_ids: list[str],
) -> dict[str, Any]:
    if not paths.initial_state.exists():
        return {"passed": False, "error": "missing state/initial.json"}
    if not applied_event_ids:
        return {
            "passed": True,
            "first_pass_status": "not_required",
            "resumed_status": "not_required",
            "note": "no events applied; there is no incremental session to resume",
        }
    with tempfile.TemporaryDirectory(prefix="repair-pipeline-resume-") as temp_dir:
        temp_paths = PipelinePaths.from_root(Path(temp_dir) / "pipeline")
        temp_paths.prepare()
        shutil.copytree(paths.inputs_dir, temp_paths.inputs_dir, dirs_exist_ok=True)
        shutil.copyfile(paths.initial_state, temp_paths.current_state)
        shutil.copyfile(paths.initial_state, temp_paths.revision_state(0))
        first = recompute_workspace(
            temp_paths.root,
            event_ids=applied_event_ids,
            stop_after_batches=1,
        )
        if first.get("status") == "interrupted":
            resumed = recompute_workspace(temp_paths.root, resume=True)
            resumed_status = resumed.get("status")
        elif first.get("status") == "committed":
            resumed_status = "not_needed_single_batch"
        else:
            return {
                "passed": False,
                "error": f"unexpected first pass status: {first.get('status')}",
            }
        actual = read_jsonl(temp_paths.latest_batch)
        comparison = _compare_sequences(actual, expected_samples)
        byte_identical = (
            paths.latest_batch.read_bytes()
            == temp_paths.latest_batch.read_bytes()
        )
        final_state = read_json(temp_paths.current_state)
        revision_ok = final_state.get("revision") == len(
            final_state.get("applied_event_ids", [])
        )
        return {
            "passed": comparison["passed"] and byte_identical and revision_ok,
            "first_pass_status": first.get("status"),
            "resumed_status": resumed_status,
            "comparison": comparison,
            "latest_batch_byte_identical": byte_identical,
            "final_revision": final_state.get("revision"),
            "final_applied_event_count": len(
                final_state.get("applied_event_ids", [])
            ),
        }


def _check_batches_and_trace(
    paths: PipelinePaths, expected_samples: list[dict[str, Any]]
) -> dict[str, Any]:
    report_path = (
        paths.recompute_report
        if paths.recompute_report.exists()
        else paths.generation_report
    )
    report = read_json(report_path)
    stats = report.get("batches", [])
    stats_total = sum(row.get("sample_count", 0) for row in stats)
    trace_rows = read_jsonl(paths.traceability)
    trace_ids = [row.get("sample_id") for row in trace_rows]
    expected_ids = [row["sample_id"] for row in expected_samples]
    traces_complete = trace_ids == expected_ids
    time_spans_ok = all(
        set(row.get("time_span", {}).keys()) == {"start", "end"}
        and set(row.get("window_span", {}).keys()) == {"start", "end"}
        for row in stats
    )
    coverage_ok = all(
        0.0 <= float(row.get("facility_coverage", -1)) <= 1.0 for row in stats
    )
    return {
        "passed": stats_total == len(expected_samples)
        and traces_complete
        and time_spans_ok
        and coverage_ok,
        "batch_count": len(stats),
        "batch_sample_count": stats_total,
        "expected_sample_count": len(expected_samples),
        "trace_count": len(trace_rows),
        "trace_matches_sample_order": traces_complete,
        "time_spans_present": time_spans_ok,
        "facility_coverage_in_range": coverage_ok,
    }


def verify_workspace(root: str | Path) -> dict[str, Any]:
    workspace = load_workspace(root)
    paths: PipelinePaths = workspace["paths"]
    state = workspace["state"]
    applied_event_ids = list(state.get("applied_event_ids", []))
    tickets_after, ledger_after = reference_apply_events(
        workspace["tickets"],
        workspace["ledger"],
        workspace["events"],
        applied_event_ids,
    )
    reference = reference_build(tickets_after, ledger_after)
    current_batch = read_jsonl(paths.latest_batch)
    sequence_check = _compare_sequences(current_batch, reference["samples"])
    hash_checks = []
    for sample in current_batch:
        independent = reference_hash(sample)
        hash_checks.append(
            {
                "sample_id": sample.get("sample_id"),
                "passed": independent == sample.get("content_hash"),
                "independent_hash": independent,
                "output_hash": sample.get("content_hash"),
            }
        )
    hash_check = {
        "passed": all(row["passed"] for row in hash_checks),
        "checked": len(hash_checks),
        "mismatches": [row for row in hash_checks if not row["passed"]][:5],
    }

    initial_state = read_json(paths.initial_state)
    initial_reference = reference_build(
        workspace["tickets"], workspace["ledger"]
    )
    initial_sequence = _compare_sequences(
        initial_state["samples"], initial_reference["samples"]
    )
    generation_report = read_json(paths.generation_report)
    initial_errors = _compare_errors(
        generation_report.get("errors", []), initial_reference["errors"]
    )
    final_report_path = (
        paths.recompute_report
        if paths.recompute_report.exists()
        else paths.generation_report
    )
    final_report = read_json(final_report_path)
    final_errors = _compare_errors(
        final_report.get("errors", []), reference["errors"]
    )

    checks = [
        {
            "name": "input_manifest_digest",
            "passed": workspace["manifest"].get("input_digest")
            == workspace["input_digest"],
        },
        {
            "name": "initial_reference_sequence",
            **initial_sequence,
        },
        {
            "name": "final_reference_sequence",
            **sequence_check,
        },
        {
            "name": "independent_content_hashes",
            **hash_check,
        },
        {
            "name": "initial_business_errors",
            **initial_errors,
        },
        {
            "name": "final_business_errors",
            **final_errors,
        },
        {
            "name": "current_state_order",
            **_check_state_order(state),
        },
        {
            "name": "incremental_revision_history",
            **_check_revision_history(paths),
        },
        {
            "name": "hash_order_independence",
            **_check_hash_stability(
                workspace["tickets"],
                workspace["ledger"],
                workspace["events"],
                applied_event_ids,
                reference["samples"],
            ),
        },
        {
            "name": "batch_stats_and_traceability",
            **_check_batches_and_trace(paths, reference["samples"]),
        },
        {
            "name": "interrupt_and_resume_equivalence",
            **_check_resume(
                paths,
                reference["samples"],
                applied_event_ids,
            ),
        },
    ]
    required_error_codes = {
        "E_MISSING_TIMESTAMP",
        "E_FACILITY_NOT_FOUND",
        "E_ZERO_MAINTENANCE_CYCLE",
    }
    observed_error_codes = {
        row.get("error_code") for row in reference["errors"]
    }
    checks.append(
        {
            "name": "required_error_codes",
            "passed": required_error_codes.issubset(observed_error_codes),
            "observed": sorted(observed_error_codes),
        }
    )
    passed = all(check.get("passed") for check in checks)
    report = {
        "schema_version": 1,
        "kind": "verification",
        "status": "pass" if passed else "fail",
        "revision": state.get("revision"),
        "sample_count": len(current_batch),
        "event_count": len(applied_event_ids),
        "checks": checks,
        "summary": {
            "passed_checks": sum(1 for check in checks if check.get("passed")),
            "total_checks": len(checks),
        },
    }
    write_json(paths.verification_report, report)
    return report
