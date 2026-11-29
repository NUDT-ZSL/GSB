from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from harbor_ops.engine import CAUSES, evaluate_project, load_project
from harbor_ops.generator import build_project, dump_project
from harbor_ops.storage import query_database, verify_database, write_database


ROOT = Path(__file__).resolve().parents[1]


class HarborOpsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.project = build_project(20261130)
        cls.report = evaluate_project(cls.project)
        cls.results = {
            result["request_id"]: result
            for result in cls.report["requests"]
        }

    def test_fixed_seed_is_byte_identical(self) -> None:
        first = dump_project(build_project(20261130))
        second = dump_project(build_project(20261130))
        other = dump_project(build_project(20261131))
        self.assertEqual(first, second)
        self.assertNotEqual(first, other)

    def test_generator_cli_is_reproducible(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first = root / "first.json"
            second = root / "second.json"
            for destination in (first, second):
                completed = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "harbor_ops",
                        "generate",
                        "--seed",
                        "20261130",
                        "--output",
                        str(destination),
                    ],
                    cwd=ROOT,
                    check=False,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertEqual(first.read_bytes(), second.read_bytes())

    def test_boundary_terminal_errors_are_locatable(self) -> None:
        errors = self.report["terminal_errors"]
        codes = {error["code"] for error in errors}
        self.assertIn("DUPLICATE_STATIC_IP", codes)
        self.assertIn("INVALID_MASK", codes)
        self.assertIn("GATEWAY_NEXT_HOP_MISMATCH", codes)
        for error in errors:
            self.assertIn("terminal_id", error)
            self.assertIn("field_path", error)
            self.assertTrue(error["field_path"].startswith("terminals["))
        invalid = [
            item
            for item in self.report["terminal_assignments"]
            if not item["valid"]
        ]
        self.assertTrue(invalid)
        for item in invalid:
            self.assertTrue(item["excluded_from_latency"])
            request_ids = [
                result["request_id"]
                for result in self.report["requests"]
                if result["terminal_id"] == item["terminal_id"]
            ]
            for request_id in request_ids:
                result = self.results[request_id]
                self.assertEqual(result["attribution"], "CONFIG_ERROR")
                self.assertEqual(result["segments"], [])

    def test_longest_prefix_match_reveals_wrong_next_hop(self) -> None:
        result = self.results["REQ-WRONG-NEXTHOP"]
        destination = result["match"]["destination"]
        self.assertEqual(destination["matched_subnet_id"], "SUB-TOS-APP-STALE")
        self.assertEqual(destination["matched_prefix_length"], 26)
        self.assertEqual(destination["next_hop"], "10.50.1.254")
        self.assertFalse(result["match"]["next_hop_matches_declared"])
        self.assertEqual(result["attribution"], "NO_ROUTE")
        self.assertEqual(
            result["primary_cause"]["error_code"], "PREFIX_NEXT_HOP_MISMATCH"
        )
        basis = destination["basis"]
        self.assertIn("longest-prefix", basis)
        self.assertIn("10.50.1.0/24", basis)

    def test_source_and_destination_prefix_evidence(self) -> None:
        result = next(
            item
            for item in self.report["requests"]
            if item["attribution"] == "PASS"
        )
        source = result["match"]["source"]
        destination = result["match"]["destination"]
        self.assertEqual(source["matched_prefix_length"], 24)
        self.assertEqual(destination["matched_prefix_length"], 24)
        self.assertIn("next_hop=", source["basis"])
        self.assertIn("next_hop=", destination["basis"])
        self.assertIsNotNone(source["normalized_cidr"])

    def test_missing_references_abort_request_recalculation(self) -> None:
        expected = {
            "REQ-MISSING-SUBNET": "REQ_SUBNET_MISSING",
            "REQ-MISSING-LINK": "REQ_LINK_MISSING",
            "REQ-MISSING-TERMINAL": "REQ_TERMINAL_MISSING",
        }
        for request_id, error_code in expected.items():
            result = self.results[request_id]
            self.assertEqual(result["attribution"], "CONFIG_ERROR")
            self.assertEqual(result["primary_cause"]["error_code"], error_code)
            self.assertEqual(result["segments"], [])
            self.assertIsNone(result["latency"]["end_to_end_ms"])
            self.assertTrue(result["reference_errors"])

    def test_events_change_segment_state_but_do_not_rewrite_history(self) -> None:
        unreachable = [
            item
            for item in self.report["requests"]
            if item["attribution"] == "UNREACHABLE"
        ]
        self.assertTrue(unreachable)
        for result in unreachable:
            down_segments = [
                segment
                for segment in result["segments"]
                if segment["state_at_request"] == "down"
            ]
            self.assertTrue(down_segments)
            for segment in down_segments:
                self.assertIsNotNone(segment["last_transition"])
                self.assertTrue(segment["state_changes_before_request"])
                self.assertFalse(segment["available"])
                self.assertIsNone(segment["segment_total_ms"])
        reboot_boundaries = [
            item
            for item in self.report["timeline"]["boundaries"]
            if item["phase"] in {"reboot_start", "reboot_recovery"}
        ]
        self.assertEqual(len(reboot_boundaries), 2)

    def test_every_request_has_exactly_one_primary_cause(self) -> None:
        for result in self.report["requests"]:
            self.assertIn(result["attribution"], CAUSES)
            self.assertEqual(
                result["primary_cause"]["code"], result["attribution"]
            )
            self.assertTrue(result["unique_main_cause"])
            self.assertIsInstance(result["primary_cause"], dict)
            self.assertIsInstance(result["attribution"], str)
            self.assertEqual(
                result["sla_met"], result["attribution"] == "PASS"
            )
            self.assertEqual(
                result["exceeds_limit"], result["attribution"] != "PASS"
            )

    def test_incremental_matches_full_for_every_segment(self) -> None:
        consistency = self.report["incremental_consistency"]
        self.assertTrue(consistency["consistent"])
        self.assertEqual(consistency["difference_count"], 0)
        self.assertEqual(consistency["differences"], [])
        self.assertEqual(
            consistency["full_segment_detail_count"],
            consistency["incremental_segment_detail_count"],
        )
        self.assertTrue(consistency["incremental_aggregates_match_full"])
        self.assertGreater(
            consistency["recalculated_request_operations"], 0
        )
        for run in consistency["event_runs"]:
            self.assertEqual(
                run["recalculated_request_count"],
                len(run["recalculated_request_ids"]),
            )
            self.assertTrue(run["affected_link_ids"])

    def test_aggregate_ledger_reconciles(self) -> None:
        reconciliation = self.report["reconciliation"]
        self.assertTrue(reconciliation["ok"])
        totals = self.report["aggregates"]["totals"]
        self.assertEqual(
            totals["request_count"], self.report["summary"]["request_count"]
        )
        self.assertEqual(
            sum(totals["attribution_counts"].values()),
            totals["request_count"],
        )
        self.assertEqual(
            sum(
                cell["request_count"]
                for cell in self.report["aggregates"][
                    "by_area_terminal_type"
                ]
            ),
            totals["request_count"],
        )

    def test_sqlite_roundtrip_and_read_only_filters(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            db_path = Path(temporary) / "harbor.sqlite3"
            write_database(db_path, self.report)
            verification = verify_database(db_path, self.report)
            self.assertTrue(verification["ok"], verification)
            self.assertTrue(verification["request_rows_consistent"])
            self.assertTrue(verification["segment_rows_consistent"])
            self.assertTrue(verification["match_consistent"])
            self.assertTrue(verification["attribution_consistent"])

            all_rows = query_database(db_path)
            self.assertEqual(all_rows["source"], "sqlite3-read-only")
            self.assertEqual(all_rows["request_count"], len(self.report["requests"]))
            self.assertEqual(
                {
                    item["request_id"]: item
                    for item in all_rows["results"]
                },
                self.results,
            )
            filtered = query_database(
                db_path,
                area_id="BA01",
                from_ms=60000,
                to_ms=80000,
            )
            self.assertTrue(filtered["results"])
            self.assertEqual(
                filtered["aggregates"]["totals"]["request_count"],
                len(filtered["results"]),
            )
            self.assertEqual(
                sum(
                    filtered["aggregates"]["totals"][
                        "attribution_counts"
                    ].values()
                ),
                len(filtered["results"]),
            )
            for result in filtered["results"]:
                self.assertEqual(result["area_id"], "BA01")
                self.assertGreaterEqual(result["submitted_ms"], 60000)
                self.assertLess(result["submitted_ms"], 80000)
            terminal_rows = query_database(
                db_path, terminal_id="QC-BA01-03"
            )
            self.assertTrue(terminal_rows["results"])
            self.assertEqual(
                terminal_rows["terminal_assignments"][0]["terminal_id"],
                "QC-BA01-03",
            )
            for result in terminal_rows["results"]:
                self.assertEqual(result["terminal_id"], "QC-BA01-03")

            connection = sqlite3.connect(
                f"file:{db_path.resolve().as_posix()}?mode=ro", uri=True
            )
            try:
                with self.assertRaises(sqlite3.OperationalError):
                    connection.execute(
                        "INSERT INTO run_metadata(key, value_json) VALUES ('x', '1')"
                    )
            finally:
                connection.close()

    def test_single_transaction_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            db_path = Path(temporary) / "harbor.sqlite3"
            write_database(db_path, self.report)
            connection = sqlite3.connect(db_path)
            try:
                row = connection.execute(
                    "SELECT value_json FROM run_metadata "
                    "WHERE key = 'write_transaction_count'"
                ).fetchone()
                self.assertEqual(json.loads(row[0]), 1)
                integrity = connection.execute(
                    "PRAGMA integrity_check"
                ).fetchone()[0]
                self.assertEqual(integrity, "ok")
            finally:
                connection.close()


if __name__ == "__main__":
    unittest.main()
