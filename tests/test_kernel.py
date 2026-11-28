"""固定种子规范样本的端到端与单元核验。

运行方式（无需第三方包）::

    python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest

from hairkernel.cli import run_demo
from hairkernel.engine import HairEngine, apply_operation
from hairkernel.geometry import (
    contour_area,
    maximum_point_offset_mm,
    visible_intervals,
)
from hairkernel.lookahead import lookahead
from hairkernel.matching import full_evaluation, target_strands_for_geometry
from hairkernel.models import (
    ERR_COLOR_OUT_OF_RANGE,
    ERR_CUT_NEGATIVE,
    ERR_PERM_NEGATIVE,
    ERR_UNKNOWN_STRAND,
    BusinessError,
    Operation,
)
from hairkernel.reference import evaluation_at
from hairkernel.samplegen import (
    CANONICAL_SEED,
    SAMPLE_FILENAME,
    generate_project,
    load_project,
    save_project,
)
from hairkernel.scenarios import reachable_project


ANNOTATION_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "expected_annotation.json",
)


class CanonicalSampleTest(unittest.TestCase):
    def setUp(self) -> None:
        self.project = generate_project(CANONICAL_SEED)
        self.valid_operations = [
            operation
            for operation in self.project.operations
            if operation.index < len(self.project.operations)
        ]
        self.engine = HairEngine(self.project)
        for operation in self.valid_operations:
            self.engine.step_forward()
        self.strands = self.engine.strands

    def test_manual_geometry_annotation(self) -> None:
        target_geometry = target_strands_for_geometry(self.project)
        self.assertEqual(contour_area(self.strands), 5075)
        self.assertEqual(contour_area(target_geometry), 4650)
        self.assertEqual(maximum_point_offset_mm(self.strands, target_geometry), 20.0)

        intervals = visible_intervals(self.strands)
        self.assertEqual(intervals["S1"], [[0, 59]])
        self.assertEqual(intervals["S2"], [[60, 119]])
        self.assertEqual(intervals["S3"], [[120, 149]])
        self.assertEqual(intervals["S4"], [[150, 189]])
        self.assertEqual(intervals["S5"], [])

    def test_manual_tolerance_annotation(self) -> None:
        evaluation = full_evaluation(self.project, self.strands)
        self.assertEqual(
            evaluation["passed_strand_ids"], ["S1", "S4", "S5"]
        )
        failed = {item["strand_id"]: item for item in evaluation["failed_strand_items"]}
        self.assertEqual(set(failed), {"S2", "S3"})
        self.assertEqual(
            failed["S2"]["dimensions"]["length_mm"]["actual"], 120
        )
        self.assertEqual(
            failed["S2"]["dimensions"]["curl_radius_mm"]["actual"], 20
        )
        self.assertEqual(
            failed["S3"]["dimensions"]["length_mm"]["actual"], 150
        )
        self.assertEqual(
            failed["S3"]["dimensions"]["color"]["actual"], [100, 80, 60]
        )

    def test_contour_evaluation_annotation(self) -> None:
        evaluation = full_evaluation(self.project, self.strands)
        contour = evaluation["contour"]
        self.assertEqual(contour["area_difference_mm2"], 425)
        self.assertEqual(contour["max_point_offset_mm"], 20.0)
        self.assertFalse(contour["area_within_tolerance"])
        self.assertFalse(contour["offset_within_tolerance"])

        candidate_ids = [
            item["strand_id"] for item in evaluation["attribution"]["candidates"]
        ]
        self.assertIn("S3", candidate_ids)
        for candidate in evaluation["attribution"]["candidates"]:
            if candidate["failed_dimensions"]:
                self.assertIn("实际", candidate["explanation"])
                self.assertIn("目标", candidate["explanation"])

    def test_undo_redo_matches_full_recompute(self) -> None:
        for step in range(len(self.valid_operations) + 1):
            reference = evaluation_at(self.project, step)
            strands = self.engine.snapshot_at(step)
            incremental = {
                "step": step,
                "strands": [strand.to_dict() for strand in strands],
                "evaluation": full_evaluation(self.project, strands),
            }
            self.assertEqual(incremental, reference)

        self.engine.undo()
        self.engine.undo()
        undone = evaluation_at(self.project, self.engine.cursor)
        current = {
            "step": self.engine.cursor,
            "strands": [strand.to_dict() for strand in self.engine.strands],
            "evaluation": full_evaluation(
                self.project, self.engine.strands
            ),
        }
        self.assertEqual(current, undone)
        self.engine.redo()
        self.engine.redo()
        redone = evaluation_at(self.project, self.engine.cursor)
        current = {
            "step": self.engine.cursor,
            "strands": [strand.to_dict() for strand in self.engine.strands],
            "evaluation": full_evaluation(
                self.project, self.engine.strands
            ),
        }
        self.assertEqual(current, redone)

    def test_invalid_operations_are_rejected(self) -> None:
        strands = list(self.project.strands)
        cases = [
            Operation(1, "cut", "S1", cut_amount_mm=-1),
            Operation(2, "perm", "S1", target_radius_mm=-1),
            Operation(3, "dye", "S1", color=[0, 256, 0]),
            Operation(4, "cut", "NOPE", cut_amount_mm=1),
        ]
        expected = [
            ERR_CUT_NEGATIVE,
            ERR_PERM_NEGATIVE,
            ERR_COLOR_OUT_OF_RANGE,
            ERR_UNKNOWN_STRAND,
        ]
        for operation, code in zip(cases, expected):
            with self.assertRaises(BusinessError) as context:
                apply_operation(strands, operation)
            self.assertEqual(context.exception.code, code)
            self.assertEqual(context.exception.op_index, operation.index)
        self.assertEqual(strands, list(self.project.strands))

    def test_invalid_sequence_preserves_prior_state(self) -> None:
        engine = HairEngine(self.project)
        for _ in range(7):
            engine.step_forward()
        engine.step_forward()
        self.assertEqual(engine.cursor, 8)
        before = engine.strands
        with self.assertRaises(BusinessError) as context:
            engine.step_forward()
        self.assertEqual(context.exception.code, ERR_CUT_NEGATIVE)
        self.assertEqual(context.exception.op_index, 9)
        self.assertEqual(engine.strands, before)
        self.assertEqual(engine.cursor, 8)

    def test_lookahead_intervals_and_reachable_scenario(self) -> None:
        step_four = HairEngine(self.project)
        for _ in range(4):
            step_four.step_forward()
        report = lookahead(self.project, step_four.strands, 4)
        self.assertFalse(report["reachable"])
        adjustment_by_key = {
            (item["strand_id"], item["dimension"]): item
            for item in report["adjustments"]
        }
        self.assertEqual(
            adjustment_by_key[("S3", "length_mm")]["allowed_interval"],
            [25, 35],
        )
        self.assertEqual(
            adjustment_by_key[("S3", "color")]["allowed_interval"],
            [[85, 95], [65, 75], [45, 55]],
        )
        self.assertTrue(
            any(item["status"] == "no_remaining_operation" for item in report["adjustments"])
        )

        reachable = reachable_project()
        reachable_report = lookahead(
            reachable, list(reachable.strands), 0
        )
        self.assertTrue(reachable_report["reachable"])
        self.assertEqual(reachable_report["adjustments"], [])

    def test_deterministic_generation_and_reload(self) -> None:
        first = generate_project(CANONICAL_SEED)
        second = generate_project(CANONICAL_SEED)
        self.assertEqual(first.to_dict(), second.to_dict())
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, SAMPLE_FILENAME)
            save_project(first, path)
            loaded = load_project(path)
            reloaded = load_project(path)
            self.assertEqual(loaded.to_dict(), first.to_dict())
            self.assertEqual(reloaded.to_dict(), loaded.to_dict())

    def test_cli_writes_stable_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            summary = run_demo(CANONICAL_SEED, directory)
            expected_files = {
                SAMPLE_FILENAME,
                "step_snapshots.json",
                "contour_metrics.json",
                "tolerance_report.json",
                "attribution_report.json",
                "lookahead_report.json",
                "undo_redo_report.json",
                "run_summary.json",
            }
            self.assertEqual(set(os.listdir(directory)), expected_files)
            self.assertTrue(summary["deterministic_reload"])
            self.assertTrue(summary["undo_redo_all_equal"])
            self.assertTrue(summary["final_matches_reference"])
            self.assertTrue(summary["reachable_lookahead_confirmed"])
            for filename in expected_files:
                with open(os.path.join(directory, filename), encoding="utf-8") as handle:
                    json.load(handle)

    def test_outputs_match_manual_annotation_file(self) -> None:
        with open(ANNOTATION_PATH, encoding="utf-8") as handle:
            annotation = json.load(handle)

        target_geometry = target_strands_for_geometry(self.project)
        evaluation = full_evaluation(self.project, self.strands)
        strand_by_id = {strand.id: strand for strand in self.strands}
        intervals = visible_intervals(self.strands)

        for strand_id, expected in annotation["final_strand_values"].items():
            strand = strand_by_id[strand_id]
            self.assertEqual(strand.length_mm, expected["length_mm"])
            self.assertEqual(strand.curl_radius_mm, expected["curl_radius_mm"])
            self.assertEqual(strand.color, expected["color"])
            self.assertEqual(intervals[strand_id], expected["visible_intervals"])

        contour = evaluation["contour"]
        self.assertEqual(
            contour["area_difference_mm2"],
            annotation["contour"]["area_difference_mm2"],
        )
        self.assertEqual(
            contour["max_point_offset_mm"],
            annotation["contour"]["max_point_offset_mm"],
        )
        self.assertEqual(
            contour_area(target_geometry),
            annotation["contour"]["target_area_mm2"],
        )
        self.assertEqual(
            evaluation["passed_strand_ids"],
            annotation["tolerance"]["passed_strand_ids"],
        )
        self.assertEqual(
            sorted(item["strand_id"] for item in evaluation["failed_strand_items"]),
            sorted(annotation["tolerance"]["failed_strand_ids"]),
        )


if __name__ == "__main__":
    unittest.main()
