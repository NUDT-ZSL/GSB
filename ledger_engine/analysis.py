"""Deterministic calculations for the municipal inspection ledger."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterable

from .model import (
    HAZARD_TYPES,
    NON_RESOLUTION_RESULTS,
    REASON_FACILITY_GRID_UNKNOWN,
    REASON_FACILITY_ID_MISSING,
    REASON_FACILITY_NOT_FOUND,
    REASON_GRID_MISMATCH,
    RESOLUTION_RESULTS,
    Dispatch,
    Disposal,
    Facility,
    InspectionReport,
    LedgerData,
    RoadGrid,
    format_timestamp,
)


UNASSIGNED_GRID_ID = "__UNASSIGNED__"


@dataclass(frozen=True)
class MatchedReport:
    report: InspectionReport
    facility: Facility
    grid: RoadGrid


def _round(value: float, digits: int = 3) -> float:
    return round(value, digits)


def _seconds_between(start: datetime, end: datetime) -> int:
    return int((end - start).total_seconds())


def _elapsed_hours(start: datetime, end: datetime) -> float:
    return _seconds_between(start, end) / 3600.0


def _report_output_fields(report: InspectionReport) -> dict[str, Any]:
    return {
        "report_id": report.report_id,
        "facility_id": report.facility_id,
        "reported_grid_id": report.reported_grid_id,
        "hazard_type": report.hazard_type,
        "severity": report.severity,
        "reported_at": format_timestamp(report.reported_at),
        "inspector_id": report.inspector_id,
    }


def _dispatch_output_fields(dispatch: Dispatch) -> dict[str, Any]:
    return {
        "dispatch_id": dispatch.dispatch_id,
        "source_record_id": dispatch.source_record_id,
        "report_id": dispatch.report_id,
        "declared_grid_id": dispatch.grid_id,
        "team_id": dispatch.team_id,
        "team_name": dispatch.team_name,
        "dispatched_at": format_timestamp(dispatch.dispatched_at),
    }


def _disposal_output_fields(disposal: Disposal) -> dict[str, Any]:
    return {
        "disposal_id": disposal.disposal_id,
        "source_record_id": disposal.source_record_id,
        "dispatch_id": disposal.dispatch_id,
        "declared_grid_id": disposal.grid_id,
        "completed_at": format_timestamp(disposal.completed_at),
        "result": disposal.result,
    }


def _match_reports(
    data: LedgerData,
) -> tuple[list[MatchedReport], list[dict[str, Any]]]:
    matched: list[MatchedReport] = []
    unmatched: list[dict[str, Any]] = []

    for report in data.reports:
        reasons: list[str] = []
        facility: Facility | None = None
        grid: RoadGrid | None = None

        if report.facility_id is None:
            reasons.append(REASON_FACILITY_ID_MISSING)
        else:
            facility = data.facility_by_id.get(report.facility_id)
            if facility is None:
                reasons.append(REASON_FACILITY_NOT_FOUND)

        if facility is not None:
            grid = data.grid_by_id.get(facility.grid_id)
            if grid is None:
                reasons.append(REASON_FACILITY_GRID_UNKNOWN)
            elif report.reported_grid_id != facility.grid_id:
                reasons.append(REASON_GRID_MISMATCH)

        if reasons:
            record = _report_output_fields(report)
            record["reason_code"] = reasons[0]
            record["reason_codes"] = reasons
            if facility is not None:
                record["facility_name"] = facility.facility_name
                record["facility_ledger_grid_id"] = facility.grid_id
            unmatched.append(record)
        elif facility is not None and grid is not None:
            matched.append(MatchedReport(report=report, facility=facility, grid=grid))

    matched.sort(key=lambda item: item.report.report_id)
    unmatched.sort(key=lambda item: item["report_id"])
    return matched, unmatched


def _build_dispatch_indexes(
    data: LedgerData,
) -> tuple[dict[str, list[Dispatch]], dict[str, list[Disposal]]]:
    dispatches_by_report: dict[str, list[Dispatch]] = defaultdict(list)
    for dispatch in data.dispatches:
        if dispatch.report_id is not None:
            dispatches_by_report[dispatch.report_id].append(dispatch)
    for items in dispatches_by_report.values():
        items.sort(key=lambda item: (item.dispatched_at, item.dispatch_id))

    disposals_by_dispatch: dict[str, list[Disposal]] = defaultdict(list)
    for disposal in data.disposals:
        if disposal.dispatch_id is not None:
            disposals_by_dispatch[disposal.dispatch_id].append(disposal)
    for items in disposals_by_dispatch.values():
        items.sort(key=lambda item: (item.completed_at, item.disposal_id))
    return dispatches_by_report, disposals_by_dispatch


def _high_incidence(
    data: LedgerData,
    matched_reports: Iterable[MatchedReport],
) -> dict[str, Any]:
    grids: dict[str, dict[str, Any]] = {
        grid.grid_id: {
            "grid": grid,
            "report_count": 0,
            "severity_score": 0,
            "hazard_counts": {
                hazard: {"report_count": 0, "severity_score": 0}
                for hazard in HAZARD_TYPES
            },
        }
        for grid in data.grids
    }

    for item in matched_reports:
        entry = grids[item.grid.grid_id]
        count = entry["hazard_counts"][item.report.hazard_type]
        count["report_count"] += 1
        count["severity_score"] += item.report.severity
        entry["report_count"] += 1
        entry["severity_score"] += item.report.severity

    policy = data.policy
    rows: list[dict[str, Any]] = []
    for grid_id, entry in grids.items():
        grid: RoadGrid = entry["grid"]
        score = (
            policy.report_weight * entry["report_count"]
            + policy.severity_weight * entry["severity_score"]
            + policy.history_weight * grid.historical_hazard_count
        )
        rows.append(
            {
                "grid_id": grid.grid_id,
                "district_id": grid.district_id,
                "district_name": grid.district_name,
                "grid_name": grid.grid_name,
                "valid_report_count": entry["report_count"],
                "severity_weighted_score": entry["severity_score"],
                "historical_hazard_count": grid.historical_hazard_count,
                "history_score": policy.history_weight * grid.historical_hazard_count,
                "report_score": policy.report_weight * entry["report_count"],
                "severity_score_component": policy.severity_weight * entry["severity_score"],
                "high_incidence_score": score,
                "hazard_type_counts": {
                    hazard: {
                        "report_count": entry["hazard_counts"][hazard]["report_count"],
                        "severity_score": entry["hazard_counts"][hazard]["severity_score"],
                    }
                    for hazard in HAZARD_TYPES
                },
            }
        )

    rows.sort(key=lambda item: (-item["high_incidence_score"], item["grid_id"]))
    for rank, row in enumerate(rows, start=1):
        row["rank"] = rank

    return {
        "formula": (
            "high_incidence_score = report_count_weight * valid_report_count + "
            "severity_weight * sum(severity) + history_weight * historical_hazard_count"
        ),
        "weights": {
            "report_count_weight": policy.report_weight,
            "severity_weight": policy.severity_weight,
            "history_weight": policy.history_weight,
        },
        "tie_breaker": "high_incidence_score DESC, then grid_id ASC",
        "count": len(rows),
        "records": rows,
    }


def _overdue(
    data: LedgerData,
    matched_reports: list[MatchedReport],
    dispatches_by_report: dict[str, list[Dispatch]],
    disposals_by_dispatch: dict[str, list[Disposal]],
) -> dict[str, Any]:
    matched_by_report = {item.report.report_id: item for item in matched_reports}
    records: list[dict[str, Any]] = []
    evaluated_dispatch_ids: list[str] = []
    no_dispatch_report_ids: list[str] = []

    def add_record(
        *,
        case_type: str,
        case_id: str,
        item: MatchedReport,
        reason_code: str,
        due_at: datetime,
        evaluated_at: datetime,
        team_id: str | None,
        team_name: str,
        dispatch: Dispatch | None = None,
        disposal: Disposal | None = None,
    ) -> None:
        overdue_seconds = _seconds_between(due_at, evaluated_at)
        if overdue_seconds <= 0:
            return
        record: dict[str, Any] = {
            "case_id": case_id,
            "case_type": case_type,
            "reason_code": reason_code,
            "report_id": item.report.report_id,
            "facility_id": item.facility.facility_id,
            "grid_id": item.grid.grid_id,
            "district_id": item.grid.district_id,
            "district_name": item.grid.district_name,
            "hazard_type": item.report.hazard_type,
            "severity": item.report.severity,
            "team_id": team_id,
            "team_name": team_name,
            "due_at": format_timestamp(due_at),
            "evaluated_at": format_timestamp(evaluated_at),
            "overdue_seconds": overdue_seconds,
            "overdue_hours": _round(overdue_seconds / 3600.0, 3),
        }
        if dispatch is not None:
            record.update(
                {
                    "dispatch_id": dispatch.dispatch_id,
                    "source_record_id": dispatch.source_record_id,
                    "dispatched_at": format_timestamp(dispatch.dispatched_at),
                }
            )
        if disposal is not None:
            record.update(
                {
                    "disposal_id": disposal.disposal_id,
                    "disposal_source_record_id": disposal.source_record_id,
                    "completed_at": format_timestamp(disposal.completed_at),
                    "disposal_result": disposal.result,
                }
            )
        records.append(record)

    for dispatch in data.dispatches:
        item = matched_by_report.get(dispatch.report_id or "")
        if item is None:
            continue
        evaluated_dispatch_ids.append(dispatch.dispatch_id)
        due_at = data.policy.due_at(dispatch.dispatched_at, item.report.severity)
        disposals = disposals_by_dispatch.get(dispatch.dispatch_id, [])
        if disposals:
            completion = disposals[0]
            add_record(
                case_type="dispatch",
                case_id=f"DISPATCH:{dispatch.dispatch_id}",
                item=item,
                reason_code="LATE_COMPLETION",
                due_at=due_at,
                evaluated_at=completion.completed_at,
                team_id=dispatch.team_id,
                team_name=dispatch.team_name,
                dispatch=dispatch,
                disposal=completion,
            )
        else:
            add_record(
                case_type="dispatch",
                case_id=f"DISPATCH:{dispatch.dispatch_id}",
                item=item,
                reason_code="NO_DISPOSAL",
                due_at=due_at,
                evaluated_at=data.policy.settlement_at,
                team_id=dispatch.team_id,
                team_name=dispatch.team_name,
                dispatch=dispatch,
            )

    for item in matched_reports:
        if dispatches_by_report.get(item.report.report_id):
            continue
        no_dispatch_report_ids.append(item.report.report_id)
        due_at = data.policy.due_at(item.report.reported_at, item.report.severity)
        add_record(
            case_type="undispatched_report",
            case_id=f"REPORT:{item.report.report_id}",
            item=item,
            reason_code="NO_DISPATCH",
            due_at=due_at,
            evaluated_at=data.policy.settlement_at,
            team_id=None,
            team_name="未派单",
        )

    records.sort(key=lambda item: (item["due_at"], item["case_type"], item["case_id"]))
    return {
        "settlement_at": format_timestamp(data.policy.settlement_at),
        "evaluated_dispatch_count": len(evaluated_dispatch_ids),
        "no_dispatch_report_count": len(no_dispatch_report_ids),
        "no_dispatch_report_ids": sorted(no_dispatch_report_ids),
        "count": len(records),
        "sort_rule": "due_at ASC, then case_type ASC, then case_id ASC",
        "records": records,
    }


def _district_summary(
    data: LedgerData,
    matched_reports: list[MatchedReport],
    dispatches_by_report: dict[str, list[Dispatch]],
    disposals_by_dispatch: dict[str, list[Disposal]],
) -> dict[str, Any]:
    districts: dict[str, dict[str, Any]] = {}
    for grid in sorted(data.grids, key=lambda item: item.grid_id):
        districts.setdefault(
            grid.district_id,
            {
                "district_id": grid.district_id,
                "district_name": grid.district_name,
                "report_count": 0,
                "disposed_count": 0,
                "undisposed_count": 0,
                "overdue_disposed_count": 0,
                "overdue_undisposed_count": 0,
                "_disposed_seconds_sum": 0,
            },
        )

    for item in matched_reports:
        entry = districts[item.grid.district_id]
        entry["report_count"] += 1
        dispatches = dispatches_by_report.get(item.report.report_id, [])
        if not dispatches:
            due_at = data.policy.due_at(item.report.reported_at, item.report.severity)
            entry["undisposed_count"] += 1
            if data.policy.settlement_at > due_at:
                entry["overdue_undisposed_count"] += 1
            continue

        dispatch = dispatches[0]
        due_at = data.policy.due_at(dispatch.dispatched_at, item.report.severity)
        disposals = disposals_by_dispatch.get(dispatch.dispatch_id, [])
        if not disposals:
            entry["undisposed_count"] += 1
            if data.policy.settlement_at > due_at:
                entry["overdue_undisposed_count"] += 1
            continue

        completion = disposals[0]
        elapsed_seconds = max(0, _seconds_between(dispatch.dispatched_at, completion.completed_at))
        entry["disposed_count"] += 1
        entry["_disposed_seconds_sum"] += elapsed_seconds
        if completion.completed_at > due_at:
            entry["overdue_disposed_count"] += 1

    records: list[dict[str, Any]] = []
    for entry in sorted(districts.values(), key=lambda item: item["district_id"]):
        disposed_count = entry["disposed_count"]
        undisposed_count = entry["undisposed_count"]
        overdue_count = entry["overdue_disposed_count"] + entry["overdue_undisposed_count"]
        report_count = entry["report_count"]
        average_hours = (
            _round(entry["_disposed_seconds_sum"] / disposed_count / 3600.0, 3)
            if disposed_count
            else None
        )
        records.append(
            {
                "district_id": entry["district_id"],
                "district_name": entry["district_name"],
                "report_count": report_count,
                "disposed_count": disposed_count,
                "undisposed_count": undisposed_count,
                "overdue_disposed_count": entry["overdue_disposed_count"],
                "overdue_undisposed_count": entry["overdue_undisposed_count"],
                "overdue_count": overdue_count,
                "overdue_ratio": _round(overdue_count / report_count, 6) if report_count else 0.0,
                "avg_disposal_hours": average_hours,
                "avg_disposal_seconds": (
                    int(entry["_disposed_seconds_sum"] / disposed_count)
                    if disposed_count
                    else None
                ),
                "timeliness_basis": "earliest dispatched_at -> earliest completed_at",
                "undisposed_in_avg_disposal_hours": False,
            }
        )

    total_reports = sum(row["report_count"] for row in records)
    total_disposed = sum(row["disposed_count"] for row in records)
    total_undisposed = sum(row["undisposed_count"] for row in records)
    total_overdue = sum(row["overdue_count"] for row in records)
    return {
        "count": len(records),
        "totals": {
            "report_count": total_reports,
            "disposed_count": total_disposed,
            "undisposed_count": total_undisposed,
            "overdue_count": total_overdue,
            "overdue_ratio": _round(total_overdue / total_reports, 6)
            if total_reports
            else 0.0,
        },
        "records": records,
    }


def _facility_current_ledger(
    data: LedgerData,
    matched_reports: list[MatchedReport],
    dispatches_by_report: dict[str, list[Dispatch]],
    disposals_by_dispatch: dict[str, list[Disposal]],
) -> tuple[dict[str, Any], dict[str, Any]]:
    matched_by_report = {item.report.report_id: item for item in matched_reports}
    report_counts: Counter[str] = Counter()
    last_report: dict[str, MatchedReport] = {}
    events_by_facility: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for item in matched_reports:
        facility_id = item.facility.facility_id
        report_counts[facility_id] += 1
        previous = last_report.get(facility_id)
        if previous is None or (
            item.report.reported_at,
            item.report.report_id,
        ) > (
            previous.report.reported_at,
            previous.report.report_id,
        ):
            last_report[facility_id] = item
        events_by_facility[facility_id].append(
            {
                "at": item.report.reported_at,
                "order": 0,
                "record_id": item.report.report_id,
                "event_type": "report",
                "status": item.report.hazard_type,
                "report_id": item.report.report_id,
            }
        )

    for dispatch in data.dispatches:
        item = matched_by_report.get(dispatch.report_id or "")
        if item is None:
            continue
        for disposal in disposals_by_dispatch.get(dispatch.dispatch_id, []):
            status: str | None = None
            if disposal.result in RESOLUTION_RESULTS:
                status = "normal"
            elif disposal.result in NON_RESOLUTION_RESULTS:
                status = None
            events_by_facility[item.facility.facility_id].append(
                {
                    "at": disposal.completed_at,
                    "order": 1,
                    "record_id": disposal.disposal_id,
                    "event_type": "disposal",
                    "status": status,
                    "report_id": item.report.report_id,
                    "dispatch_id": dispatch.dispatch_id,
                    "disposal_id": disposal.disposal_id,
                }
            )

    current_rows: list[dict[str, Any]] = []
    pending_rows: list[dict[str, Any]] = []
    for facility in sorted(data.facilities, key=lambda item: item.facility_id):
        grid = data.grid_by_id.get(facility.grid_id)
        events = events_by_facility.get(facility.facility_id, [])
        events.sort(key=lambda event: (event["at"], event["order"], event["record_id"]))
        status = facility.initial_status
        status_event: dict[str, Any] | None = None
        for event in events:
            if event["status"] is not None:
                status = event["status"]
                status_event = event

        latest_report = last_report.get(facility.facility_id)
        latest_event = events[-1] if events else None
        latest_defect_report: MatchedReport | None = None
        for item in matched_reports:
            if (
                item.facility.facility_id == facility.facility_id
                and item.report.hazard_type in ("damaged", "missing")
            ):
                if latest_defect_report is None or (
                    item.report.reported_at,
                    item.report.report_id,
                ) > (
                    latest_defect_report.report.reported_at,
                    latest_defect_report.report.report_id,
                ):
                    latest_defect_report = item

        row: dict[str, Any] = {
            "facility_id": facility.facility_id,
            "facility_name": facility.facility_name,
            "facility_type": facility.facility_type,
            "grid_id": facility.grid_id,
            "district_id": grid.district_id if grid is not None else None,
            "district_name": grid.district_name if grid is not None else None,
            "initial_status": facility.initial_status,
            "current_status": status,
            "valid_report_count": report_counts[facility.facility_id],
            "last_report_id": latest_report.report.report_id if latest_report else None,
            "last_report_at": (
                format_timestamp(latest_report.report.reported_at) if latest_report else None
            ),
            "last_report_hazard_type": (
                latest_report.report.hazard_type if latest_report else None
            ),
            "status_source": (
                status_event["event_type"] if status_event is not None else "initial_status"
            ),
            "status_source_record_id": (
                status_event["record_id"] if status_event is not None else None
            ),
            "status_source_at": (
                format_timestamp(status_event["at"]) if status_event is not None else None
            ),
            "latest_event_type": latest_event["event_type"] if latest_event else None,
            "latest_event_record_id": latest_event["record_id"] if latest_event else None,
            "latest_event_at": (
                format_timestamp(latest_event["at"]) if latest_event else None
            ),
        }
        current_rows.append(row)

        if status not in ("damaged", "missing"):
            continue
        associated_dispatch: Dispatch | None = None
        associated_disposal: Disposal | None = None
        if latest_defect_report is not None:
            dispatches = dispatches_by_report.get(latest_defect_report.report.report_id, [])
            if dispatches:
                associated_dispatch = dispatches[0]
                disposals = disposals_by_dispatch.get(associated_dispatch.dispatch_id, [])
                if disposals:
                    associated_disposal = disposals[0]

        if associated_dispatch is None:
            work_status = "no_dispatch"
        elif associated_disposal is None:
            work_status = "awaiting_disposal"
        elif associated_disposal.result in RESOLUTION_RESULTS:
            work_status = "resolved_but_superseded"
        else:
            work_status = "disposal_unresolved"

        pending_rows.append(
            {
                "facility_id": facility.facility_id,
                "facility_name": facility.facility_name,
                "facility_type": facility.facility_type,
                "grid_id": facility.grid_id,
                "district_id": grid.district_id if grid is not None else None,
                "status": status,
                "valid_report_count": report_counts[facility.facility_id],
                "latest_defect_report_id": (
                    latest_defect_report.report.report_id
                    if latest_defect_report is not None
                    else None
                ),
                "latest_defect_reported_at": (
                    format_timestamp(latest_defect_report.report.reported_at)
                    if latest_defect_report is not None
                    else None
                ),
                "severity": (
                    latest_defect_report.report.severity
                    if latest_defect_report is not None
                    else None
                ),
                "dispatch_id": (
                    associated_dispatch.dispatch_id if associated_dispatch is not None else None
                ),
                "disposal_id": (
                    associated_disposal.disposal_id if associated_disposal is not None else None
                ),
                "work_status": work_status,
            }
        )

    return (
        {
            "count": len(current_rows),
            "records": current_rows,
        },
        {
            "count": len(pending_rows),
            "records": pending_rows,
        },
    )


def _reconciliation(
    data: LedgerData,
    matched_reports: list[MatchedReport],
) -> dict[str, Any]:
    matched_by_report = {item.report.report_id: item for item in matched_reports}
    grid_rows: dict[str, dict[str, Any]] = {}

    def ensure_row(grid_id: str | None) -> dict[str, Any]:
        key = grid_id if grid_id is not None else UNASSIGNED_GRID_ID
        if key not in grid_rows:
            grid = data.grid_by_id.get(grid_id) if grid_id is not None else None
            grid_rows[key] = {
                "grid_id": key,
                "district_id": grid.district_id if grid is not None else "UNASSIGNED",
                "district_name": (
                    grid.district_name if grid is not None else "无法归入路格"
                ),
                "report_count": 0,
                "dispatch_count": 0,
                "disposal_count": 0,
                "_dispatches": [],
                "_disposals": [],
                "_missing_dispatches": [],
                "_extra_dispatches": [],
                "_missing_disposals": [],
                "_extra_disposals": [],
            }
        return grid_rows[key]

    for grid in data.grids:
        ensure_row(grid.grid_id)
    for item in matched_reports:
        ensure_row(item.grid.grid_id)["report_count"] += 1

    dispatch_effective_grid: dict[str, str] = {}
    for dispatch in data.dispatches:
        item = matched_by_report.get(dispatch.report_id or "")
        if item is not None:
            grid_id = item.grid.grid_id
            extra_reason: str | None = None
        else:
            grid_id = dispatch.grid_id if dispatch.grid_id in data.grid_by_id else None
            if dispatch.report_id is None:
                extra_reason = "MISSING_REPORT_REFERENCE"
            elif dispatch.report_id in data.report_by_id:
                extra_reason = "REPORT_UNMATCHED"
            else:
                extra_reason = "UNKNOWN_REPORT"
        row = ensure_row(grid_id)
        row["dispatch_count"] += 1
        row["_dispatches"].append(dispatch)
        dispatch_effective_grid[dispatch.dispatch_id] = row["grid_id"]
        if item is None and extra_reason is not None:
            row["_extra_dispatches"].append(
                {
                    **_dispatch_output_fields(dispatch),
                    "effective_grid_id": row["grid_id"],
                    "reason_code": extra_reason,
                }
            )

    for grid_id, row in grid_rows.items():
        report_ids = {
            item.report.report_id
            for item in matched_reports
            if item.grid.grid_id == grid_id
        }
        dispatch_counts = Counter(
            dispatch.report_id
            for dispatch in row["_dispatches"]
            if dispatch.report_id in report_ids
        )
        expected = row["report_count"]
        missing = 0
        canonical_dispatches = 0
        for report_id in sorted(report_ids):
            item = matched_by_report[report_id]
            linked = [d for d in row["_dispatches"] if d.report_id == report_id]
            linked.sort(key=lambda dispatch: (dispatch.dispatched_at, dispatch.dispatch_id))
            if not linked:
                missing += 1
                row["_missing_dispatches"].append(
                    {
                        "report_id": item.report.report_id,
                        "facility_id": item.facility.facility_id,
                        "grid_id": item.grid.grid_id,
                        "reported_at": format_timestamp(item.report.reported_at),
                        "severity": item.report.severity,
                        "reason_code": "NO_DISPATCH",
                    }
                )
                continue
            canonical_dispatches += 1
            for extra in linked[1:]:
                row["_extra_dispatches"].append(
                    {
                        **_dispatch_output_fields(extra),
                        "effective_grid_id": row["grid_id"],
                        "reason_code": "DUPLICATE_DISPATCH",
                    }
                )

        actual = row["dispatch_count"]
        extras = len(row["_extra_dispatches"])
        difference = actual - expected
        if difference != extras - missing:
            raise AssertionError(
                f"dispatch reconciliation invariant failed for {grid_id}: "
                f"diff={difference}, extras={extras}, missing={missing}"
            )
        row["_report_to_dispatch"] = {
            "expected": expected,
            "actual": actual,
            "difference": difference,
            "missing_records": sorted(
                row["_missing_dispatches"], key=lambda item: item["report_id"]
            ),
            "extra_records": sorted(
                row["_extra_dispatches"],
                key=lambda item: (item.get("dispatch_id") or "", item.get("source_record_id") or ""),
            ),
        }

    disposal_effective_grid: dict[str, str] = {}
    for disposal in data.disposals:
        if disposal.dispatch_id in dispatch_effective_grid:
            grid_id = dispatch_effective_grid[disposal.dispatch_id]
            extra_reason = None
            linked_dispatch = data.dispatch_by_id.get(disposal.dispatch_id)
        else:
            grid_id = disposal.grid_id if disposal.grid_id in data.grid_by_id else None
            linked_dispatch = None
            if disposal.dispatch_id is None:
                extra_reason = "MISSING_DISPATCH_REFERENCE"
            elif disposal.dispatch_id in data.dispatch_by_id:
                extra_reason = "DISPATCH_NOT_ATTRIBUTABLE"
            else:
                extra_reason = "UNKNOWN_DISPATCH"
        row = ensure_row(grid_id)
        row["disposal_count"] += 1
        row["_disposals"].append(disposal)
        disposal_effective_grid[disposal.disposal_id] = row["grid_id"]
        if extra_reason is not None:
            extra_record = {
                **_disposal_output_fields(disposal),
                "effective_grid_id": row["grid_id"],
                "reason_code": extra_reason,
            }
            if linked_dispatch is not None:
                extra_record["linked_dispatch_source_record_id"] = (
                    linked_dispatch.source_record_id
                )
            row["_extra_disposals"].append(extra_record)

    for grid_id, row in grid_rows.items():
        row_dispatches = {
            dispatch.dispatch_id for dispatch in row["_dispatches"]
        }
        expected = row["dispatch_count"]
        missing = 0
        canonical_disposals = 0
        for dispatch_id in sorted(row_dispatches, key=lambda value: value or ""):
            linked = [d for d in row["_disposals"] if d.dispatch_id == dispatch_id]
            linked.sort(key=lambda disposal: (disposal.completed_at, disposal.disposal_id))
            dispatch = data.dispatch_by_id.get(dispatch_id or "")
            if not linked:
                missing += 1
                missing_record: dict[str, Any] = {
                    "dispatch_id": dispatch_id,
                    "reason_code": "NO_DISPOSAL",
                    "effective_grid_id": row["grid_id"],
                }
                if dispatch is not None:
                    missing_record.update(
                        {
                            "source_record_id": dispatch.source_record_id,
                            "report_id": dispatch.report_id,
                            "dispatched_at": format_timestamp(dispatch.dispatched_at),
                            "team_id": dispatch.team_id,
                            "team_name": dispatch.team_name,
                        }
                    )
                row["_missing_disposals"].append(missing_record)
                continue
            canonical_disposals += 1
            for extra in linked[1:]:
                row["_extra_disposals"].append(
                    {
                        **_disposal_output_fields(extra),
                        "effective_grid_id": row["grid_id"],
                        "reason_code": "DUPLICATE_DISPOSAL",
                    }
                )

        actual = row["disposal_count"]
        extras = len(row["_extra_disposals"])
        difference = actual - expected
        if difference != extras - missing:
            raise AssertionError(
                f"disposal reconciliation invariant failed for {grid_id}: "
                f"diff={difference}, extras={extras}, missing={missing}"
            )
        row["_dispatch_to_disposal"] = {
            "expected": expected,
            "actual": actual,
            "difference": difference,
            "missing_records": sorted(
                row["_missing_disposals"], key=lambda item: item.get("dispatch_id") or ""
            ),
            "extra_records": sorted(
                row["_extra_disposals"],
                key=lambda item: (item.get("disposal_id") or "", item.get("source_record_id") or ""),
            ),
        }

    rows: list[dict[str, Any]] = []
    for grid_id in sorted(grid_rows):
        row = grid_rows[grid_id]
        report_to_dispatch = row["_report_to_dispatch"]
        dispatch_to_disposal = row["_dispatch_to_disposal"]
        rows.append(
            {
                "grid_id": row["grid_id"],
                "district_id": row["district_id"],
                "district_name": row["district_name"],
                "report_count": row["report_count"],
                "dispatch_count": row["dispatch_count"],
                "disposal_count": row["disposal_count"],
                "report_to_dispatch": report_to_dispatch,
                "dispatch_to_disposal": dispatch_to_disposal,
                "balanced": (
                    report_to_dispatch["difference"] == 0
                    and dispatch_to_disposal["difference"] == 0
                    and not report_to_dispatch["missing_records"]
                    and not report_to_dispatch["extra_records"]
                    and not dispatch_to_disposal["missing_records"]
                    and not dispatch_to_disposal["extra_records"]
                ),
            }
        )

    def transition_totals(rows: list[dict[str, Any]], key: str) -> dict[str, Any]:
        expected = sum(row[key]["expected"] for row in rows)
        actual = sum(row[key]["actual"] for row in rows)
        missing_count = sum(len(row[key]["missing_records"]) for row in rows)
        extra_count = sum(len(row[key]["extra_records"]) for row in rows)
        return {
            "expected": expected,
            "actual": actual,
            "difference": actual - expected,
            "missing_count": missing_count,
            "extra_count": extra_count,
            "balanced": (
                actual == expected
                and missing_count == 0
                and extra_count == 0
            ),
        }

    totals = {
        "report_count": sum(row["report_count"] for row in rows),
        "dispatch_count": sum(row["dispatch_count"] for row in rows),
        "disposal_count": sum(row["disposal_count"] for row in rows),
        "report_to_dispatch": transition_totals(rows, "report_to_dispatch"),
        "dispatch_to_disposal": transition_totals(rows, "dispatch_to_disposal"),
        "balanced": all(row["balanced"] for row in rows),
    }
    return {
        "unmatched_reports_excluded": True,
        "unassigned_grid_id": UNASSIGNED_GRID_ID,
        "count": len(rows),
        "totals": totals,
        "records": rows,
    }


def analyze_ledger(data: LedgerData) -> dict[str, Any]:
    """Run all calculations from a validated ledger snapshot."""

    matched_reports, unmatched_reports = _match_reports(data)
    dispatches_by_report, disposals_by_dispatch = _build_dispatch_indexes(data)
    facility_current, pending_facilities = _facility_current_ledger(
        data, matched_reports, dispatches_by_report, disposals_by_dispatch
    )
    overdue = _overdue(
        data, matched_reports, dispatches_by_report, disposals_by_dispatch
    )
    district_summary = _district_summary(
        data, matched_reports, dispatches_by_report, disposals_by_dispatch
    )
    reconciliation = _reconciliation(data, matched_reports)
    high_incidence = _high_incidence(data, matched_reports)

    return {
        "run_summary": {
            "settlement_at": format_timestamp(data.policy.settlement_at),
            "road_grid_count": len(data.grids),
            "facility_count": len(data.facilities),
            "input_report_count": len(data.reports),
            "valid_report_count": len(matched_reports),
            "unmatched_report_count": len(unmatched_reports),
            "dispatch_count": len(data.dispatches),
            "disposal_count": len(data.disposals),
            "overdue_count": overdue["count"],
            "pending_facility_count": pending_facilities["count"],
            "conservation_balanced": all(
                row["balanced"] for row in reconciliation["records"]
            ),
        },
        "unmatched_reports": {
            "count": len(unmatched_reports),
            "records": unmatched_reports,
        },
        "high_incidence_grids": high_incidence,
        "overdue_cases": overdue,
        "reconciliation": reconciliation,
        "district_summary": district_summary,
        "facility_current_ledger": facility_current,
        "pending_facilities": pending_facilities,
    }
