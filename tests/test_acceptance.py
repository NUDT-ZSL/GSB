"""Acceptance tests for deterministic filtering, ledgers, and configuration."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

from plankton_nms.analysis import (
    PREFILTER_MISDELETE,
    build_comparison_report,
    compare_reports,
    compute_count_deviations,
)
from plankton_nms.config import ConfigError, build_run_config
from plankton_nms.iou import pairwise_iou_matrix, pairwise_iou_scalar
from plankton_nms.operators import (
    RETAINED,
    prefilter_candidates,
    serial_nms,
    vectorized_nms,
)
from plankton_nms.persistence import (
    query_candidate,
    query_category,
    write_run_to_sqlite,
)
from plankton_nms.synthesis import (
    CandidateBatch,
    load_batch,
    save_batch,
    synthesize_candidates,
)


def _manual_batch() -> CandidateBatch:
    config = build_run_config(91, 0.5, 0.3)
    candidate_ids = np.arange(6, dtype=np.int64)
    boxes = np.asarray(
        [
            [0.0, 0.0, 10.0, 10.0],
            [1.0, 1.0, 10.0, 10.0],
            [200.0, 200.0, 10.0, 10.0],
            [300.0, 300.0, 10.0, 10.0],
            [0.0, 0.0, 10.0, 10.0],
            [400.0, 400.0, 0.0, 10.0],
        ],
        dtype=np.float64,
    )
    scores = np.asarray([0.9, 0.8, 0.29, 0.9, 0.7, 0.5], dtype=np.float64)
    category_ids = np.asarray([0, 0, 0, 0, 1, 0], dtype=np.int64)
    view_ids = np.zeros(6, dtype=np.int64)
    group_ids = np.asarray([0, 0, 1, 2, 3, 4], dtype=np.int64)
    return CandidateBatch(
        candidate_ids=candidate_ids,
        boxes=boxes,
        scores=scores,
        category_ids=category_ids,
        view_ids=view_ids,
        group_ids=group_ids,
        truth_ids={0: (0, 3, 5), 1: (4,)},
        class_names=("a", "b"),
        config=config,
    )


class AcceptanceTests(unittest.TestCase):
    def test_generation_is_deterministic_and_covers_required_cases(self) -> None:
        first = synthesize_candidates(77, 0.5, 0.3, views=5)
        second = synthesize_candidates(77, 0.5, 0.3, views=5)
        for field in (
            "candidate_ids",
            "boxes",
            "scores",
            "category_ids",
            "view_ids",
            "group_ids",
        ):
            np.testing.assert_array_equal(
                getattr(first, field),
                getattr(second, field),
            )
        self.assertEqual(first.truth_ids, second.truth_ids)
        self.assertEqual(first.category_count, 6)
        self.assertTrue(np.any(first.scores < 0.3))
        self.assertTrue(all(first.truth_ids.values()))

        cross_category_overlap = False
        for view_id in np.unique(first.view_ids):
            view_rows = np.flatnonzero(first.view_ids == view_id)
            for left_offset, left_row in enumerate(view_rows):
                for right_row in view_rows[left_offset + 1 :]:
                    if first.category_ids[left_row] == first.category_ids[right_row]:
                        continue
                    if np.array_equal(first.boxes[left_row], first.boxes[right_row]):
                        cross_category_overlap = True
                        break
                if cross_category_overlap:
                    break
            if cross_category_overlap:
                break
        self.assertTrue(cross_category_overlap)

    def test_same_category_duplicate_groups_reach_threshold(self) -> None:
        batch = synthesize_candidates(11, 0.5, 0.3, views=3)
        for group_id in np.unique(batch.group_ids):
            rows = np.flatnonzero(batch.group_ids == group_id)
            if len(rows) < 2:
                continue
            boxes = batch.boxes[rows]
            matrix, valid = pairwise_iou_matrix(boxes)
            off_diagonal = ~np.eye(len(rows), dtype=bool)
            self.assertTrue(np.all(valid[off_diagonal]))
            self.assertTrue(np.all(matrix[off_diagonal] >= 0.5))

    def test_iou_matrix_matches_scalar_reference_and_marks_zero_area(self) -> None:
        boxes = np.asarray(
            [
                [0.0, 0.0, 10.0, 10.0],
                [5.0, 5.0, 10.0, 10.0],
                [0.0, 0.0, 0.0, 10.0],
                [100.0, 100.0, 10.0, 10.0],
            ],
            dtype=np.float64,
        )
        matrix, valid = pairwise_iou_matrix(boxes)
        self.assertEqual(matrix.shape, (4, 4))
        for left in range(4):
            for right in range(4):
                scalar = pairwise_iou_scalar(boxes[left], boxes[right])
                if np.isnan(scalar):
                    self.assertFalse(valid[left, right])
                    self.assertTrue(np.isnan(matrix[left, right]))
                else:
                    self.assertTrue(valid[left, right])
                    self.assertLessEqual(abs(scalar - matrix[left, right]), 1e-6)
        self.assertFalse(valid[2, 2])

    def test_prefilter_tie_break_zero_area_and_sources(self) -> None:
        batch = _manual_batch()
        prefiltered, remaining = prefilter_candidates(batch, 0.3)
        self.assertEqual(prefiltered.tolist(), [2])
        self.assertEqual(remaining.tolist(), [0, 1, 3, 4, 5])

        vectorized = vectorized_nms(batch)
        serial = serial_nms(batch)
        self.assertEqual(vectorized.prefiltered_ids, (2,))
        self.assertEqual(vectorized.retained_ids, (0, 3, 4, 5))
        self.assertEqual(len(vectorized.suppression_ledger), 1)
        entry = vectorized.suppression_ledger[0]
        self.assertEqual((entry.candidate_id, entry.source_id), (1, 0))
        self.assertGreaterEqual(entry.iou, 0.5)
        self.assertNotIn(entry.source_id, vectorized.prefiltered_ids)
        self.assertEqual(vectorized.decisions[3].status, RETAINED)
        self.assertEqual(vectorized.decisions[5].status, RETAINED)

        for candidate_id in batch.candidate_ids:
            vector_decision = vectorized.decisions[int(candidate_id)]
            serial_decision = serial.decisions[int(candidate_id)]
            self.assertEqual(vector_decision.status, serial_decision.status)
            self.assertEqual(vector_decision.source_id, serial_decision.source_id)
            self.assertEqual(vector_decision.iou, serial_decision.iou)

    def test_truth_comparison_has_zero_deviation_on_synthetic_batch(self) -> None:
        batch = synthesize_candidates(29, 0.5, 0.3, views=5)
        result = vectorized_nms(batch)
        deviations = compute_count_deviations(batch, result)
        for deviation in deviations:
            self.assertEqual(deviation.deviation, 0)
            self.assertEqual(deviation.deviation_source, "none")
            self.assertIsNone(deviation.first_mismatch_id)

    def test_comparison_report_and_deterministic_replay(self) -> None:
        batch = synthesize_candidates(31, 0.5, 0.3, views=5)
        vectorized = vectorized_nms(batch)
        serial = serial_nms(batch)
        deviations = compute_count_deviations(batch, vectorized)
        report = build_comparison_report(batch, vectorized, serial, deviations)
        self.assertTrue(report["consistency"]["per_candidate_consistent"])
        self.assertEqual(report["consistency"]["mismatch_candidate_ids"], [])
        self.assertEqual(len(report["comparison_table"]), batch.candidate_count)
        self.assertEqual(
            compare_reports(report, report)["status"],
            "matched",
        )

    def test_sqlite_roundtrip_and_candidate_category_queries(self) -> None:
        batch = synthesize_candidates(41, 0.5, 0.3, views=4)
        result = vectorized_nms(batch)
        deviations = compute_count_deviations(batch, result)
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "ledgers.sqlite3"
            run_id = write_run_to_sqlite(
                database,
                batch,
                result,
                deviations,
                run_id="test-run",
            )
            self.assertEqual(run_id, "test-run")

            connection = sqlite3.connect(database)
            try:
                tables = {
                    row[0]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    )
                }
                self.assertIn("retained_boxes", tables)
                self.assertIn("suppression_ledger", tables)
                self.assertIn("prefilter_ledger", tables)
                self.assertIn("count_deviations", tables)
            finally:
                connection.close()

            retained_id = result.retained_ids[0]
            lookup = query_candidate(database, retained_id, run_id="test-run")
            self.assertEqual(lookup["decision"], "retained")
            self.assertTrue(lookup["retained"])

            if result.suppression_ledger:
                suppressed_id = result.suppression_ledger[0].candidate_id
                suppression_lookup = query_candidate(
                    database,
                    suppressed_id,
                    run_id="test-run",
                )
                self.assertEqual(suppression_lookup["decision"], "suppressed")
                self.assertIsNotNone(suppression_lookup["suppressed_by"])

            prefiltered_id = result.prefiltered_ids[0]
            prefilter_lookup = query_candidate(
                database,
                prefiltered_id,
                run_id="test-run",
            )
            self.assertEqual(prefilter_lookup["decision"], "prefiltered")

            category_lookup = query_category(database, 0, run_id="test-run")
            self.assertEqual(category_lookup["count_deviation"]["deviation"], 0)

    def test_prefilter_mismatch_source_is_reported(self) -> None:
        batch = _manual_batch()
        batch_with_bad_truth = CandidateBatch(
            candidate_ids=batch.candidate_ids,
            boxes=batch.boxes,
            scores=batch.scores,
            category_ids=batch.category_ids,
            view_ids=batch.view_ids,
            group_ids=batch.group_ids,
            truth_ids={0: (0, 2, 3, 5), 1: (4,)},
            class_names=batch.class_names,
            config=batch.config,
        )
        result = vectorized_nms(batch_with_bad_truth)
        deviations = compute_count_deviations(batch_with_bad_truth, result)
        category_zero = next(
            entry for entry in deviations if entry.category_id == 0
        )
        self.assertEqual(category_zero.deviation, -1)
        self.assertEqual(category_zero.first_mismatch_id, 2)
        self.assertEqual(category_zero.deviation_source, PREFILTER_MISDELETE)

    def test_cli_e_config_does_not_create_database_or_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "should-not-exist.sqlite3"
            output = Path(directory) / "should-not-exist.npz"
            where = Path(__file__).resolve().parents[1] / "run_vectorized.py"
            missing_threshold = subprocess.run(
                [
                    sys.executable,
                    str(where),
                    "--seed",
                    "5",
                    "--confidence-min",
                    "0.3",
                    "--db",
                    str(database),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(missing_threshold.returncode, 2)
            payload = json.loads(missing_threshold.stderr)
            self.assertEqual(payload["code"], "E_CONFIG")
            self.assertEqual(payload["config_key"], "iou_threshold")
            self.assertFalse(database.exists())

            bad_confidence = subprocess.run(
                [
                    sys.executable,
                    str(where),
                    "--seed",
                    "5",
                    "--iou-threshold",
                    "0.5",
                    "--confidence-min",
                    "nan",
                    "--db",
                    str(database),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(bad_confidence.returncode, 2)
            payload = json.loads(bad_confidence.stderr)
            self.assertEqual(payload["code"], "E_CONFIG")
            self.assertEqual(payload["config_key"], "confidence_min")
            self.assertFalse(database.exists())
            self.assertFalse(output.exists())

    def test_npz_roundtrip_preserves_candidate_tensor(self) -> None:
        batch = synthesize_candidates(51, 0.4, 0.2, views=3)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "candidates.npz"
            save_batch(path, batch)
            loaded = load_batch(path)
        for field in (
            "candidate_ids",
            "boxes",
            "scores",
            "category_ids",
            "view_ids",
            "group_ids",
        ):
            np.testing.assert_array_equal(
                getattr(batch, field),
                getattr(loaded, field),
            )
        self.assertEqual(batch.truth_ids, loaded.truth_ids)

    def test_config_validation_rejects_invalid_items(self) -> None:
        with self.assertRaises(ConfigError) as missing:
            build_run_config(1, None, 0.3)
        self.assertEqual(missing.exception.code, "E_CONFIG")
        self.assertEqual(missing.exception.config_key, "iou_threshold")

        with self.assertRaises(ConfigError) as invalid:
            build_run_config(1, 0.5, -0.1)
        self.assertEqual(invalid.exception.code, "E_CONFIG")
        self.assertEqual(invalid.exception.config_key, "confidence_min")


if __name__ == "__main__":
    unittest.main()
