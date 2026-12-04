"""Field-by-field comparison between the main kernel report and the
independent reference report.

Outputs a structured comparison with explicit difference types so the
acceptance check can list the exact sequence numbers that disagree.
"""
from __future__ import annotations

from typing import Any

# Scalar fields that must be exactly equal.
SCALAR_FIELDS = (
    "status",
    "clock_ms",
    "final_expected_seq",
    "delivered_count",
    "completeness",
    "duplicate_count",
    "ooo_count",
    "unrecoverable_count",
    "retrans_request_total",
)

# Sequence-set fields compared as sets (with per-seq diffs).
SET_FIELDS = (
    ("delivered_sorted", "delivered_set"),
    ("duplicate_set", "duplicate_set"),
    ("unrecoverable_set", "unrecoverable_set"),
)

# Ordered event-list fields compared exactly (order matters for audit).
LIST_FIELDS = (
    "delivered_order",
    "duplicate_arrivals",
    "ooo_events",
    "unrecoverable_records",
    "timeout_events",
    "pending_requests",
    "diagnostics",
    "counters",
)


def _set_diffs(field: str, main_values: list[Any], ref_values: list[Any]) -> list[dict[str, Any]]:
    main_set = set(main_values)
    ref_set = set(ref_values)
    mismatches: list[dict[str, Any]] = []
    for seq in sorted(main_set - ref_set, key=lambda value: (isinstance(value, str), value)):
        mismatches.append(
            {"type": "set_only_in_main", "field": field, "seq": seq,
             "main": seq, "reference": None}
        )
    for seq in sorted(ref_set - main_set, key=lambda value: (isinstance(value, str), value)):
        mismatches.append(
            {"type": "set_only_in_reference", "field": field, "seq": seq,
             "main": None, "reference": seq}
        )
    return mismatches


def _list_diffs(field: str, main_value: Any, ref_value: Any) -> list[dict[str, Any]]:
    if main_value == ref_value:
        return []
    mismatches: list[dict[str, Any]] = [
        {"type": "list_mismatch", "field": field, "seq": None,
         "main_length": len(main_value) if hasattr(main_value, "__len__") else None,
         "reference_length": len(ref_value) if hasattr(ref_value, "__len__") else None}
    ]
    # Report the first few positional differences for quick diagnosis.
    if isinstance(main_value, list) and isinstance(ref_value, list):
        for index, (left, right) in enumerate(zip(main_value, ref_value)):
            if left != right:
                seq = None
                if isinstance(left, dict):
                    seq = left.get("seq")
                elif isinstance(right, dict):
                    seq = right.get("seq")
                mismatches.append(
                    {"type": "list_element_mismatch", "field": field, "index": index,
                     "seq": seq, "main": left, "reference": right}
                )
                if len(mismatches) >= 12:
                    break
    elif isinstance(main_value, dict) and isinstance(ref_value, dict):
        for key in sorted(set(main_value) | set(ref_value)):
            if main_value.get(key) != ref_value.get(key):
                mismatches.append(
                    {"type": "dict_value_mismatch", "field": f"{field}.{key}",
                     "seq": None, "main": main_value.get(key),
                     "reference": ref_value.get(key)}
                )
    return mismatches


def compare_reports(main_report: dict[str, Any], reference_report: dict[str, Any]) -> dict[str, Any]:
    """Compare two reports and return a structured result."""
    mismatches: list[dict[str, Any]] = []

    main_range = main_report.get("session_range", {})
    ref_range = reference_report.get("session_range", {})
    if main_range != ref_range:
        mismatches.append(
            {"type": "session_range_mismatch", "field": "session_range", "seq": None,
             "main": main_range, "reference": ref_range}
        )

    for field in SCALAR_FIELDS:
        main_value = main_report.get(field)
        ref_value = reference_report.get(field)
        if main_value != ref_value:
            mismatches.append(
                {"type": "scalar_mismatch", "field": field, "seq": None,
                 "main": main_value, "reference": ref_value}
            )

    for field, _label in SET_FIELDS:
        mismatches.extend(
            _set_diffs(field, main_report.get(field, []), reference_report.get(field, []))
        )

    for field in LIST_FIELDS:
        mismatches.extend(
            _list_diffs(field, main_report.get(field), reference_report.get(field))
        )

    # Per-sequence final status cross-tabulation (delivered / unrecoverable /
    # unresolved) over the full sent range.
    start = int(main_range.get("start_seq", 0))
    total = int(main_range.get("total_sent", 0))
    main_delivered = set(main_report.get("delivered_sorted", []))
    ref_delivered = set(reference_report.get("delivered_sorted", []))
    main_unrec = set(main_report.get("unrecoverable_set", []))
    ref_unrec = set(reference_report.get("unrecoverable_set", []))
    for seq in range(start, start + total):
        main_status = (
            "delivered" if seq in main_delivered
            else "unrecoverable" if seq in main_unrec
            else "pending"
        )
        ref_status = (
            "delivered" if seq in ref_delivered
            else "unrecoverable" if seq in ref_unrec
            else "pending"
        )
        if main_status != ref_status:
            mismatches.append(
                {"type": "per_seq_status_mismatch", "field": "final_status", "seq": seq,
                 "main": main_status, "reference": ref_status}
            )

    summary = {
        "main_kernel": main_report.get("kernel"),
        "reference_kernel": reference_report.get("kernel"),
        "total_sent": total,
        "main_delivered": main_report.get("delivered_count"),
        "reference_delivered": reference_report.get("delivered_count"),
        "main_duplicates": main_report.get("duplicate_count"),
        "reference_duplicates": reference_report.get("duplicate_count"),
        "main_unrecoverable": main_report.get("unrecoverable_count"),
        "reference_unrecoverable": reference_report.get("unrecoverable_count"),
        "main_ooo": main_report.get("ooo_count"),
        "reference_ooo": reference_report.get("ooo_count"),
        "main_requests": main_report.get("retrans_request_total"),
        "reference_requests": reference_report.get("retrans_request_total"),
        "main_completeness": main_report.get("completeness"),
        "reference_completeness": reference_report.get("completeness"),
    }

    return {
        "match": not mismatches,
        "mismatch_count": len(mismatches),
        "summary": summary,
        "mismatches": mismatches,
    }


def cross_check_truth(report: dict[str, Any], truth: dict[str, Any]) -> dict[str, Any]:
    """Cross-check a reassembly report against the generator's injected truth.

    For the well-behaved default timing margins every injected loss stays
    lost (and becomes unrecoverable), every injected duplicate shows up in
    the duplicate set, and every other seq is delivered.
    """
    lost = set(truth.get("lost_seqs", []))
    dup_seqs = set(truth.get("duplicate_seqs", []))
    delivered = set(report.get("delivered_sorted", []))
    unrecoverable = set(report.get("unrecoverable_set", []))
    duplicate_set = set(report.get("duplicate_set", []))

    checks = {
        "unrecoverable_equals_lost": unrecoverable == lost,
        "duplicate_set_equals_injected": duplicate_set == dup_seqs,
        "delivered_equals_non_lost": delivered == (
            set(range(int(truth["injection"]["start_seq"]),
                      int(truth["injection"]["start_seq"]) + int(truth["num_send_records"])))
            - lost
        ),
        "no_beyond_window": report.get("counters", {}).get("beyond_window", 0) == 0,
        "no_late_unrecoverable": report.get("counters", {}).get("late_unrecoverable", 0) == 0,
        "no_out_of_range": report.get("counters", {}).get("out_of_range", 0) == 0,
    }
    discrepancies: list[dict[str, Any]] = []
    if not checks["unrecoverable_equals_lost"]:
        discrepancies.append({
            "check": "unrecoverable_equals_lost",
            "truth_lost_only": sorted(lost - unrecoverable),
            "report_unrec_only": sorted(unrecoverable - lost),
        })
    if not checks["duplicate_set_equals_injected"]:
        discrepancies.append({
            "check": "duplicate_set_equals_injected",
            "truth_dup_only": sorted(dup_seqs - duplicate_set),
            "report_dup_only": sorted(duplicate_set - dup_seqs),
        })
    if not checks["delivered_equals_non_lost"]:
        expected_delivered = set(range(
            int(truth["injection"]["start_seq"]),
            int(truth["injection"]["start_seq"]) + int(truth["num_send_records"]),
        )) - lost
        discrepancies.append({
            "check": "delivered_equals_non_lost",
            "missing_delivered": sorted(expected_delivered - delivered),
            "extra_delivered": sorted(delivered - expected_delivered),
        })
    return {"all_passed": all(checks.values()), "checks": checks,
            "discrepancies": discrepancies}
