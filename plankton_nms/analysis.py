"""Truth comparison and vectorized-versus-serial consistency reports."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .iou import IOU_TOLERANCE
from .operators import Decision, NMSResult, PREFILTERED, RETAINED, SUPPRESSED
from .synthesis import CandidateBatch

NO_DEVIATION = "none"
PREFILTER_MISDELETE = "prefilter_misdelete"
IOU_BOUNDARY_DECISION = "iou_boundary_decision"


@dataclass(frozen=True)
class CategoryDeviation:
    category_id: int
    retained_count: int
    truth_count: int
    deviation: int
    deviation_source: str
    first_mismatch_id: int | None
    missing_truth_count: int
    extra_retained_count: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "category_id": self.category_id,
            "retained_count": self.retained_count,
            "truth_count": self.truth_count,
            "deviation": self.deviation,
            "deviation_source": self.deviation_source,
            "first_mismatch_id": self.first_mismatch_id,
            "missing_truth_count": self.missing_truth_count,
            "extra_retained_count": self.extra_retained_count,
        }


def retained_ids_by_category(result: NMSResult) -> dict[int, set[int]]:
    grouped: dict[int, set[int]] = {}
    for candidate_id, decision in result.decisions.items():
        if decision.status == RETAINED:
            grouped.setdefault(decision.category_id, set()).add(candidate_id)
    return grouped


def _deviation_source(
    batch: CandidateBatch,
    result: NMSResult,
    category_id: int,
    first_mismatch_id: int,
    truth_set: set[int],
) -> str:
    if first_mismatch_id in result.prefiltered_ids:
        return PREFILTER_MISDELETE

    decision = result.decisions.get(first_mismatch_id)
    if decision is not None and decision.status == PREFILTERED:
        return PREFILTER_MISDELETE

    if decision is not None and decision.status == SUPPRESSED:
        return IOU_BOUNDARY_DECISION

    # An extra retained candidate is normally a missed IoU boundary decision.
    # If the planted truth candidate for the same group was prefiltered, this
    # is instead a prefilter mistake.
    row_matches = np.flatnonzero(batch.candidate_ids == first_mismatch_id)
    if len(row_matches) == 1:
        row = int(row_matches[0])
        group_members = np.flatnonzero(
            (batch.group_ids == batch.group_ids[row])
            & (batch.category_ids == category_id)
        )
        truth_group_members = {
            int(batch.candidate_ids[index])
            for index in group_members
            if int(batch.candidate_ids[index]) in truth_set
            and int(batch.candidate_ids[index]) != first_mismatch_id
        }
        if any(
            result.decisions[truth_id].status == PREFILTERED
            for truth_id in truth_group_members
        ):
            return PREFILTER_MISDELETE

    return IOU_BOUNDARY_DECISION


def compute_count_deviations(
    batch: CandidateBatch,
    result: NMSResult,
) -> tuple[CategoryDeviation, ...]:
    """Compare retained counts and sets against the independent truth sets."""

    retained_by_category = retained_ids_by_category(result)
    categories = sorted(
        set(int(value) for value in batch.category_ids)
        | set(batch.truth_ids)
    )
    deviations: list[CategoryDeviation] = []
    for category_id in categories:
        retained_set = retained_by_category.get(category_id, set())
        truth_set = set(batch.truth_ids.get(category_id, ()))
        missing = truth_set - retained_set
        extra = retained_set - truth_set
        mismatch_ids = missing | extra
        first_mismatch = min(mismatch_ids) if mismatch_ids else None
        source = NO_DEVIATION
        if first_mismatch is not None:
            source = _deviation_source(
                batch,
                result,
                category_id,
                first_mismatch,
                truth_set,
            )
        deviations.append(
            CategoryDeviation(
                category_id=category_id,
                retained_count=len(retained_set),
                truth_count=len(truth_set),
                deviation=len(retained_set) - len(truth_set),
                deviation_source=source,
                first_mismatch_id=first_mismatch,
                missing_truth_count=len(missing),
                extra_retained_count=len(extra),
            )
        )
    return tuple(deviations)


def _decision_row(
    decision: Decision | None,
    candidate_id: int,
) -> dict[str, Any]:
    if decision is None:
        return {
            "candidate_id": candidate_id,
            "category_id": None,
            "status": "missing",
            "source_id": None,
            "iou": None,
        }
    return decision.as_dict()


def _result_snapshot(result: NMSResult) -> dict[str, Any]:
    return {
        "retained_ids": list(result.retained_ids),
        "prefiltered_ids": list(result.prefiltered_ids),
        "suppression_ledger": [
            entry.as_dict() for entry in result.suppression_ledger
        ],
    }


def build_comparison_report(
    batch: CandidateBatch,
    vectorized: NMSResult,
    serial: NMSResult,
    deviations: tuple[CategoryDeviation, ...],
) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    mismatch_ids: list[int] = []

    all_ids = sorted(
        set(int(value) for value in batch.candidate_ids)
        | set(vectorized.decisions)
        | set(serial.decisions)
    )
    for candidate_id in all_ids:
        vector_decision = vectorized.decisions.get(candidate_id)
        serial_decision = serial.decisions.get(candidate_id)
        vector_row = _decision_row(vector_decision, candidate_id)
        serial_row = _decision_row(serial_decision, candidate_id)

        status_equal = vector_row["status"] == serial_row["status"]
        source_equal = vector_row["source_id"] == serial_row["source_id"]
        if vector_row["iou"] is not None and serial_row["iou"] is not None:
            iou_abs_diff: float | None = abs(
                float(vector_row["iou"]) - float(serial_row["iou"])
            )
            iou_equal = iou_abs_diff <= IOU_TOLERANCE
        else:
            iou_abs_diff = None
            iou_equal = vector_row["iou"] is None and serial_row["iou"] is None

        candidate_consistent = status_equal and source_equal and iou_equal
        if not candidate_consistent:
            mismatch_ids.append(candidate_id)

        rows.append(
            {
                "anchor_candidate_id": candidate_id,
                "candidate_id": candidate_id,
                "category_id": vector_row.get("category_id"),
                "vectorized_decision": vector_row["status"],
                "serial_decision": serial_row["status"],
                "vectorized_source_id": vector_row["source_id"],
                "serial_source_id": serial_row["source_id"],
                "vectorized_iou": vector_row["iou"],
                "serial_iou": serial_row["iou"],
                "iou_abs_diff": iou_abs_diff,
                "conclusion_equal": status_equal and source_equal,
                "iou_equal": iou_equal,
                "consistent": candidate_consistent,
            }
        )

    vector_retained = set(vectorized.retained_ids)
    serial_retained = set(serial.retained_ids)
    vector_ledger = {
        (entry.candidate_id, entry.source_id, entry.category_id)
        for entry in vectorized.suppression_ledger
    }
    serial_ledger = {
        (entry.candidate_id, entry.source_id, entry.category_id)
        for entry in serial.suppression_ledger
    }
    vector_prefilter = set(vectorized.prefiltered_ids)
    serial_prefilter = set(serial.prefiltered_ids)

    if vectorized.elapsed_seconds > 0.0:
        speedup = serial.elapsed_seconds / vectorized.elapsed_seconds
    else:
        speedup = None

    return {
        "config": batch.config.as_dict(),
        "candidate_count": batch.candidate_count,
        "timing": {
            "vectorized_seconds": vectorized.elapsed_seconds,
            "serial_seconds": serial.elapsed_seconds,
            "speedup_serial_over_vectorized": speedup,
            "measurement": "wall-clock perf_counter, single measured run",
        },
        "consistency": {
            "per_candidate_consistent": not mismatch_ids,
            "mismatch_candidate_ids": mismatch_ids,
            "retained_sets_equal": vector_retained == serial_retained,
            "suppression_ledgers_equal": vector_ledger == serial_ledger,
            "prefilter_ledgers_equal": vector_prefilter == serial_prefilter,
        },
        "vectorized_result": _result_snapshot(vectorized),
        "serial_result": _result_snapshot(serial),
        "count_deviations": [entry.as_dict() for entry in deviations],
        "comparison_table": rows,
    }


def _ledger_equal(
    previous: list[dict[str, Any]],
    current: list[dict[str, Any]],
) -> bool:
    previous_pairs = {
        (
            int(entry["candidate_id"]),
            int(entry["source_id"]),
            int(entry["category_id"]),
        )
        for entry in previous
    }
    current_pairs = {
        (
            int(entry["candidate_id"]),
            int(entry["source_id"]),
            int(entry["category_id"]),
        )
        for entry in current
    }
    return previous_pairs == current_pairs


def compare_reports(
    previous: dict[str, Any],
    current: dict[str, Any],
) -> dict[str, Any]:
    """Compare two reports on decisions only, ignoring timing differences."""

    if previous.get("config") != current.get("config"):
        return {
            "status": "previous_config_mismatch",
            "consistent": False,
            "message": "Previous report uses different seed/threshold/confidence values.",
        }

    previous_rows = {
        int(row["anchor_candidate_id"]): row
        for row in previous.get("comparison_table", [])
    }
    current_rows = {
        int(row["anchor_candidate_id"]): row
        for row in current.get("comparison_table", [])
    }
    all_ids = set(previous_rows) | set(current_rows)
    changed_ids: list[int] = []
    for candidate_id in sorted(all_ids):
        old = previous_rows.get(candidate_id)
        new = current_rows.get(candidate_id)
        if old is None or new is None:
            changed_ids.append(candidate_id)
            continue
        old_pair = (
            old.get("vectorized_decision"),
            old.get("vectorized_source_id"),
            old.get("serial_decision"),
            old.get("serial_source_id"),
        )
        new_pair = (
            new.get("vectorized_decision"),
            new.get("vectorized_source_id"),
            new.get("serial_decision"),
            new.get("serial_source_id"),
        )
        if old_pair != new_pair:
            changed_ids.append(candidate_id)
            continue
        for key in ("vectorized_iou", "serial_iou"):
            old_iou = old.get(key)
            new_iou = new.get(key)
            if old_iou is None or new_iou is None:
                if old_iou != new_iou:
                    changed_ids.append(candidate_id)
                    break
            elif abs(float(old_iou) - float(new_iou)) > IOU_TOLERANCE:
                changed_ids.append(candidate_id)
                break

    previous_vector = previous.get("vectorized_result", {})
    current_vector = current.get("vectorized_result", {})
    previous_serial = previous.get("serial_result", {})
    current_serial = current.get("serial_result", {})
    retained_equal = (
        set(previous_vector.get("retained_ids", []))
        == set(current_vector.get("retained_ids", []))
        and set(previous_serial.get("retained_ids", []))
        == set(current_serial.get("retained_ids", []))
    )
    prefilter_equal = (
        set(previous_vector.get("prefiltered_ids", []))
        == set(current_vector.get("prefiltered_ids", []))
        and set(previous_serial.get("prefiltered_ids", []))
        == set(current_serial.get("prefiltered_ids", []))
    )
    ledger_equal = (
        _ledger_equal(
            previous_vector.get("suppression_ledger", []),
            current_vector.get("suppression_ledger", []),
        )
        and _ledger_equal(
            previous_serial.get("suppression_ledger", []),
            current_serial.get("suppression_ledger", []),
        )
    )
    consistent = (
        not changed_ids
        and retained_equal
        and prefilter_equal
        and ledger_equal
    )
    return {
        "status": "matched" if consistent else "changed",
        "consistent": consistent,
        "compared_candidate_count": len(all_ids),
        "changed_candidate_ids": changed_ids,
        "per_candidate_consistent": not changed_ids,
        "retained_sets_equal": retained_equal,
        "prefilter_ledgers_equal": prefilter_equal,
        "suppression_ledgers_equal": ledger_equal,
    }
