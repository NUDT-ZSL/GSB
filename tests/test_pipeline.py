from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from generate_samples import generate, read_config
from pipeline import PipelineError, run_incremental
from rebuild_full import rebuild_and_compare


ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS = ROOT / "artifacts"
RECORDS = ARTIFACTS / "records.jsonl"
DECLARATIONS = ARTIFACTS / "instrument_declarations.json"
EVENTS = ARTIFACTS / "reconnect_events.json"


class PipelineTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.base = Path(self.tempdir.name)
        self.db = self.base / "platform.db"
        self.output = self.base / "out"

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def run_pipeline(
        self,
        *,
        limit_batches: int | None = None,
        fail_after_records: int | None = None,
    ):
        return run_incremental(
            db_path=self.db,
            records_path=RECORDS,
            declarations_path=DECLARATIONS,
            events_path=EVENTS,
            output_dir=self.output,
            limit_batches=limit_batches,
            fail_after_records=fail_after_records,
        )

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db)
        connection.row_factory = sqlite3.Row
        return connection

    def verify(self):
        return rebuild_and_compare(
            db_path=self.db,
            records_path=RECORDS,
            declarations_path=DECLARATIONS,
            events_path=EVENTS,
            output_path=self.base / "compare.json",
            baseline_path=self.base / "baseline.json",
        )

    def test_batch_failure_rolls_back_every_visible_change(self) -> None:
        with self.assertRaises(PipelineError):
            self.run_pipeline(fail_after_records=3)
        connection = self.connect()
        for table in (
            "batches",
            "arrivals",
            "record_versions",
            "visible_measurements",
            "change_log",
            "late_isolations",
        ):
            count = connection.execute(
                f"SELECT COUNT(*) FROM {table}"
            ).fetchone()[0]
            self.assertEqual(count, 0, table)
        connection.close()

    def test_resume_is_idempotent_and_complete(self) -> None:
        first = self.run_pipeline(limit_batches=4)
        self.assertEqual(first["ingest"]["batches_committed"], 4)
        self.assertEqual(first["ingest"]["records_written"], 60)

        second = self.run_pipeline()
        self.assertEqual(second["ingest"]["batches_skipped"], 4)
        self.assertEqual(second["ingest"]["batches_committed"], 6)
        self.assertEqual(second["ingest"]["records_written"], 84)

        third = self.run_pipeline()
        self.assertEqual(third["ingest"]["batches_skipped"], 10)
        self.assertEqual(third["ingest"]["records_written"], 0)
        self.assertEqual(third["summary"]["arrival_count"], 144)
        self.assertEqual(third["summary"]["version_count"], 144)
        self.assertTrue(self.verify()["ok"])

    def test_boundary_semantics_and_isolations(self) -> None:
        self.run_pipeline()
        connection = self.connect()
        accepted = connection.execute(
            """
            SELECT *
            FROM arrivals
            WHERE arrival_seq = 143
            """
        ).fetchone()
        isolated = connection.execute(
            """
            SELECT *
            FROM arrivals
            WHERE arrival_seq = 144
            """
        ).fetchone()
        self.assertEqual(accepted["late_ticks"], 14)
        self.assertEqual(accepted["is_boundary"], 1)
        self.assertEqual(accepted["decision"], "accepted")
        self.assertIn("right endpoint inclusive", accepted["window_basis"])
        self.assertEqual(isolated["late_ticks"], 13)
        self.assertEqual(isolated["over_window_ticks"], 1)
        self.assertEqual(isolated["decision"], "isolated")
        self.assertIn("right endpoint exclusive", isolated["window_basis"])

        visible = connection.execute(
            """
            SELECT measurement_value, measurement_unit, batch_id
            FROM visible_measurements
            WHERE version_key = '["INS-01",144]'
            """
        ).fetchone()
        self.assertEqual(visible["measurement_value"], 24.205757)
        self.assertEqual(visible["batch_id"], "B010")
        no_visible = connection.execute(
            """
            SELECT 1
            FROM visible_measurements
            WHERE version_key = '["INS-02",146]'
            """
        ).fetchone()
        self.assertIsNone(no_visible)
        connection.close()

    def test_local_recompute_leaves_unaffected_lineage_unchanged(self) -> None:
        self.run_pipeline(limit_batches=8)
        connection = self.connect()
        unaffected_before = dict(
            connection.execute(
                """
                SELECT *
                FROM record_versions
                WHERE version_key = '["INS-01",1]'
                """
            ).fetchone()
        )
        unaffected_changes_before = connection.execute(
            """
            SELECT COUNT(*) FROM change_log
            WHERE version_key = '["INS-01",1]'
            """
        ).fetchone()[0]
        connection.close()

        self.run_pipeline()
        connection = self.connect()
        unaffected_after = dict(
            connection.execute(
                """
                SELECT *
                FROM record_versions
                WHERE version_key = '["INS-01",1]'
                """
            ).fetchone()
        )
        unaffected_changes_after = connection.execute(
            """
            SELECT COUNT(*) FROM change_log
            WHERE version_key = '["INS-01",1]'
            """
        ).fetchone()[0]
        self.assertEqual(unaffected_before, unaffected_after)
        self.assertEqual(unaffected_changes_before, unaffected_changes_after)

        operations = [
            row["operation"]
            for row in connection.execute(
                """
                SELECT operation
                FROM change_log
                WHERE version_key = '["INS-02",148]'
                ORDER BY change_id
                """
            )
        ]
        self.assertEqual(operations, ["INSERT", "DELETE", "INSERT"])
        connection.close()

    def test_reports_recompute_from_arrival_decisions(self) -> None:
        result = self.run_pipeline()
        self.assertEqual(result["summary"]["instrument_metric_count"], 7)
        connection = self.connect()
        raw = connection.execute(
            """
            SELECT
                instrument_id,
                measurement_tick,
                COUNT(*) AS observed,
                SUM(CASE WHEN decision = 'merged_redundant' THEN 1 ELSE 0 END)
                    AS merged,
                SUM(CASE WHEN decision = 'isolated' THEN 1 ELSE 0 END)
                    AS isolated
            FROM arrivals
            GROUP BY instrument_id, measurement_tick
            """
        ).fetchall()
        for row in raw:
            metric = connection.execute(
                """
                SELECT *
                FROM key_metrics
                WHERE instrument_id = ? AND measurement_tick = ?
                """,
                (row["instrument_id"], row["measurement_tick"]),
            ).fetchone()
            self.assertEqual(metric["observed_count"], row["observed"])
            self.assertAlmostEqual(
                metric["duplicate_rate"], row["merged"] / row["observed"]
            )
            self.assertAlmostEqual(
                metric["late_isolation_rate"],
                row["isolated"] / row["observed"],
            )
        connection.close()

    def test_independent_compare_detects_visible_tampering(self) -> None:
        self.run_pipeline()
        self.assertTrue(self.verify()["ok"])
        connection = self.connect()
        connection.execute(
            """
            UPDATE visible_measurements
            SET measurement_value = 999.0
            WHERE version_key = '["INS-02",148]'
            """
        )
        connection.commit()
        connection.close()
        result = self.verify()
        self.assertFalse(result["ok"])
        self.assertGreater(result["difference_count"], 0)
        self.assertTrue(
            any(
                mismatch["key"] == '["INS-02",148]'
                for mismatch in result["visible_mismatches"]
            )
        )

    def test_field_level_provenance_is_exported(self) -> None:
        result = self.run_pipeline()
        self.assertTrue(result["summary"]["visible_key_count"] > 0)
        provenance_path = self.output / "visible_provenance.jsonl"
        rows = [
            json.loads(line)
            for line in provenance_path.read_text(encoding="utf-8").splitlines()
        ]
        target = next(
            row for row in rows if row["version_key"] == '["INS-02",148]'
        )
        self.assertEqual(
            target["fields"]["measurement_value"]["source_batch_id"], "B010"
        )
        self.assertEqual(
            target["fields"]["measurement_value"]["source_arrival_seq"], 136
        )

    def test_sample_generator_is_reproducible(self) -> None:
        config = read_config(ROOT / "sample_config.json")
        first = generate(config)
        second = generate(config)
        self.assertEqual(first, second)
        boundary_records = [
            row
            for row in first["records"]
            if str(row["source_type"]).startswith("boundary_")
        ]
        self.assertEqual(len(boundary_records), 2)
        self.assertEqual(
            boundary_records[0]["source_type"], "boundary_accept"
        )
        self.assertEqual(
            boundary_records[1]["source_type"], "boundary_over_window"
        )


if __name__ == "__main__":
    unittest.main()

