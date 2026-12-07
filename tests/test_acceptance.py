from __future__ import annotations

import csv
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from interferometry.anomalies import audit_consistency
from interferometry.constants import (
    DEFAULT_SEED,
    HOLDOUT_WORKPIECES,
    LATE_LABEL_KEYS,
    STAGE_CODES,
    UPGRADE_SCOPE_WORKPIECES,
)
from interferometry.database import read_batch
from interferometry.dedup import build_normalized_samples, dedup_summary
from interferometry.generator import generate_all, load_measurements
from interferometry.pipeline import run_pipeline
from interferometry.reproduce import compare_artifacts, reproduce_twice
from interferometry.util import read_csv, read_json


class AcceptanceFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory(prefix="interferometry-acceptance-")
        cls.root = Path(cls.temp.name)
        cls.data_dir = cls.root / "data"
        cls.out_dir = cls.root / "outputs"
        cls.manifest = generate_all(cls.data_dir, seed=DEFAULT_SEED)
        cls.run_manifest = run_pipeline(
            data_dir=cls.data_dir,
            out_dir=cls.out_dir,
            seed=DEFAULT_SEED,
            write_database=True,
            run_id="RUN-TEST",
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp.cleanup()

    def test_seeded_cases_and_deduplication(self) -> None:
        records = load_measurements(self.data_dir / "measurements.json")
        result = build_normalized_samples(records)
        self.assertEqual(len(records), self.manifest["expected"]["measurement_record_count"])
        self.assertEqual(len(result.samples), self.manifest["expected"]["normalized_sample_count"])
        self.assertEqual(len(result.samples), 90)
        self.assertEqual(len({(row["workpiece_id"], row["process_stage"]) for row in result.samples}), 90)

        counts = dedup_summary(result.decisions)
        expected = {
            "KEEP_FIRST_VALID": 90,
            "EXCLUDE_SAME_SIGNATURE_DUPLICATE": 6,
            "EXCLUDE_SUPERSEDED_BY_LATER_MEASUREMENT": 4,
            "EXCLUDE_VOIDED": 3,
        }
        self.assertEqual(counts, expected)
        decision_by_id = {row["measurement_id"]: row for row in result.decisions}
        primary_by_key = {
            (record["workpiece_id"], record["process_stage"]): record
            for record in records
            if record["record_purpose"] == "primary"
        }
        for measurement_id in self.manifest["embedded_cases"]["duplicate_measurement_ids"]:
            decision = decision_by_id[measurement_id]
            self.assertEqual(decision["decision"], "EXCLUDE_SAME_SIGNATURE_DUPLICATE")
            self.assertTrue(decision["reason"])
            key = (decision["workpiece_id"], decision["process_stage"])
            self.assertEqual(decision["retained_measurement_id"], primary_by_key[key]["measurement_id"])

        for measurement_id in self.manifest["embedded_cases"]["superseded_measurement_ids"]:
            decision = decision_by_id[measurement_id]
            self.assertEqual(decision["decision"], "EXCLUDE_SUPERSEDED_BY_LATER_MEASUREMENT")
            self.assertEqual(
                decision["final_retained_measurement_id"],
                primary_by_key[(decision["workpiece_id"], decision["process_stage"])]["measurement_id"],
            )

        for measurement_id in self.manifest["embedded_cases"]["voided_measurement_ids"]:
            decision = decision_by_id[measurement_id]
            self.assertEqual(decision["decision"], "EXCLUDE_VOIDED")
            self.assertIn("voided", decision["reason"])

        selected_measurement_ids = {row["measurement_id"] for row in result.samples}
        for excluded_id in (
            self.manifest["embedded_cases"]["duplicate_measurement_ids"]
            + self.manifest["embedded_cases"]["superseded_measurement_ids"]
            + self.manifest["embedded_cases"]["voided_measurement_ids"]
        ):
            self.assertNotIn(excluded_id, selected_measurement_ids)

    def test_traceable_snapshots_and_dependency_scoped_recompute(self) -> None:
        base_rows = read_csv(self.out_dir / "feature_bindings.csv")
        new_rows = read_csv(self.out_dir / "feature_bindings_new.csv")
        scope = read_json(self.out_dir / "affected_scope.json")
        diffs = read_csv(self.out_dir / "recompute_diffs.csv")
        workpiece_matrix = read_csv(self.out_dir / "workpiece_version_matrix.csv")

        self.assertEqual(len(base_rows), 360)
        self.assertEqual(len(new_rows), 360)
        self.assertEqual(scope["affected_sample_count"], 30)
        self.assertEqual(scope["reused_feature_count"], 330)
        self.assertEqual(scope["immutable_base_binding_count"], 360)
        self.assertEqual(scope["base_rows_mutated"], 0)
        self.assertEqual(len(diffs), 30)
        self.assertEqual({row["feature_name"] for row in diffs}, {"local_slope_rms"})
        self.assertEqual(
            {row["workpiece_id"] for row in scope["affected_samples"]},
            set(UPGRADE_SCOPE_WORKPIECES),
        )

        for row in base_rows:
            self.assertEqual(row["calibration_version"], "CAL-1.0")
            self.assertEqual(row["revision"], "1")
            self.assertEqual(row["active"], "true")
            self.assertTrue(row["params_json"])
            self.assertTrue(row["phase_signature"])
            self.assertTrue(row["snapshot_at"])

        base_by_key = {
            (row["sample_id"], row["feature_name"]): row for row in base_rows
        }
        new_by_key = {
            (row["sample_id"], row["feature_name"]): row for row in new_rows
        }
        affected_sample_ids = {row["sample_id"] for row in scope["affected_samples"]}
        for sample_id, feature_name in base_by_key:
            base = base_by_key[(sample_id, feature_name)]
            new = new_by_key[(sample_id, feature_name)]
            self.assertEqual(new["sample_id"], sample_id)
            self.assertEqual(new["feature_name"], feature_name)
            if sample_id in affected_sample_ids and feature_name == "local_slope_rms":
                self.assertEqual(new["recomputed"], "true")
                self.assertEqual(new["calibration_version"], "CAL-2.0")
                self.assertEqual(new["revision"], "2")
                self.assertEqual(new["supersedes_binding_id"], base["binding_id"])
            else:
                self.assertEqual(new["recomputed"], "false")
                self.assertEqual(new["value"], base["value"])
                self.assertEqual(new["calibration_version"], base["calibration_version"])
                self.assertEqual(new["reused_from_binding_id"], base["binding_id"])

        matrix_by_workpiece = {row["workpiece_id"]: row for row in workpiece_matrix}
        for workpiece_id in matrix_by_workpiece:
            row = matrix_by_workpiece[workpiece_id]
            if workpiece_id in UPGRADE_SCOPE_WORKPIECES:
                self.assertEqual(row["applied_version"], "CAL-2.0")
                self.assertEqual(row["in_upgrade_scope"], "true")
                self.assertEqual(row["changed_features"], "local_slope_rms")
            else:
                self.assertEqual(row["applied_version"], "CAL-1.0")
                self.assertEqual(row["in_upgrade_scope"], "false")
                self.assertIn("CAL-2.0_partial_scope_excludes", row["unchanged_reason"])

    def test_holdout_evaluation_and_score_decomposition(self) -> None:
        old = read_json(self.out_dir / "evaluation_old.json")
        new = read_json(self.out_dir / "evaluation_new.json")
        alignment = read_json(self.out_dir / "evaluation_alignment.json")
        self.assertEqual(old["holdout_workpieces"], list(HOLDOUT_WORKPIECES))
        self.assertEqual(new["holdout_workpieces"], list(HOLDOUT_WORKPIECES))
        self.assertEqual(old["train_sample_count"], 69)
        self.assertEqual(old["test_sample_count"], 21)
        self.assertEqual(new["train_sample_count"], 69)
        self.assertEqual(new["test_sample_count"], 21)
        self.assertTrue(0.0 <= old["metrics"]["accuracy"] <= 1.0)
        self.assertTrue(0.0 <= new["metrics"]["accuracy"] <= 1.0)
        self.assertAlmostEqual(
            alignment["accuracy_delta"],
            new["metrics"]["accuracy"] - old["metrics"]["accuracy"],
            places=8,
        )
        self.assertTrue(old["misclassified_samples"])
        self.assertTrue(new["misclassified_samples"])
        for evaluation in (old, new):
            test_scores = [row for row in evaluation["scores"] if row["split"] == "test"]
            self.assertEqual(len(test_scores), 21)
            for score in test_scores:
                contribution_sum = sum(score["contributions"].values())
                self.assertAlmostEqual(
                    score["logit"],
                    score["intercept"] + contribution_sum,
                    places=8,
                )
                self.assertEqual(
                    score["prediction"],
                    1 if score["probability"] >= 0.5 else 0,
                )

        self.assertTrue(alignment["affected_test_samples"])
        self.assertEqual(
            set(alignment["affected_improved_samples"]),
            set(alignment["improved_samples"]) & set(alignment["affected_test_samples"]),
        )

    def test_consistency_anomalies_and_synthetic_late_label(self) -> None:
        report = read_json(self.out_dir / "anomalies.json")
        self.assertEqual(report["anomaly_type_counts"]["LABEL_AFTER_SNAPSHOT"], 3)
        self.assertEqual(report["anomaly_type_counts"]["VOIDED_MEASUREMENT_IN_POOL"], 1)
        self.assertEqual(report["anomaly_type_counts"]["DUAL_ACTIVE_CALIBRATION_FEATURES"], 1)
        self.assertEqual(report["anomaly_count"], 6)

        late_ids = {
            f"SMP-{workpiece_id}-{STAGE_CODES[stage]}"
            for workpiece_id, stage in LATE_LABEL_KEYS
        }
        flagged_late = {
            row["sample_ids"]
            for row in report["anomalies"]
            if row["anomaly_type"] == "LABEL_AFTER_SNAPSHOT" and row["source"] == "current_pool"
        }
        self.assertEqual(flagged_late, late_ids)

        voided = [
            row for row in report["anomalies"] if row["anomaly_type"] == "VOIDED_MEASUREMENT_IN_POOL"
        ]
        self.assertEqual(voided[0]["source"], "legacy_pool")
        self.assertIn("V01", voided[0]["measurement_ids"])
        dual = [
            row
            for row in report["anomalies"]
            if row["anomaly_type"] == "DUAL_ACTIVE_CALIBRATION_FEATURES"
        ]
        self.assertIn("LEGACY-DUAL-001-V1", dual[0]["sample_ids"])
        self.assertIn("LEGACY-DUAL-001-V2", dual[0]["sample_ids"])
        self.assertIn("CAL-1.0", dual[0]["calibration_versions"])
        self.assertIn("CAL-2.0", dual[0]["calibration_versions"])
        duplicate = [
            row for row in report["anomalies"] if row["anomaly_type"] == "DUPLICATE_MEASUREMENT_IN_POOL"
        ]
        self.assertEqual(len(duplicate), 1)
        self.assertIn("LEGACY-DUP-001", duplicate[0]["sample_ids"])
        self.assertIn("SMP-WP-02-R", duplicate[0]["sample_ids"])
        for anomaly in report["anomalies"]:
            self.assertTrue(anomaly["recommendation"])

        synthetic_sample = {
            "sample_id": "SMP-SYNTHETIC-LATE",
            "workpiece_id": "WP-SYN",
            "process_stage": "polish",
            "measurement_id": "MEAS-SYNTHETIC-LATE",
            "measurement_at": "2026-01-01T00:00:00+08:00",
            "label_measured_at": "2026-01-03T00:00:00+08:00",
            "measurement_status": "valid",
        }
        synthetic_binding = {
            "sample_id": "SMP-SYNTHETIC-LATE",
            "feature_name": "local_slope_rms",
            "calibration_version": "CAL-1.0",
            "revision": 1,
            "active": True,
        }
        synthetic = audit_consistency(
            samples=[synthetic_sample],
            active_bindings=[synthetic_binding],
            legacy_pool=None,
        )
        self.assertEqual(synthetic["anomaly_type_counts"]["LABEL_AFTER_SNAPSHOT"], 1)
        self.assertEqual(synthetic["anomalies"][0]["sample_ids"], "SMP-SYNTHETIC-LATE")

    def test_sqlite_batch_metadata_and_stale_readback(self) -> None:
        db_path = self.out_dir / "interferometry.sqlite"
        connection = sqlite3.connect(db_path)
        connection.row_factory = sqlite3.Row
        try:
            table_versions = [dict(row) for row in connection.execute("SELECT * FROM table_versions").fetchall()]
        finally:
            connection.close()

        self.assertGreaterEqual(len(table_versions), 10)
        expected_batch_id = (
            f"BATCH-{DEFAULT_SEED}-"
            f"{self.run_manifest['summary']['source_data_hash'][:10]}-MAIN"
        )
        for row in table_versions:
            self.assertEqual(row["schema_version"], "1.0")
            self.assertEqual(row["write_batch_id"], expected_batch_id)
            self.assertTrue(row["content_hash"])
            self.assertGreaterEqual(row["row_count"], 0)
        table_names = {row["table_name"] for row in table_versions}
        for required in {
            "samples",
            "feature_bindings",
            "recompute_diffs",
            "affected_samples",
            "workpiece_versions",
            "evaluations",
            "evaluation_scores",
            "conclusions",
            "anomalies",
        }:
            self.assertIn(required, table_names)

        unchanged = read_batch(
            db_path=db_path,
            current_versions_path=self.data_dir / "calibration_versions.json",
            run_id="RUN-TEST",
            read_at="2026-03-05T00:00:00+08:00",
        )
        self.assertFalse(unchanged["calibration_table_updated"])
        self.assertEqual(unchanged["stale_binding_count"], 0)
        self.assertEqual(len(unchanged["stale_conclusions"]), 0)

        updated = read_batch(
            db_path=db_path,
            current_versions_path=self.data_dir / "calibration_versions_updated.json",
            run_id="RUN-TEST",
            read_at="2026-04-10T00:00:00+08:00",
        )
        self.assertTrue(updated["calibration_table_updated"])
        self.assertGreater(updated["stale_binding_count"], 0)
        self.assertGreater(updated["stale_evaluation_count"], 0)
        conclusion_ids = {row["conclusion_id"] for row in updated["stale_conclusions"]}
        self.assertIn("CON-OLD-EVAL", conclusion_ids)
        self.assertIn("CON-NEW-EVAL", conclusion_ids)
        self.assertIn("CON-ALIGNMENT", conclusion_ids)
        self.assertIn("CON-AFFECTED-SCOPE", conclusion_ids)

    def test_fixed_seed_rerun_and_first_difference_diagnostic(self) -> None:
        reproduction = reproduce_twice(
            seed=DEFAULT_SEED,
            output_path=self.root / "reproducibility.json",
        )
        self.assertTrue(reproduction["identical"])
        self.assertIsNone(reproduction["first_difference"])
        self.assertTrue(all(check["identical"] for check in reproduction["checks"]))
        required_checks = {
            "generated_measurements",
            "normalized_samples",
            "feature_bindings_base",
            "feature_bindings_new",
            "recompute_diffs",
            "evaluation_old_metrics",
            "evaluation_new_metrics",
        }
        self.assertTrue(required_checks <= {check["name"] for check in reproduction["checks"]})

        modified = self.root / "modified_outputs"
        shutil.copytree(self.out_dir, modified)
        diff_path = modified / "recompute_diffs.csv"
        rows = read_csv(diff_path)
        with diff_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()), lineterminator="\n")
            writer.writeheader()
            for index, row in enumerate(rows):
                if index == 0:
                    row["new_value"] = str(float(row["new_value"]) + 1.0)
                writer.writerow(row)

        comparison = compare_artifacts(self.out_dir, modified)
        self.assertFalse(comparison["identical"])
        first = comparison["first_difference"]
        self.assertEqual(first["artifact"], "recompute_diffs")
        self.assertEqual(first["sample_id"], rows[0]["sample_id"])
        self.assertEqual(first["field"], "new_value")


if __name__ == "__main__":
    unittest.main()

