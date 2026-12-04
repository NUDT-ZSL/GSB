"""Regression tests for validation, analysis, determinism, and incremental mode."""

from __future__ import annotations

import copy
import unittest

from aircraft_checker.analysis import (
    analyze_model,
    compare_snapshots,
    snapshot_from_analysis,
)
from aircraft_checker.errors import BusinessError
from aircraft_checker.generator import generate_benchmark
from aircraft_checker.incremental import apply_adjustments
from aircraft_checker.model import load_model_data


def manual_model_data(include_second_fastener: bool = False) -> dict:
    fasteners = [
        {
            "id": "FST-A-B",
            "part_a": "A",
            "part_b": "B",
            "face_a": "LEFT",
            "face_b": "RIGHT",
            "note": "跨分支冲突",
        }
    ]
    if include_second_fastener:
        fasteners.append(
            {
                "id": "FST-A-B-2",
                "part_a": "B",
                "part_b": "A",
                "face_a": "BACK",
                "face_b": "FRONT",
                "note": "同一冲突对的第二条记录",
            }
        )
    return {
        "seed": 42,
        "root_id": "R",
        "gravity": [0.0, 0.0, -1.0],
        "components": [
            {
                "id": "R",
                "parent_id": None,
                "name": "根",
                "weight_kg": 10,
                "pose": {"position_m": [0, 0, 0], "rotation_deg": [0, 0, 0]},
                "bbox": {"size_m": [1, 1, 1], "center_m": [0, 0, 0]},
            },
            {
                "id": "A",
                "parent_id": "R",
                "name": "中间件A",
                "weight_kg": 2,
                "pose": {"position_m": [0, 0, 1], "rotation_deg": [0, 0, 0]},
                "bbox": {"size_m": [0.5, 0.5, 0.5], "center_m": [0, 0, 1]},
            },
            {
                "id": "A1",
                "parent_id": "A",
                "name": "后置部件A1",
                "weight_kg": 1,
                "pose": {"position_m": [0, 0, 1.5], "rotation_deg": [0, 0, 0]},
                "bbox": {"size_m": [0.3, 0.3, 0.3], "center_m": [0, 0, 1.5]},
            },
            {
                "id": "B",
                "parent_id": "R",
                "name": "另一分支B",
                "weight_kg": 2,
                "pose": {"position_m": [1, 0, 1], "rotation_deg": [0, 0, 0]},
                "bbox": {"size_m": [0.5, 0.5, 0.5], "center_m": [1, 0, 1]},
            },
        ],
        "support_contacts": [
            {
                "id": "SC-A",
                "child_id": "A",
                "parent_id": "R",
                "child_face": "BOTTOM",
                "parent_face": "TOP",
                "tolerance_deg": 5,
            },
            {
                "id": "SC-A1",
                "child_id": "A1",
                "parent_id": "A",
                "child_face": "BOTTOM",
                "parent_face": "TOP",
                "tolerance_deg": 5,
            },
            {
                "id": "SC-B",
                "child_id": "B",
                "parent_id": "R",
                "child_face": "BOTTOM",
                "parent_face": "TOP",
                "tolerance_deg": 5,
            },
        ],
        "fasteners": fasteners,
        "disassembly_order": [
            {
                "step": 1,
                "component_id": "A",
                "action": "remove",
                "requires_removed": [],
            }
        ],
    }


class ValidationTests(unittest.TestCase):
    def assert_error_code(self, data: dict, code: str) -> None:
        with self.assertRaises(BusinessError) as context:
            load_model_data(data, "test")
        self.assertEqual(context.exception.code, code)

    def test_missing_parent_is_e_ref(self) -> None:
        data = manual_model_data()
        data["components"][1]["parent_id"] = "MISSING"
        self.assert_error_code(data, "E_REF")

    def test_missing_parent_key_is_e_ref(self) -> None:
        data = manual_model_data()
        del data["components"][1]["parent_id"]
        self.assert_error_code(data, "E_REF")

    def test_nonpositive_weight_is_e_pose(self) -> None:
        data = manual_model_data()
        data["components"][1]["weight_kg"] = 0
        self.assert_error_code(data, "E_POSE")

    def test_nonfinite_pose_is_e_pose(self) -> None:
        data = manual_model_data()
        data["components"][1]["pose"]["rotation_deg"] = [float("nan"), 0, 0]
        self.assert_error_code(data, "E_POSE")

    def test_dangling_fastener_is_e_input(self) -> None:
        data = manual_model_data()
        data["fasteners"][0]["part_b"] = "MISSING"
        self.assert_error_code(data, "E_INPUT")

    def test_dangling_support_is_e_input(self) -> None:
        data = manual_model_data()
        data["support_contacts"][0]["parent_id"] = "MISSING"
        self.assert_error_code(data, "E_INPUT")

    def test_out_of_order_removal_dependency_is_e_input(self) -> None:
        data = manual_model_data()
        data["disassembly_order"] = [
            {
                "step": 1,
                "component_id": "A",
                "action": "remove",
                "requires_removed": ["A1"],
            },
            {
                "step": 2,
                "component_id": "A1",
                "action": "remove",
                "requires_removed": [],
            },
        ]
        self.assert_error_code(data, "E_INPUT")


class AnalysisTests(unittest.TestCase):
    def test_closed_chain_conflict_and_reachability(self) -> None:
        model = load_model_data(manual_model_data(True), "manual")
        analysis = analyze_model(model)
        self.assertTrue(
            all(
                item["closed"]
                for item in analysis["support"]["by_component"].values()
            )
        )
        self.assertEqual(
            analysis["connectivity"]["conflicts"][0]["component_pair"],
            ["A", "B"],
        )
        self.assertEqual(
            analysis["connectivity"]["conflicts"][0]["fastener_ids"],
            ["FST-A-B", "FST-A-B-2"],
        )
        self.assertEqual(
            analysis["reachability"]["by_component"]["A1"]["status"],
            "blocked",
        )
        self.assertEqual(
            analysis["reachability"]["by_component"]["A1"]["blocking_source"][
                "component_id"
            ],
            "A",
        )
        self.assertEqual(
            analysis["reachability"]["by_component"]["B"]["status"],
            "accessible",
        )

    def test_generated_truth_and_incremental_equivalence(self) -> None:
        benchmark = generate_benchmark(20261205)
        model = load_model_data(benchmark["model"], "generated")
        baseline = analyze_model(model)
        self.assertEqual(
            sorted(
                item["component_id"]
                for item in baseline["support"]["dangling"]
            ),
            sorted(benchmark["truth"]["dangling_component_ids"]),
        )
        self.assertEqual(
            [item["component_pair"] for item in baseline["connectivity"]["conflicts"]],
            benchmark["truth"]["conflict_pairs"],
        )
        self.assertEqual(
            [
                fastener_id
                for item in baseline["connectivity"]["conflicts"]
                for fastener_id in item["fastener_ids"]
            ],
            benchmark["truth"]["conflict_fastener_ids"],
        )
        missing = benchmark["truth"]["missing_fasteners"][0]
        adjustments = {
            "pose_adjustments": [
                {
                    "component_id": "FRAME-FWD",
                    "rotation_deg": [0.0, 0.0, 0.0],
                }
            ],
            "fastener_additions": [
                {
                    "id": missing["id"],
                    "part_a": missing["part_a"],
                    "part_b": missing["part_b"],
                    "face_a": missing["face_a"],
                    "face_b": missing["face_b"],
                }
            ],
        }
        result = apply_adjustments(model, adjustments, baseline)
        self.assertTrue(result["comparison"]["equal_to_full"])
        self.assertEqual(result["comparison"]["differences"], [])
        self.assertEqual(result["incremental_analysis"]["summary"]["dangling_count"], 0)
        self.assertNotEqual(
            set(result["recompute_scope"]["recomputed_component_ids"]),
            set(model.components),
        )


class DeterminismTests(unittest.TestCase):
    def test_same_seed_snapshots_are_identical(self) -> None:
        first = generate_benchmark(20261205)
        second = generate_benchmark(20261205)
        first_analysis = analyze_model(load_model_data(first["model"], "first"))
        second_analysis = analyze_model(load_model_data(second["model"], "second"))
        comparison = compare_snapshots(
            snapshot_from_analysis(first_analysis),
            snapshot_from_analysis(second_analysis),
        )
        self.assertTrue(comparison["equal"])
        self.assertEqual(comparison["difference_count"], 0)

    def test_different_seeds_change_generated_dimensions(self) -> None:
        first = generate_benchmark(20261205)
        second = generate_benchmark(20261206)
        first_component = first["model"]["components"][0]
        second_component = second["model"]["components"][0]
        self.assertNotEqual(
            first_component["weight_kg"],
            second_component["weight_kg"],
        )


if __name__ == "__main__":
    unittest.main()
