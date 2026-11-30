"""验收测试：人工构造的多实验指标流全链路核对。"""

import json
import os
import sqlite3
import tempfile
import unittest

import numpy as np

from metricalign import storage
from metricalign.alignment import build_alignment_map, build_common_time_grid
from metricalign.anomalies import detect_all
from metricalign.downsample import downsample_experiment
from metricalign.errors import (
    BadTimestampError,
    DuplicateExperimentError,
    EmptyMetricsError,
)
from metricalign.ingest import parse_manifest
from metricalign.models import canonical
from metricalign.pipeline import bundle_fingerprint, run


def make_record(step, time_value, loss, accuracy, eval_observed=False):
    return {
        "step": step,
        "time": time_value,
        "values": {"loss": loss, "accuracy": accuracy},
        "eval_observed": eval_observed,
    }


def synthetic_manifest():
    rng = np.random.default_rng(7)
    experiments = []
    specs = [
        ("exp_a", "v1", 10, 1.0, 61),
        ("exp_b", "v1", 20, 1.0, 31),
        ("exp_c", "v2", 10, 1.0, 61),
    ]
    for exp_id, version, step_gap, _, count in specs:
        steps = [index * step_gap for index in range(count)]
        loss = 1.0 * np.exp(-0.02 * np.arange(count)) + 0.05
        accuracy = 1.0 - 0.8 * np.exp(-0.02 * np.arange(count))
        records = []
        for index, step in enumerate(steps):
            is_eval = step in (100, 200, 300)
            records.append(
                make_record(
                    step,
                    float(step),
                    round(float(loss[index]), 5),
                    round(float(accuracy[index]), 5),
                    is_eval,
                )
            )
        if exp_id == "exp_b":
            for index in range(12, 18):
                records[index]["values"]["loss"] += (
                    0.2 if index % 2 == 0 else -0.18
                )
        if exp_id == "exp_c":
            for index in range(20, 26):
                records[index]["values"]["loss"] += 0.35
        experiments.append(
            {
                "experiment_id": exp_id,
                "data_version": version,
                "hyperparams": {"lr": 0.01 if exp_id != "exp_b" else 0.03},
                "records": records,
                "eval_expected": [100.0, 200.0, 300.0],
            }
        )
    experiments[2]["records"][15]["values"]["accuracy"] = None
    experiments[0]["records"].insert(
        5, dict(experiments[0]["records"][4])
    )
    experiments[0]["records"][2], experiments[0]["records"][3] = (
        dict(experiments[0]["records"][3]),
        dict(experiments[0]["records"][2]),
    )
    experiments.append(
        {
            "experiment_id": "exp_d",
            "data_version": "v2",
            "hyperparams": {"lr": 0.01},
            "records": [
                make_record(index * 10, float(index * 10), 0.9, 0.5)
                for index in range(41)
            ],
            "eval_expected": [100.0, 200.0, 300.0, 400.0],
        }
    )
    return {"schema_version": "1.0", "channels": ["loss", "accuracy"],
            "experiments": experiments}


class MetricAlignmentTest(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.manifest_path = os.path.join(self.tempdir.name, "manifest.json")
        self.db_path = os.path.join(self.tempdir.name, "metrics.sqlite")
        self.report_path = os.path.join(self.tempdir.name, "report.json")
        with open(self.manifest_path, "w", encoding="utf-8") as handle:
            json.dump(synthetic_manifest(), handle)

    def tearDown(self):
        self.tempdir.cleanup()

    def test_normalization_rules_and_alignment_map(self):
        experiments = parse_manifest(synthetic_manifest())
        by_id = {item.experiment_id: item for item in experiments}
        exp_a = by_id["exp_a"]
        self.assertEqual(len(exp_a.records), 61)
        self.assertIn(40, exp_a.duplicate_steps)
        self.assertGreaterEqual(exp_a.reordered_steps, 1)
        self.assertIn("accuracy", by_id["exp_c"].missing_channels)
        steps = [record.step for record in exp_a.records]
        self.assertEqual(steps, sorted(steps))
        alignment = build_alignment_map(exp_a)
        self.assertEqual(
            [point["step"] for point in alignment["point_map"]], steps
        )
        self.assertEqual(
            [point["time"] for point in alignment["point_map"]],
            alignment["logical_time_axis"],
        )
        common = build_common_time_grid(experiments)
        self.assertEqual(common["grid"], sorted(common["grid"]))
        self.assertIn(100.0, common["eval_boundaries"])

    def test_downsample_preserves_order_peaks_and_eval_windows(self):
        experiments = parse_manifest(synthetic_manifest())
        exp_b = next(item for item in experiments if item.experiment_id == "exp_b")
        account = downsample_experiment(exp_b, budget=18, eval_window=1.0)
        loss_account = account["channels"]["loss"]
        indices = loss_account["kept_indices"]
        self.assertEqual(indices, sorted(indices))
        self.assertEqual(len(indices), len(set(indices)))
        mandatory = set(loss_account["mandatory_indices"])
        self.assertTrue(mandatory.issubset(set(indices)))
        values = np.array(
            [record.values["loss"] for record in exp_b.records], dtype=float
        )
        self.assertIn(int(np.argmax(values)), indices)
        self.assertIn(0, indices)
        self.assertIn(len(values) - 1, indices)
        self.assertGreaterEqual(
            loss_account["original_count"], loss_account["kept_count"]
        )
        self.assertEqual(
            loss_account["original_count"] - loss_account["kept_count"],
            sum(
                item["dropped_count"]
                for item in loss_account["dropped_intervals"]
            ),
        )

    def test_anomaly_categories(self):
        experiments = parse_manifest(synthetic_manifest())
        anomalies = detect_all(experiments)
        flat = [
            (item["experiment_id"], item["type"], item["channel"])
            for items in anomalies.values()
            for item in items
        ]
        self.assertIn(("exp_b", "instability", "loss"), flat)
        self.assertIn(("exp_c", "regression", "loss"), flat)
        self.assertIn(("exp_d", "eval_missing", "evaluation"), flat)
        for item in [item for items in anomalies.values() for item in items]:
            self.assertIn("segment", item)
            self.assertIn("evidence", item)

    def test_difference_table_and_attribution(self):
        bundle = run(
            self.manifest_path,
            self.db_path,
            budget=24,
            report_path=self.report_path,
            full_rebuild=True,
        )
        self.assertTrue(bundle["differences"])
        for row in bundle["differences"]:
            self.assertIn(
                row["attribution"],
                {"training_stability", "data_version_comparison"},
            )
            self.assertIn("mean_diff_ci", row)
        switch_rows = bundle["version_switch_differences"]
        self.assertTrue(switch_rows)
        self.assertTrue(
            all(row["attribution"] == "data_version_switch" for row in switch_rows)
        )

    def test_ranking_excludes_uncomparable(self):
        bundle = run(
            self.manifest_path,
            self.db_path,
            budget=24,
            report_path=self.report_path,
            full_rebuild=True,
        )
        excluded = bundle["ranking"]["excluded"]
        self.assertEqual([item["experiment_id"] for item in excluded], ["exp_d"])
        ranked_ids = [
            item["experiment_id"] for item in bundle["ranking"]["overall_ranking"]
        ]
        self.assertNotIn("exp_d", ranked_ids)
        self.assertEqual(
            [item["rank"] for item in bundle["ranking"]["overall_ranking"]],
            list(range(1, len(ranked_ids) + 1)),
        )

    def test_sqlite_roundtrip_byte_identical(self):
        bundle = run(
            self.manifest_path,
            self.db_path,
            budget=24,
            report_path=self.report_path,
            full_rebuild=True,
        )
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        stored = storage.query_by_experiment(connection, "exp_a")
        self.assertIsNotNone(stored)
        self.assertEqual(
            canonical(stored["experiment"]),
            canonical(
                next(
                    item
                    for item in bundle["experiments"]
                    if item["experiment_id"] == "exp_a"
                )
            ),
        )
        version_rows = storage.query_by_data_version(connection, "v1")
        self.assertEqual(
            {item["experiment_id"] for item in version_rows["experiments"]},
            {"exp_a", "exp_b"},
        )
        mismatches = storage.verify_roundtrip(connection, bundle)
        self.assertEqual(mismatches, [])
        connection.close()

    def test_incremental_equals_full_rebuild(self):
        full = run(
            self.manifest_path,
            self.db_path,
            budget=24,
            report_path=self.report_path,
            full_rebuild=True,
        )
        full_fingerprint = bundle_fingerprint(full)

        manifest = synthetic_manifest()
        new_experiment = {
            "experiment_id": "exp_e",
            "data_version": "v3",
            "hyperparams": {"lr": 0.005},
            "records": [
                make_record(index * 10, float(index * 10), 0.8, 0.6)
                for index in range(31)
            ],
            "eval_expected": [100.0, 200.0],
        }
        for record in new_experiment["records"]:
            record["eval_observed"] = record["step"] in (100, 200)
        manifest["experiments"].append(new_experiment)
        with open(self.manifest_path, "w", encoding="utf-8") as handle:
            json.dump(manifest, handle)

        incremental = run(
            self.manifest_path,
            self.db_path,
            budget=24,
            report_path=self.report_path,
        )
        self.assertEqual(incremental["incremental"]["changed_or_new"], ["exp_e"])
        self.assertEqual(
            incremental["incremental"]["dirty_data_versions"], ["v3"]
        )
        self.assertIn("exp_a", incremental["incremental"]["reused_cached_experiments"])

        full_again = run(
            self.manifest_path,
            self.db_path,
            budget=24,
            report_path=self.report_path,
            full_rebuild=True,
        )
        self.assertEqual(
            bundle_fingerprint(incremental),
            bundle_fingerprint(full_again),
        )
        self.assertEqual(
            canonical(incremental["alignment_maps"]["exp_a"]),
            canonical(full["alignment_maps"]["exp_a"]),
        )

    def test_business_error_codes(self):
        duplicate = synthetic_manifest()
        duplicate["experiments"].append(dict(duplicate["experiments"][0]))
        with self.assertRaises(DuplicateExperimentError):
            parse_manifest(duplicate)

        bad_time = synthetic_manifest()
        bad_time["experiments"][0]["records"][0]["time"] = None
        with self.assertRaises(BadTimestampError):
            parse_manifest(bad_time)

        empty = synthetic_manifest()
        empty["experiments"][0]["records"] = []
        with self.assertRaises(EmptyMetricsError):
            parse_manifest(empty)


if __name__ == "__main__":
    unittest.main()

