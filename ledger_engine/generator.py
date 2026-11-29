"""Fixed-seed sample generation for repeatable ledger checks."""

from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping

from .model import format_timestamp


UTC = timezone.utc
DEFAULT_SEED = 20261130
BASE_TIME = datetime(2026, 11, 27, 0, 0, 0, tzinfo=UTC)
SETTLEMENT_AT = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)

DISTRICTS = (
    ("D01", "东城辖区"),
    ("D02", "西城辖区"),
    ("D03", "南湖辖区"),
    ("D04", "北站辖区"),
)
HAZARDS = ("damaged", "missing", "settled")
TEAMS = (
    ("T01", "市政一班"),
    ("T02", "市政二班"),
    ("T03", "桥涵抢修班"),
    ("T04", "夜间应急班"),
)


def _iso(value: datetime) -> str:
    return format_timestamp(value)


def _add_hours(value: datetime, hours: float) -> datetime:
    return value + timedelta(hours=hours)


def _score_components(raw: Mapping[str, Any], policy: Mapping[str, Any]) -> dict[str, int]:
    grids = raw["road_grids"]
    facilities = {row["facility_id"]: row for row in raw["facilities"]}
    valid_reports = []
    grid_ids = {row["grid_id"] for row in grids}
    for report in raw["reports"]:
        facility = facilities.get(report.get("facility_id"))
        if (
            facility is not None
            and facility["grid_id"] in grid_ids
            and report.get("reported_grid_id") == facility["grid_id"]
        ):
            valid_reports.append((facility["grid_id"], report["severity"]))
    weights = policy["high_incidence_weights"]
    components: dict[str, int] = {}
    for grid in grids:
        report_count = sum(1 for grid_id, _ in valid_reports if grid_id == grid["grid_id"])
        severity_score = sum(
            severity for grid_id, severity in valid_reports if grid_id == grid["grid_id"]
        )
        components[grid["grid_id"]] = (
            weights["report_count"] * report_count
            + weights["severity_score"] * severity_score
        )
    return components


def generate_sample(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    """Return a deterministic raw ledger plus local changes."""

    rng = random.Random(seed)

    road_grids: list[dict[str, Any]] = []
    for district_index, (district_id, district_name) in enumerate(DISTRICTS):
        for local_index in range(1, 4):
            grid_number = district_index * 3 + local_index
            road_grids.append(
                {
                    "grid_id": f"G{grid_number:02d}",
                    "district_id": district_id,
                    "district_name": district_name,
                    "grid_name": f"{district_name}-{local_index}号路格",
                    "historical_hazard_count": rng.randint(1, 7),
                }
            )

    facilities: list[dict[str, Any]] = []
    facility_grids: dict[str, str] = {}
    for grid_index, grid in enumerate(road_grids, start=1):
        for suffix in range(1, 3):
            facility_number = (grid_index - 1) * 2 + suffix
            facility_id = f"F{facility_number:03d}"
            facility_grids[facility_id] = grid["grid_id"]
            facilities.append(
                {
                    "facility_id": facility_id,
                    "facility_name": (
                        f"{grid['grid_name']}-井盖{suffix}"
                        if suffix == 1
                        else f"{grid['grid_name']}-附属设施{suffix}"
                    ),
                    "facility_type": "manhole_cover" if suffix == 1 else "ancillary",
                    "grid_id": grid["grid_id"],
                    "initial_status": "normal",
                }
            )

    # One facility starts damaged with no report, exercising the initial ledger state.
    facilities[-1]["initial_status"] = "damaged"

    reports: list[dict[str, Any]] = []
    report_number = 0

    def add_report(
        *,
        facility_id: str | None,
        reported_grid_id: str | None,
        hazard_type: str,
        severity: int,
        reported_at: datetime,
        inspector_id: str,
    ) -> dict[str, Any]:
        nonlocal report_number
        report_number += 1
        report = {
            "report_id": f"R{report_number:03d}",
            "facility_id": facility_id,
            "reported_grid_id": reported_grid_id,
            "hazard_type": hazard_type,
            "severity": severity,
            "reported_at": _iso(reported_at),
            "inspector_id": inspector_id,
        }
        reports.append(report)
        return report

    # Every grid receives deterministic coverage before random cross-grid reports.
    for grid_index, grid in enumerate(road_grids):
        grid_facilities = [
            facility["facility_id"]
            for facility in facilities
            if facility["grid_id"] == grid["grid_id"]
        ]
        for offset in range(2):
            facility_id = grid_facilities[offset]
            add_report(
                facility_id=facility_id,
                reported_grid_id=grid["grid_id"],
                hazard_type=HAZARDS[(grid_index + offset) % len(HAZARDS)],
                severity=1 + ((grid_index + offset * 2) % 4),
                reported_at=BASE_TIME + timedelta(hours=grid_index * 4 + offset * 2 + 1),
                inspector_id=f"I{(grid_index % 5) + 1:02d}",
            )

    # Random valid reports, including repeated reports for the same facility.
    for index in range(28):
        facility = rng.choice(facilities)
        reported_at = BASE_TIME + timedelta(
            hours=rng.randint(0, 60), minutes=rng.choice((0, 10, 20, 30, 40, 50))
        )
        add_report(
            facility_id=facility["facility_id"],
            reported_grid_id=facility["grid_id"],
            hazard_type=rng.choice(HAZARDS),
            severity=rng.randint(1, 4),
            reported_at=reported_at,
            inspector_id=f"I{rng.randint(1, 7):02d}",
        )

    # Deliberate repeated reports for one facility. The latest report wins in the
    # facility current ledger, while both remain in grid history totals.
    repeat_facility_id = facilities[4]["facility_id"]
    repeat_grid_id = facility_grids[repeat_facility_id]
    add_report(
        facility_id=repeat_facility_id,
        reported_grid_id=repeat_grid_id,
        hazard_type="damaged",
        severity=3,
        reported_at=BASE_TIME + timedelta(hours=49),
        inspector_id="I03",
    )
    add_report(
        facility_id=repeat_facility_id,
        reported_grid_id=repeat_grid_id,
        hazard_type="missing",
        severity=4,
        reported_at=BASE_TIME + timedelta(hours=57),
        inspector_id="I03",
    )

    # Unmatched boundaries: missing facility id, unknown facility, grid mismatch.
    add_report(
        facility_id=None,
        reported_grid_id="G01",
        hazard_type="damaged",
        severity=2,
        reported_at=BASE_TIME + timedelta(hours=52),
        inspector_id="I08",
    )
    add_report(
        facility_id="",
        reported_grid_id="G02",
        hazard_type="missing",
        severity=3,
        reported_at=BASE_TIME + timedelta(hours=53),
        inspector_id="I08",
    )
    add_report(
        facility_id="F-NOT-FOUND",
        reported_grid_id="G03",
        hazard_type="settled",
        severity=1,
        reported_at=BASE_TIME + timedelta(hours=54),
        inspector_id="I09",
    )
    mismatch_facility = facilities[6]
    add_report(
        facility_id=mismatch_facility["facility_id"],
        reported_grid_id="G12",
        hazard_type="damaged",
        severity=4,
        reported_at=BASE_TIME + timedelta(hours=55),
        inspector_id="I09",
    )
    add_report(
        facility_id="F-NOT-FOUND-2",
        reported_grid_id="G11",
        hazard_type="damaged",
        severity=2,
        reported_at=BASE_TIME + timedelta(hours=58),
        inspector_id="I10",
    )

    reports.sort(key=lambda row: (row["reported_at"], row["report_id"]))
    for index, report in enumerate(reports, start=1):
        report["report_id"] = f"R{index:03d}"

    grid_ids = {row["grid_id"] for row in road_grids}
    facility_rows = {row["facility_id"]: row for row in facilities}
    valid_reports = [
        report
        for report in reports
        if report.get("facility_id") in facility_rows
        and facility_rows[report["facility_id"]]["grid_id"] in grid_ids
        and report.get("reported_grid_id") == facility_rows[report["facility_id"]]["grid_id"]
    ]

    dispatches: list[dict[str, Any]] = []
    disposals: list[dict[str, Any]] = []
    dispatch_number = 0
    disposal_number = 0

    # Keep several reports without a dispatch and several dispatches without a
    # disposal. Both are required for the conservation and overdue checks.
    forced_no_dispatch = {valid_reports[3]["report_id"], valid_reports[11]["report_id"]}
    forced_no_disposal = {valid_reports[5]["report_id"], valid_reports[17]["report_id"]}
    no_dispatch_report_ids: list[str] = []

    for index, report in enumerate(valid_reports):
        if report["report_id"] in forced_no_dispatch:
            no_dispatch_report_ids.append(report["report_id"])
            continue
        facility = facility_rows[report["facility_id"]]
        team = TEAMS[index % len(TEAMS)]
        report_time = datetime.fromisoformat(report["reported_at"].replace("Z", "+00:00"))
        dispatch_time = _add_hours(report_time, 2 + (index % 6))
        dispatch_number += 1
        dispatch_id = f"P{dispatch_number:03d}"
        dispatches.append(
            {
                "dispatch_id": dispatch_id,
                "source_record_id": f"WORK-{seed}-{dispatch_number:03d}",
                "report_id": report["report_id"],
                "grid_id": facility["grid_id"],
                "team_id": team[0],
                "team_name": team[1],
                "dispatched_at": _iso(dispatch_time),
            }
        )
        if report["report_id"] in forced_no_disposal:
            continue
        completion_time = _add_hours(dispatch_time, 4 + (index * 5) % 37)
        if completion_time >= SETTLEMENT_AT:
            completion_time = SETTLEMENT_AT - timedelta(hours=2 + index % 4)
        disposal_number += 1
        result = "unresolved" if index % 9 == 0 else ("replaced" if index % 5 == 0 else "repaired")
        disposals.append(
            {
                "disposal_id": f"C{disposal_number:03d}",
                "source_record_id": f"FILL-{seed}-{disposal_number:03d}",
                "dispatch_id": dispatch_id,
                "grid_id": facility["grid_id"],
                "completed_at": _iso(completion_time),
                "result": result,
                "team_id": team[0],
                "team_name": team[1],
            }
        )

    # Duplicate dispatch for a valid report: one canonical plus one extra source.
    duplicate_target = valid_reports[-1]
    duplicate_facility = facility_rows[duplicate_target["facility_id"]]
    dispatch_number += 1
    dispatches.append(
        {
            "dispatch_id": f"P{dispatch_number:03d}",
            "source_record_id": f"WORK-{seed}-DUP-{dispatch_number:03d}",
            "report_id": duplicate_target["report_id"],
            "grid_id": duplicate_facility["grid_id"],
            "team_id": "T04",
            "team_name": "夜间应急班",
            "dispatched_at": _iso(
                datetime.fromisoformat(duplicate_target["reported_at"].replace("Z", "+00:00"))
                + timedelta(hours=1)
            ),
        }
    )

    # Dispatch with no matching report: an extra record attributed by its declared grid.
    dispatch_number += 1
    dispatches.append(
        {
            "dispatch_id": f"P{dispatch_number:03d}",
            "source_record_id": f"WORK-{seed}-ORPHAN-{dispatch_number:03d}",
            "report_id": "R-NOT-FOUND",
            "grid_id": "G04",
            "team_id": "T02",
            "team_name": "市政二班",
            "dispatched_at": _iso(BASE_TIME + timedelta(hours=58)),
        }
    )

    # A duplicate disposal exercises record-level extra-disposal localization.
    duplicate_disposal_target = disposals[-1]
    disposal_number += 1
    disposals.append(
        {
            "disposal_id": f"C{disposal_number:03d}",
            "source_record_id": f"FILL-{seed}-DUP-{disposal_number:03d}",
            "dispatch_id": duplicate_disposal_target["dispatch_id"],
            "grid_id": duplicate_disposal_target["grid_id"],
            "completed_at": duplicate_disposal_target["completed_at"],
            "result": duplicate_disposal_target["result"],
            "team_id": duplicate_disposal_target["team_id"],
            "team_name": duplicate_disposal_target["team_name"],
        }
    )

    # Sorting is presentation-only. Keep the externally meaningful dispatch and
    # disposal identifiers stable so backfill references cannot drift.
    dispatches.sort(key=lambda row: (row["dispatched_at"], row["dispatch_id"]))
    disposals.sort(key=lambda row: (row["completed_at"], row["disposal_id"]))

    # Identify missing disposals directly from the final records.
    disposed_dispatch_ids = {disposal["dispatch_id"] for disposal in disposals}
    valid_report_ids = {report["report_id"] for report in valid_reports}
    no_disposal_dispatch_ids = [
        dispatch["dispatch_id"]
        for dispatch in dispatches
        if dispatch["report_id"] in valid_report_ids
        and dispatch["dispatch_id"] not in disposed_dispatch_ids
    ]

    policy = {
        "settlement_at": _iso(SETTLEMENT_AT),
        "sla_hours_by_severity": {"1": 72, "2": 48, "3": 24, "4": 12},
        "high_incidence_weights": {
            "report_count": 3,
            "severity_score": 2,
            "historical_hazard_count": 1,
        },
    }

    # Force a score tie between G01 and G02. Ties are still ordered by grid id.
    components = _score_components(
        {
            "road_grids": road_grids,
            "facilities": facilities,
            "reports": reports,
        },
        policy,
    )
    tie_ids = ("G01", "G02")
    tie_floor = rng.randint(1, 4)
    left = components[tie_ids[0]]
    right = components[tie_ids[1]]
    adjusted = {
        tie_ids[0]: tie_floor + max(0, right - left),
        tie_ids[1]: tie_floor + max(0, left - right),
    }
    for grid in road_grids:
        if grid["grid_id"] in adjusted:
            grid["historical_hazard_count"] = adjusted[grid["grid_id"]]

    # A report missing a dispatch is repaired by an upserted dispatch in the
    # local-change sample.
    change_targets = sorted(
        [
            report
            for report in valid_reports
            if report["report_id"] in no_dispatch_report_ids
        ],
        key=lambda report: report["report_id"],
    )
    dispatch_change_target = change_targets[0]
    dispatch_change_facility = facility_rows[dispatch_change_target["facility_id"]]
    changed_dispatch_number = len(dispatches) + 1
    changed_dispatch_id = f"P{changed_dispatch_number:03d}"
    report_time = datetime.fromisoformat(
        dispatch_change_target["reported_at"].replace("Z", "+00:00")
    )
    change_dispatch = {
        "dispatch_id": changed_dispatch_id,
        "source_record_id": f"WORK-{seed}-CHANGE-{changed_dispatch_number:03d}",
        "report_id": dispatch_change_target["report_id"],
        "grid_id": dispatch_change_facility["grid_id"],
        "team_id": "T03",
        "team_name": "桥涵抢修班",
        "dispatched_at": _iso(report_time + timedelta(hours=3)),
    }

    facility_move = facilities[8]
    old_grid = facility_move["grid_id"]
    destination_grid = road_grids[10]["grid_id"]
    if destination_grid == old_grid:
        destination_grid = road_grids[9]["grid_id"]

    grid_history_target = road_grids[2]  # G03
    dispatch_update_target = (
        no_disposal_dispatch_ids[0]
        if no_disposal_dispatch_ids
        else dispatches[0]["dispatch_id"]
    )
    dispatch_update_record = next(
        dispatch for dispatch in dispatches if dispatch["dispatch_id"] == dispatch_update_target
    )
    updated_at = (
        datetime.fromisoformat(dispatch_update_record["dispatched_at"].replace("Z", "+00:00"))
        - timedelta(hours=6)
    )
    changes: list[dict[str, Any]] = [
        {
            "change_id": "CHG-GRID-G03-HISTORY",
            "type": "update_grid",
            "grid_id": grid_history_target["grid_id"],
            "set": {"historical_hazard_count": grid_history_target["historical_hazard_count"] + 4},
        },
        {
            "change_id": "CHG-FACILITY-F009-GRID",
            "type": "update_facility",
            "facility_id": facility_move["facility_id"],
            "set": {"grid_id": destination_grid},
        },
        {
            "change_id": "CHG-DISPATCH-P-TEAM-TIME",
            "type": "update_dispatch",
            "dispatch_id": dispatch_update_target,
            "set": {
                "team_id": "T04",
                "team_name": "夜间应急班",
                "dispatched_at": _iso(updated_at),
            },
        },
        {
            "change_id": "CHG-DISPATCH-ADD-MISSING",
            "type": "upsert_dispatch",
            "record": change_dispatch,
        },
    ]

    sample_manifest = {
        "seed": seed,
        "baseline_time": _iso(SETTLEMENT_AT),
        "settlement_at": _iso(SETTLEMENT_AT),
        "counts": {
            "road_grids": len(road_grids),
            "facilities": len(facilities),
            "reports": len(reports),
            "valid_reports": len(valid_reports),
            "dispatches": len(dispatches),
            "disposals": len(disposals),
            "local_changes": len(changes),
        },
        "expected_edge_cases": {
            "tie_grid_ids": list(tie_ids),
            "tie_score": components[tie_ids[0]]
            + policy["high_incidence_weights"]["historical_hazard_count"]
            * adjusted[tie_ids[0]],
            "no_dispatch_report_ids": sorted(no_dispatch_report_ids),
            "no_disposal_dispatch_ids": sorted(no_disposal_dispatch_ids),
            "unmatched_report_ids": [
                report["report_id"] for report in reports if report not in valid_reports
            ],
            "facility_move": {
                "facility_id": facility_move["facility_id"],
                "from_grid_id": old_grid,
                "to_grid_id": destination_grid,
            },
            "dispatch_added_for_report_id": dispatch_change_target["report_id"],
            "duplicate_dispatch_source_ids": [
                dispatch["source_record_id"]
                for dispatch in dispatches
                if "-DUP-" in dispatch["source_record_id"]
            ],
            "orphan_dispatch_source_ids": [
                dispatch["source_record_id"]
                for dispatch in dispatches
                if "-ORPHAN-" in dispatch["source_record_id"]
            ],
        },
    }

    return {
        "road_grids": road_grids,
        "facilities": facilities,
        "reports": reports,
        "dispatches": dispatches,
        "disposals": disposals,
        "policy": policy,
        "changes": changes,
        "sample_manifest": sample_manifest,
    }
