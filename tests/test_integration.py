from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from pipeline_stats.config import QuerySpec, load_changes, load_config
from pipeline_stats.kernel import run_kernel
from pipeline_stats.ledger import (
    connect_database,
    query_ledger,
    query_summary_versions,
)
from pipeline_stats.prepare import prepare_database


PROJECT_ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = PROJECT_ROOT / "pipeline_config.json"


class KernelIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.database = self.root / "pipeline.db"
        self.changes = self.root / "change_counts.json"
        prepare_database(
            database=self.database,
            config_path=CONFIG_PATH,
            changes_path=self.changes,
            force=True,
        )
        self.config = load_config(CONFIG_PATH)
        self.change_data = load_changes(self.changes)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_refresh_plan_changes_and_consistent_results(self) -> None:
        report = run_kernel(
            database=self.database,
            config=self.config,
            changes=self.change_data,
        )

        self.assertEqual(report["exit_code"], 0)
        self.assertEqual(report["business_codes"], [])
        self.assertEqual(
            report["tables"]["measurement_readings"]["status"],
            "refreshed",
        )
        self.assertEqual(report["tables"]["batch_handoffs"]["status"], "reused")
        self.assertEqual(
            report["tables"]["batch_handoffs"]["trigger_reason"],
            "CHANGE_RATE_BELOW_THRESHOLD",
        )

        measurement = report["tables"]["measurement_readings"]
        candidate = measurement["candidate_summary"]
        histogram = candidate["histograms"]["pressure_mpa"]
        self.assertEqual(histogram["counts_sum"], candidate["sample_rows"])
        self.assertEqual(histogram["effective_buckets"], candidate["bucket_count"])
        self.assertTrue(candidate["ndv"]["medium_type"]["exact"])
        self.assertEqual(candidate["ndv"]["medium_type"]["estimate"], 3)

        query_map = {query["query_id"]: query for query in report["queries"]}
        self.assertTrue(all(query["result_consistent"] for query in report["queries"]))
        self.assertFalse(any(query["rollback_required"] for query in report["queries"]))
        self.assertTrue(query_map["Q1"]["access_path_changed"])
        self.assertEqual(
            query_map["Q1"]["before"]["access_path"],
            "index_scan:idx_readings_section",
        )
        self.assertEqual(
            query_map["Q1"]["after"]["access_path"],
            "index_scan:idx_readings_medium",
        )
        self.assertIsNotNone(query_map["Q3"]["stale_risk"])

        connection = connect_database(self.database)
        try:
            versions = query_summary_versions(
                connection,
                table_name="measurement_readings",
            )
            ledger = query_ledger(
                connection,
                table_name="measurement_readings",
                version=2,
            )
        finally:
            connection.close()
        self.assertEqual(
            [(row["version"], row["status"]) for row in versions],
            [(1, "superseded"), (2, "active")],
        )
        self.assertEqual(
            [row["event"] for row in ledger],
            ["candidate_collected", "summary_refreshed"],
        )

    def test_bad_inputs_are_isolated_with_business_codes(self) -> None:
        config_payload = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        for table in config_payload["tables"]:
            if table["name"] == "measurement_readings":
                table["collect_columns"].append("missing_reading_column")
            if table["name"] == "valve_status":
                table["sample_limit"] = 0
        bad_config = self.root / "bad_config.json"
        bad_config.write_text(json.dumps(config_payload), encoding="utf-8")

        changes_payload = json.loads(self.changes.read_text(encoding="utf-8"))
        del changes_payload["tables"]["batch_handoffs"]
        bad_changes = self.root / "bad_changes.json"
        bad_changes.write_text(json.dumps(changes_payload), encoding="utf-8")

        report = run_kernel(
            database=self.database,
            config=load_config(bad_config),
            changes=load_changes(bad_changes),
        )

        self.assertEqual(report["exit_code"], 3)
        self.assertEqual(
            set(report["business_codes"]),
            {
                "E_MISSING_CHANGE_COUNT",
                "E_UNKNOWN_COLUMN",
                "E_ZERO_SAMPLE_BUDGET",
            },
        )
        self.assertEqual(report["tables"]["batch_handoffs"]["status"], "error")
        self.assertEqual(report["tables"]["valve_status"]["status"], "error")
        self.assertEqual(
            report["tables"]["measurement_readings"]["status"],
            "refreshed",
        )
        self.assertIn(
            "E_UNKNOWN_COLUMN",
            {
                error["code"]
                for error in report["tables"]["measurement_readings"]["errors"]
            },
        )

    def test_unchanged_candidate_keeps_old_active_version(self) -> None:
        first = run_kernel(
            database=self.database,
            config=self.config,
            changes=self.change_data,
        )
        second = run_kernel(
            database=self.database,
            config=self.config,
            changes=self.change_data,
        )

        self.assertEqual(first["exit_code"], 0)
        self.assertEqual(second["exit_code"], 0)
        measurement = second["tables"]["measurement_readings"]
        self.assertEqual(measurement["status"], "reused")
        self.assertEqual(measurement["decision"], "REFRESH_REJECTED_KEEP_OLD")
        self.assertEqual(measurement["active_before_version"], 2)
        self.assertEqual(measurement["active_after_version"], 2)
        self.assertLess(
            measurement["candidate_summary"]["stale_comparison"]["degree"],
            second["thresholds"]["stale"],
        )

    def test_first_run_bootstraps_when_no_prior_summary_exists(self) -> None:
        connection = connect_database(self.database)
        try:
            with connection:
                connection.execute("DELETE FROM stats_refresh_ledger")
                connection.execute("DELETE FROM stats_summary_versions")
        finally:
            connection.close()

        report = run_kernel(
            database=self.database,
            config=self.config,
            changes=self.change_data,
        )

        self.assertEqual(report["exit_code"], 0)
        self.assertTrue(
            all(
                table["trigger_reason"] == "NO_ACTIVE_SUMMARY"
                for table in report["tables"].values()
            )
        )
        self.assertTrue(
            all(table["active_after_version"] == 1 for table in report["tables"].values())
        )
        self.assertTrue(all(query["result_consistent"] for query in report["queries"]))

    def test_result_order_mismatch_requests_rollback(self) -> None:
        nondeterministic = replace(
            self.config,
            queries=(
                QuerySpec(
                    id="RANDOM_ORDER",
                    table="measurement_readings",
                    sql="SELECT reading_id FROM measurement_readings ORDER BY random()",
                    params=(),
                    predicates=(),
                ),
            ),
        )
        report = run_kernel(
            database=self.database,
            config=nondeterministic,
            changes=self.change_data,
        )

        self.assertEqual(report["exit_code"], 4)
        self.assertEqual(report["status"], "rollback_required")
        self.assertTrue(report["queries"][0]["rollback_required"])
        self.assertIn("E_QUERY_RESULT_MISMATCH", report["business_codes"])

    def test_cli_emits_json_and_ledger_is_traceable(self) -> None:
        run_process = subprocess.run(
            [
                sys.executable,
                "-m",
                "pipeline_stats",
                "run",
                "--db",
                str(self.database),
                "--config",
                str(CONFIG_PATH),
                "--changes",
                str(self.changes),
                "--compact",
            ],
            cwd=PROJECT_ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(run_process.returncode, 0, run_process.stderr)
        report = json.loads(run_process.stdout)
        self.assertEqual(report["exit_code"], 0)

        ledger_process = subprocess.run(
            [
                sys.executable,
                "-m",
                "pipeline_stats",
                "ledger",
                "--db",
                str(self.database),
                "--table",
                "measurement_readings",
                "--version",
                "2",
                "--compact",
            ],
            cwd=PROJECT_ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(ledger_process.returncode, 0, ledger_process.stderr)
        ledger_report = json.loads(ledger_process.stdout)
        self.assertEqual(len(ledger_report["summary_versions"]), 1)
        self.assertEqual(ledger_report["summary_versions"][0]["version"], 2)
        self.assertTrue(ledger_report["ledger"])


if __name__ == "__main__":
    unittest.main()
