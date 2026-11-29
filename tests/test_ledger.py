from __future__ import annotations

import copy
import json
import unittest

from ledger_engine.analysis import analyze_ledger
from ledger_engine.changes import IncrementalLedger, apply_changes
from ledger_engine.generator import DEFAULT_SEED, generate_sample
from ledger_engine.model import ValidationError, parse_ledger


def fixture() -> dict:
    return {
        "policy": {
            "settlement_at": "2026-01-05T00:00:00Z",
            "sla_hours_by_severity": {"1": 72, "2": 48, "3": 24, "4": 12},
            "high_incidence_weights": {
                "report_count": 3,
                "severity_score": 2,
                "historical_hazard_count": 1,
            },
        },
        "road_grids": [
            {
                "grid_id": "G01",
                "district_id": "D01",
                "district_name": "东区",
                "grid_name": "东区一号格",
                "historical_hazard_count": 1,
            },
            {
                "grid_id": "G02",
                "district_id": "D01",
                "district_name": "东区",
                "grid_name": "东区二号格",
                "historical_hazard_count": 14,
            },
            {
                "grid_id": "G03",
                "district_id": "D02",
                "district_name": "西区",
                "grid_name": "西区一号格",
                "historical_hazard_count": 1,
            },
        ],
        "facilities": [
            {
                "facility_id": "F01",
                "facility_name": "井盖甲",
                "facility_type": "manhole_cover",
                "grid_id": "G01",
                "initial_status": "normal",
            },
            {
                "facility_id": "F02",
                "facility_name": "井盖乙",
                "facility_type": "manhole_cover",
                "grid_id": "G01",
                "initial_status": "normal",
            },
            {
                "facility_id": "F03",
                "facility_name": "井盖丙",
                "facility_type": "manhole_cover",
                "grid_id": "G02",
                "initial_status": "normal",
            },
            {
                "facility_id": "F04",
                "facility_name": "附属丁",
                "facility_type": "ancillary",
                "grid_id": "G03",
                "initial_status": "normal",
            },
        ],
        "reports": [
            {
                "report_id": "R001",
                "facility_id": "F01",
                "reported_grid_id": "G01",
                "hazard_type": "damaged",
                "severity": 4,
                "reported_at": "2026-01-01T00:00:00Z",
                "inspector_id": "I1",
            },
            {
                "report_id": "R002",
                "facility_id": "F01",
                "reported_grid_id": "G01",
                "hazard_type": "missing",
                "severity": 2,
                "reported_at": "2026-01-01T06:00:00Z",
                "inspector_id": "I1",
            },
            {
                "report_id": "R003",
                "facility_id": "F03",
                "reported_grid_id": "G02",
                "hazard_type": "damaged",
                "severity": 1,
                "reported_at": "2026-01-02T00:00:00Z",
                "inspector_id": "I2",
            },
            {
                "report_id": "R004",
                "reported_grid_id": "G01",
                "hazard_type": "damaged",
                "severity": 3,
                "reported_at": "2026-01-02T03:00:00Z",
                "inspector_id": "I2",
            },
            {
                "report_id": "R005",
                "facility_id": "F-NOT-FOUND",
                "reported_grid_id": "G02",
                "hazard_type": "missing",
                "severity": 2,
                "reported_at": "2026-01-02T04:00:00Z",
                "inspector_id": "I2",
            },
            {
                "report_id": "R006",
                "facility_id": "F02",
                "reported_grid_id": "G02",
                "hazard_type": "settled",
                "severity": 1,
                "reported_at": "2026-01-02T05:00:00Z",
                "inspector_id": "I2",
            },
            {
                "report_id": "R007",
                "facility_id": "F04",
                "reported_grid_id": "G03",
                "hazard_type": "settled",
                "severity": 3,
                "reported_at": "2026-01-03T00:00:00Z",
                "inspector_id": "I3",
            },
        ],
        "dispatches": [
            {
                "dispatch_id": "P001",
                "source_record_id": "SOURCE-P001",
                "report_id": "R001",
                "grid_id": "G01",
                "team_id": "T1",
                "team_name": "一班",
                "dispatched_at": "2026-01-01T02:00:00Z",
            },
            {
                "dispatch_id": "P002",
                "source_record_id": "SOURCE-P002",
                "report_id": "R002",
                "grid_id": "G01",
                "team_id": "T2",
                "team_name": "二班",
                "dispatched_at": "2026-01-01T08:00:00Z",
            },
            {
                "dispatch_id": "P003",
                "source_record_id": "SOURCE-P003",
                "report_id": "R003",
                "grid_id": "G02",
                "team_id": "T1",
                "team_name": "一班",
                "dispatched_at": "2026-01-02T12:00:00Z",
            },
            {
                "dispatch_id": "P004",
                "source_record_id": "SOURCE-DUP-P004",
                "report_id": "R001",
                "grid_id": "G01",
                "team_id": "T3",
                "team_name": "三班",
                "dispatched_at": "2026-01-01T03:00:00Z",
            },
            {
                "dispatch_id": "P005",
                "source_record_id": "SOURCE-ORPHAN-P005",
                "report_id": "R-NOT-FOUND",
                "grid_id": "G03",
                "team_id": "T4",
                "team_name": "四班",
                "dispatched_at": "2026-01-03T01:00:00Z",
            },
        ],
        "disposals": [
            {
                "disposal_id": "C001",
                "source_record_id": "FILL-C001",
                "dispatch_id": "P001",
                "grid_id": "G01",
                "completed_at": "2026-01-01T05:00:00Z",
                "result": "repaired",
                "team_id": "T1",
                "team_name": "一班",
            },
            {
                "disposal_id": "C002",
                "source_record_id": "FILL-C002",
                "dispatch_id": "P002",
                "grid_id": "G01",
                "completed_at": "2026-01-01T20:00:00Z",
                "result": "unresolved",
                "team_id": "T2",
                "team_name": "二班",
            },
            {
                "disposal_id": "C003",
                "source_record_id": "FILL-DUP-C003",
                "dispatch_id": "P004",
                "grid_id": "G01",
                "completed_at": "2026-01-02T03:00:00Z",
                "result": "unresolved",
                "team_id": "T3",
                "team_name": "三班",
            },
        ],
    }


def analyze(raw: dict) -> dict:
    return analyze_ledger(parse_ledger(raw))


class MatchingAndIncidenceTests(unittest.TestCase):
    def test_unmatched_reports_are_recorded_and_excluded(self) -> None:
        result = analyze(fixture())
        unmatched = result["unmatched_reports"]
        self.assertEqual(unmatched["count"], 3)
        reasons = {row["report_id"]: row["reason_code"] for row in unmatched["records"]}
        self.assertEqual(reasons["R004"], "FACILITY_ID_MISSING")
        self.assertEqual(reasons["R005"], "FACILITY_NOT_FOUND")
        self.assertEqual(reasons["R006"], "GRID_MISMATCH")
        self.assertEqual(result["run_summary"]["valid_report_count"], 4)

    def test_high_incidence_score_and_stable_tie_order(self) -> None:
        result = analyze(fixture())
        rows = result["high_incidence_grids"]["records"]
        self.assertEqual([row["grid_id"] for row in rows], ["G01", "G02", "G03"])
        self.assertEqual([row["high_incidence_score"] for row in rows], [19, 19, 10])
        self.assertEqual(rows[0]["hazard_type_counts"]["damaged"]["report_count"], 1)
        self.assertEqual(rows[0]["hazard_type_counts"]["missing"]["report_count"], 1)

    def test_high_incidence_is_independent_of_input_order(self) -> None:
        raw = fixture()
        baseline = analyze(raw)
        shuffled = copy.deepcopy(raw)
        shuffled["reports"].reverse()
        shuffled["dispatches"].reverse()
        shuffled["disposals"].reverse()
        reordered = analyze(shuffled)
        self.assertEqual(
            baseline["high_incidence_grids"], reordered["high_incidence_grids"]
        )
        self.assertEqual(baseline["overdue_cases"], reordered["overdue_cases"])
        self.assertEqual(baseline["reconciliation"], reordered["reconciliation"])


class OverdueAndReconciliationTests(unittest.TestCase):
    def test_overdue_duration_completed_pending_and_missing_dispatch(self) -> None:
        result = analyze(fixture())
        rows = result["overdue_cases"]["records"]
        self.assertEqual(result["overdue_cases"]["count"], 2)
        cases = {row["case_id"]: row for row in rows}
        self.assertEqual(cases["DISPATCH:P004"]["overdue_hours"], 12.0)
        self.assertEqual(cases["REPORT:R007"]["overdue_seconds"], 24 * 3600)
        self.assertEqual(cases["REPORT:R007"]["team_name"], "未派单")
        self.assertEqual(
            [row["case_id"] for row in rows],
            ["DISPATCH:P004", "REPORT:R007"],
        )

    def test_reconciliation_keeps_net_zero_anomalies_visible(self) -> None:
        result = analyze(fixture())
        rows = {
            row["grid_id"]: row for row in result["reconciliation"]["records"]
        }
        g01 = rows["G01"]["report_to_dispatch"]
        self.assertEqual((g01["expected"], g01["actual"], g01["difference"]), (2, 3, 1))
        self.assertEqual(g01["extra_records"][0]["dispatch_id"], "P004")
        self.assertEqual(g01["extra_records"][0]["reason_code"], "DUPLICATE_DISPATCH")

        g03 = rows["G03"]["report_to_dispatch"]
        self.assertEqual(g03["difference"], 0)
        self.assertEqual(g03["missing_records"][0]["report_id"], "R007")
        self.assertEqual(g03["extra_records"][0]["dispatch_id"], "P005")
        self.assertFalse(rows["G03"]["balanced"])
        self.assertFalse(result["run_summary"]["conservation_balanced"])
        self.assertEqual(
            result["reconciliation"]["totals"]["report_to_dispatch"]["missing_count"], 1
        )
        self.assertEqual(
            result["reconciliation"]["totals"]["report_to_dispatch"]["extra_count"], 2
        )

    def test_dispatch_to_disposal_localizes_missing_fill(self) -> None:
        rows = {
            row["grid_id"]: row for row in analyze(fixture())["reconciliation"]["records"]
        }
        self.assertEqual(rows["G02"]["dispatch_to_disposal"]["difference"], -1)
        self.assertEqual(
            rows["G02"]["dispatch_to_disposal"]["missing_records"][0]["dispatch_id"],
            "P003",
        )


class SummaryAndFacilityTests(unittest.TestCase):
    def test_district_metrics_do_not_mix_pending_into_average(self) -> None:
        result = analyze(fixture())
        rows = {
            row["district_id"]: row for row in result["district_summary"]["records"]
        }
        self.assertEqual(rows["D01"]["disposed_count"], 2)
        self.assertEqual(rows["D01"]["undisposed_count"], 1)
        self.assertEqual(rows["D01"]["avg_disposal_hours"], 7.5)
        self.assertEqual(rows["D01"]["overdue_count"], 0)
        self.assertEqual(rows["D02"]["disposed_count"], 0)
        self.assertEqual(rows["D02"]["undisposed_count"], 1)
        self.assertIsNone(rows["D02"]["avg_disposal_hours"])
        self.assertEqual(rows["D02"]["overdue_count"], 1)

    def test_facility_current_state_uses_latest_event_and_keeps_history(self) -> None:
        result = analyze(fixture())
        rows = {
            row["facility_id"]: row
            for row in result["facility_current_ledger"]["records"]
        }
        self.assertEqual(rows["F01"]["current_status"], "missing")
        self.assertEqual(rows["F01"]["valid_report_count"], 2)
        self.assertEqual(rows["F01"]["last_report_id"], "R002")
        self.assertEqual(rows["F03"]["current_status"], "damaged")
        self.assertEqual(rows["F04"]["current_status"], "settled")
        pending = {
            row["facility_id"] for row in result["pending_facilities"]["records"]
        }
        self.assertEqual(pending, {"F01", "F03"})


class ChangeAndGeneratorTests(unittest.TestCase):
    def test_changes_are_idempotent_and_match_full_rebuild(self) -> None:
        raw = fixture()
        changes = [
            {
                "change_id": "C-GRID",
                "type": "update_grid",
                "grid_id": "G03",
                "set": {"historical_hazard_count": 20},
            },
            {
                "change_id": "C-FACILITY",
                "type": "update_facility",
                "facility_id": "F03",
                "set": {"grid_id": "G03"},
            },
            {
                "change_id": "C-DISPATCH",
                "type": "update_dispatch",
                "dispatch_id": "P003",
                "set": {
                    "team_id": "T4",
                    "team_name": "四班",
                    "dispatched_at": "2026-01-01T12:00:00Z",
                },
            },
            {
                "change_id": "C-ADD-DISPATCH",
                "type": "upsert_dispatch",
                "record": {
                    "dispatch_id": "P006",
                    "source_record_id": "SOURCE-P006",
                    "report_id": "R007",
                    "grid_id": "G03",
                    "team_id": "T4",
                    "team_name": "四班",
                    "dispatched_at": "2026-01-03T02:00:00Z",
                },
            },
        ]
        session = IncrementalLedger(raw)
        first = session.apply_many(changes)
        self.assertTrue(all(result.status == "applied" for result in first))
        replay = session.apply_many(changes)
        self.assertTrue(all(result.status == "replayed" for result in replay))
        self.assertEqual(session.verify_replay_does_not_stack()["replayed_change_count"], 4)
        verification = session.verify_against_full_rebuild()
        self.assertTrue(verification["identical"])
        self.assertEqual(
            verification["incremental_sha256"], verification["full_rebuild_sha256"]
        )

        # A duplicate identical entry in the same change file must not stack either.
        rebuilt, log = apply_changes(raw, changes + changes)
        self.assertEqual(
            json.dumps(rebuilt, sort_keys=True, ensure_ascii=False),
            json.dumps(session.raw, sort_keys=True, ensure_ascii=False),
        )
        self.assertEqual(sum(row["status"] == "replayed" for row in log), 4)

    def test_change_affects_facility_mapping_and_conservation(self) -> None:
        raw = fixture()
        session = IncrementalLedger(raw)
        result = session.apply_change(
            {
                "change_id": "MOVE-F03",
                "type": "update_facility",
                "facility_id": "F03",
                "set": {"grid_id": "G03"},
            }
        )
        self.assertEqual(result.status, "applied")
        self.assertEqual(set(result.affected_grid_ids), {"G02", "G03"})
        self.assertIn("R003", result.affected_report_ids)
        self.assertIn(
            "R003",
            {
                row["report_id"]
                for row in session.analysis["unmatched_reports"]["records"]
            },
        )
        self.assertTrue(session.verify_against_full_rebuild()["identical"])

    def test_fixed_seed_generator_is_stable_and_covers_edges(self) -> None:
        first = generate_sample(DEFAULT_SEED)
        second = generate_sample(DEFAULT_SEED)
        self.assertEqual(
            json.dumps(first, sort_keys=True, ensure_ascii=False),
            json.dumps(second, sort_keys=True, ensure_ascii=False),
        )
        edges = first["sample_manifest"]["expected_edge_cases"]
        self.assertEqual(edges["tie_grid_ids"], ["G01", "G02"])
        self.assertGreaterEqual(len(edges["unmatched_report_ids"]), 3)
        self.assertGreaterEqual(len(edges["no_dispatch_report_ids"]), 2)
        self.assertGreaterEqual(len(edges["no_disposal_dispatch_ids"]), 2)
        self.assertTrue(edges["duplicate_dispatch_source_ids"])
        self.assertTrue(edges["orphan_dispatch_source_ids"])


class ValidationTests(unittest.TestCase):
    def test_duplicate_business_ids_are_rejected(self) -> None:
        raw = fixture()
        raw["reports"].append(copy.deepcopy(raw["reports"][0]))
        with self.assertRaises(ValidationError):
            parse_ledger(raw)

    def test_naive_timestamp_is_rejected(self) -> None:
        raw = fixture()
        raw["policy"]["settlement_at"] = "2026-01-05T00:00:00"
        with self.assertRaises(ValidationError):
            parse_ledger(raw)


if __name__ == "__main__":
    unittest.main()
