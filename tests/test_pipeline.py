from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

from dispatch_analytics.normalization import normalize_center_code
from dispatch_analytics.pipeline import run_pipeline
from generate_data import generate


def _read_json(path: Path):
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


class NormalizationTests(unittest.TestCase):
    def test_alias_rules(self) -> None:
        self.assertEqual(normalize_center_code(" hz-01 "), "HZ01")
        self.assertEqual(normalize_center_code("ＨＺ＿０１"), "HZ01")
        self.assertEqual(normalize_center_code("HZ.01"), "HZ01")


class EndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory()
        root = Path(cls.temp.name)
        cls.data = root / "data"
        cls.reports = root / "reports"
        cls.snapshot = root / "artifacts" / "snapshot.json"
        generate(cls.data)
        cls.first_run = run_pipeline(
            data_root=cls.data,
            report_root=cls.reports,
            snapshot_path=cls.snapshot,
            versions=["v1", "v2"],
            reset=True,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp.cleanup()

    def test_generation_is_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as other:
            other_data = Path(other) / "data"
            summary = generate(other_data)
            first = _read_json(self.data / "generation_summary.json")
            self.assertEqual(summary["tree_digest"], first["tree_digest"])

    def test_both_versions_match_independent_baseline(self) -> None:
        for version in ("v1", "v2"):
            report = _read_json(self.reports / version / "consistency_report.json")
            self.assertTrue(report["consistent"])
            self.assertEqual(report["difference_count"], 0)
            self.assertEqual(report["differences"], [])
        acceptance = _read_json(self.reports / "latest_summary.json")["acceptance"]
        self.assertTrue(acceptance["passed"])

    def test_incremental_scope_and_unaffected_state(self) -> None:
        summary = self.first_run["v2"]
        self.assertEqual(summary["snapshot_action"], "INCREMENTAL_APPEND")
        self.assertEqual(summary["affected_group_count"], 3)
        state_v1 = _read_json(self.reports / "v1" / "aggregate_state.json")["groups"]
        state_v2 = _read_json(self.reports / "v2" / "aggregate_state.json")["groups"]
        with (self.reports / "v2" / "affected_groups.csv").open(encoding="utf-8") as handle:
            v2_affected_rows = list(csv.DictReader(handle))
        affected_keys = {
            f"{row['region']}\u241f{row['center_code']}" for row in v2_affected_rows
        }
        for key in set(state_v1) - affected_keys:
            self.assertEqual(state_v1[key], state_v2[key])

    def test_duplicates_and_misalignment_are_reported(self) -> None:
        with (self.reports / "v2" / "conflict_records.csv").open(encoding="utf-8") as handle:
            conflicts = list(csv.DictReader(handle))
        conflict_types = {row["conflict_type"] for row in conflicts}
        self.assertIn("exact_duplicate", conflict_types)
        self.assertIn("duplicate_conflict", conflict_types)
        self.assertIn("timestamp_misalignment", conflict_types)
        dedup = self.first_run["v2"]["dedup"]
        self.assertGreater(dedup["dispatch"]["exact_duplicates_removed"], 0)
        self.assertGreater(dedup["path"]["conflicting_duplicates_removed"], 0)

    def test_scores_are_sorted_and_use_integer_components(self) -> None:
        with (self.reports / "v2" / "delayed_waybill_scores.csv").open(encoding="utf-8") as handle:
            scores = list(csv.DictReader(handle))
        self.assertTrue(scores)
        keys = [
            (
                -int(row["score"]),
                row["waybill_no"],
                row["first_dispatch_time"],
                row["node_keys"].split("|")[0],
            )
            for row in scores
        ]
        self.assertEqual(keys, sorted(keys))
        for row in scores:
            self.assertEqual(
                int(row["score"]),
                int(row["mileage_component"]) + int(row["retention_component"]),
            )
        stability = _read_json(self.reports / "v2" / "delayed_score_report.json")[
            "cross_batch_stability"
        ]
        self.assertTrue(stability["applicable"])
        self.assertTrue(stability["relative_order_preserved"])
        self.assertTrue(stability["same_score_groups_sorted_by_waybill"])

    def test_snapshot_version_reuse_and_version_replacement(self) -> None:
        resumed = run_pipeline(
            data_root=self.data,
            report_root=self.reports,
            snapshot_path=self.snapshot,
            versions=["v2"],
            reset=False,
        )
        self.assertEqual(resumed["v2"]["snapshot_action"], "CACHED_STATE_REUSED")
        snapshot = _read_json(self.snapshot)
        self.assertEqual(snapshot["dataset_version"], "v2")
        self.assertIn("mapping", snapshot["normalization"])
        self.assertIn("order", snapshot["selected_join"])
        self.assertIn("estimate_actual_reconciliation", snapshot)
        self.assertIn("affected_groups", snapshot)

        replaced = run_pipeline(
            data_root=self.data,
            report_root=self.reports,
            snapshot_path=self.snapshot,
            versions=["v1"],
            reset=False,
        )
        self.assertEqual(replaced["v1"]["snapshot_action"], "FULL_REPLACE")
        self.assertEqual(_read_json(self.snapshot)["dataset_version"], "v1")

        appended = run_pipeline(
            data_root=self.data,
            report_root=self.reports,
            snapshot_path=self.snapshot,
            versions=["v2"],
            reset=False,
        )
        self.assertEqual(appended["v2"]["snapshot_action"], "INCREMENTAL_APPEND")
        self.assertEqual(_read_json(self.snapshot)["dataset_version"], "v2")


if __name__ == "__main__":
    unittest.main()
