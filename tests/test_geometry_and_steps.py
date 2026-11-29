from __future__ import annotations

import copy
import unittest

from rpd_kernel.geometry import measure_tooth
from rpd_kernel.kernel import DesignKernel

from .helpers import load_annotations, load_project


class GeometryAndStepTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.project = load_project()
        cls.annotations = load_annotations()
        cls.kernel = DesignKernel(cls.project)
        cls.snapshots = cls.kernel.replay()

    def test_initial_geometry_matches_frozen_truth(self):
        actual = {
            tooth["tooth_id"]: tooth for tooth in self.snapshots[0]["teeth"]
        }
        for expected in self.annotations["initial_geometry"]:
            tooth = actual[expected["tooth_id"]]
            self.assertEqual(
                tooth["undercut_depth_um"],
                expected["undercut_depth_um"],
            )
            self.assertAlmostEqual(
                tooth["axial_convergence_deg"],
                expected["axial_convergence_deg"],
                places=6,
            )
            self.assertEqual(
                tooth["governing_aspect"],
                expected["governing_aspect"],
            )
            self.assertIn("projection", tooth["insertion_basis"])
            self.assertIn("convergence", tooth["insertion_basis"])
            self.assertEqual(len(tooth["aspects"]), 8)

    def test_measurement_is_deterministic(self):
        tooth = self.project.teeth["T16"]
        state = self.project.initial_state()
        first = measure_tooth(
            tooth,
            state["teeth"]["T16"],
            self.project.insertion_direction,
        ).to_dict()
        second = measure_tooth(
            tooth,
            state["teeth"]["T16"],
            self.project.insertion_direction,
        ).to_dict()
        self.assertEqual(first, second)

    def test_every_step_metric_and_label_matches_annotation(self):
        expected_steps = self.annotations["steps"]
        self.assertEqual(len(self.snapshots), len(expected_steps))
        for snapshot, expected in zip(self.snapshots, expected_steps):
            self.assertEqual(snapshot["step"], expected["step"])
            self.assertEqual(snapshot["operation"]["id"], expected["operation_id"])
            self.assertEqual(snapshot["design_status"], expected["design_status"])
            self.assertEqual(
                snapshot["design_primary_label"],
                expected["design_primary_label"],
            )
            self.assertEqual(snapshot["failure_codes"], expected["failure_codes"])
            self.assertEqual(snapshot["deviation"], expected["deviation"])
            self.assertEqual(snapshot["snapshot_hash"], expected["snapshot_hash"])
            actual_components = {
                item["component_id"]: item for item in snapshot["components"]
            }
            for component_truth in expected["components"]:
                component = actual_components[component_truth["component_id"]]
                for field_name in (
                    "retention_force_mn",
                    "interference_um",
                    "fit_gap_shortfall_um",
                    "geometric_overlap_um",
                    "status",
                    "primary_label",
                    "failure_codes",
                ):
                    self.assertEqual(
                        component[field_name],
                        component_truth[field_name],
                        msg=f"step {expected['step']} {component['component_id']} {field_name}",
                    )
            actual_teeth = {item["tooth_id"]: item for item in snapshot["teeth"]}
            for tooth_truth in expected["teeth"]:
                tooth = actual_teeth[tooth_truth["tooth_id"]]
                self.assertEqual(
                    tooth["undercut_depth_um"],
                    tooth_truth["undercut_depth_um"],
                )
                self.assertAlmostEqual(
                    tooth["axial_convergence_deg"],
                    tooth_truth["axial_convergence_deg"],
                    places=6,
                )

    def test_metrics_are_integer_micrometres_or_millinewtons(self):
        for snapshot in self.snapshots:
            for component in snapshot["components"]:
                if component["retention_force_mn"] is not None:
                    self.assertIsInstance(component["retention_force_mn"], int)
                if component["interference_um"] is not None:
                    self.assertIsInstance(component["interference_um"], int)
                if component["fit_gap_shortfall_um"] is not None:
                    self.assertIsInstance(component["fit_gap_shortfall_um"], int)
                if component["geometric_overlap_um"] is not None:
                    self.assertIsInstance(component["geometric_overlap_um"], int)

    def test_same_sequence_produces_identical_snapshots(self):
        second_kernel = DesignKernel(self.project)
        second = second_kernel.replay()
        self.assertEqual(self.snapshots, second)

    def test_rejected_operation_does_not_change_state(self):
        kernel = DesignKernel(self.project)
        kernel.replay()
        before = copy.deepcopy(kernel.state)
        before_hash = kernel.state_hash()
        snapshot = kernel.apply_operation(
            {
                "id": "OP-BAD",
                "kind": "place_clasp",
                "target": "C16",
                "params": {"arm_length_um": 20000},
                "path": "$.operations[99]",
            }
        )
        self.assertEqual(snapshot["operation_status"], "REJECTED")
        self.assertEqual(snapshot["status"], "OPERATION_REJECTED")
        self.assertEqual(
            snapshot["operation_failure"]["code"],
            "E_OPERATION_PARAM_OUT_OF_RANGE",
        )
        self.assertEqual(snapshot["state_hash"], before_hash)
        self.assertTrue(snapshot["state_unchanged"])
        self.assertEqual(kernel.state, before)

    def test_rejected_operation_snapshot_is_reproducible(self):
        operation = {
            "id": "OP-BAD",
            "kind": "place_base",
            "target": "B16",
            "params": {"offset_um": [9999, 0]},
            "path": "$.operations[99]",
        }
        first = DesignKernel(self.project)
        first.replay()
        first_snapshot = first.apply_operation(operation)
        second = DesignKernel(self.project)
        second.replay()
        second_snapshot = second.apply_operation(operation)
        self.assertEqual(first_snapshot, second_snapshot)

    def test_artificial_tooth_can_be_updated_without_numeric_metrics(self):
        kernel = DesignKernel(self.project)
        snapshot = kernel.apply_operation(
            {
                "id": "OP-ART",
                "kind": "place_artificial_tooth",
                "target": "A16",
                "params": {"position_um": [100, 100, 6800], "rotation_deg": 2.0},
            }
        )
        self.assertEqual(snapshot["operation_status"], "APPLIED")
        component = {
            item["component_id"]: item for item in snapshot["components"]
        }["A16"]
        self.assertEqual(component["state"]["position_um"], [100, 100, 6800])
        self.assertEqual(component["status"], "NOT_APPLICABLE")
        self.assertIsNone(component["retention_force_mn"])
        self.assertIsNone(component["interference_um"])


if __name__ == "__main__":
    unittest.main()
