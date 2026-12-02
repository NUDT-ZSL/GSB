from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from dental_workbench.editing import add_adjacency, remove_adjacency
from dental_workbench.errors import BusinessError
from dental_workbench.generator import SAMPLE_SEED, write_sample
from dental_workbench.geometry import triangles_intersect
from dental_workbench.loader import load_document, load_model, models_equal_pointwise
from dental_workbench.mesher import boundary_sample_sets
from dental_workbench.model import MeshParameters
from dental_workbench.sampling import curvature_subdivision_level


class WorkbenchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory()
        cls.sample = Path(cls.temp.name) / "sample.json"
        write_sample(cls.sample, seed=SAMPLE_SEED)
        cls.model = load_model(cls.sample)
        cls.document = json.loads(cls.sample.read_text(encoding="utf-8"))

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp.cleanup()

    def test_repeated_load_is_pointwise_equal(self) -> None:
        again = load_model(self.sample)
        self.assertTrue(models_equal_pointwise(self.model, again))

    def test_missing_control_point_reports_patch_and_field(self) -> None:
        document = json.loads(json.dumps(self.document))
        document["patches"][0]["control_points"][0][0][0] = None
        with self.assertRaises(BusinessError) as context:
            load_document(document)
        self.assertEqual(context.exception.code, "E_SURF")
        self.assertIsNotNone(context.exception.patch_id)
        self.assertEqual(context.exception.field, "control_points")

    def test_missing_neighbor_reports_edge_field(self) -> None:
        document = json.loads(json.dumps(self.document))
        patch = next(
            item for item in document["patches"] if item["patch_id"] == "crown_r1c2"
        )
        patch["neighbors"]["u_max"] = "missing_neighbor"
        with self.assertRaises(BusinessError) as context:
            load_document(document)
        self.assertEqual(context.exception.code, "E_SURF")
        self.assertEqual(context.exception.field, "neighbors.u_max")

    def test_parameter_outside_domain_reports_interval(self) -> None:
        with self.assertRaises(BusinessError) as context:
            self.model.patches["crown_r1c2"].evaluate(1.2, 0.5)
        self.assertEqual(context.exception.code, "E_PARA")
        self.assertEqual(context.exception.field, "u")
        self.assertEqual(context.exception.allowed, [0.0, 1.0])

    def test_curvature_level_mapping_is_monotone(self) -> None:
        parameters = MeshParameters()
        values = [0.1, 0.5, 1.0, 2.0, 5.0, 10.0, 25.0, 100.0]
        levels = [
            curvature_subdivision_level(value, 3.0, parameters) for value in values
        ]
        self.assertTrue(all(a <= b for a, b in zip(levels, levels[1:])))
        tighter = MeshParameters(max_chord_error=0.01)
        tight_levels = [
            curvature_subdivision_level(value, 3.0, tighter) for value in values
        ]
        self.assertTrue(all(a <= b for a, b in zip(levels, tight_levels)))

    def test_shared_boundary_samples_are_identical(self) -> None:
        parameters = MeshParameters()
        samples = boundary_sample_sets(self.model, parameters)
        first = samples["crown_r1c2"]["u_min"]
        second = samples["crown_r1c1"]["u_max"]
        self.assertTrue(first.shared and second.shared)
        self.assertEqual(first.count, second.count)
        self.assertTrue(np.array_equal(first.xyz, second.xyz))

    def test_geometric_intersection_and_shared_edge_exemption(self) -> None:
        first = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
        crossing = np.array(
            [[0.2, 0.2, -1.0], [0.2, 0.2, 1.0], [0.8, 0.1, 0.0]]
        )
        adjacent = np.array(
            [[1.0, 0.0, 0.0], [1.0, 1.0, 0.0], [0.0, 1.0, 0.0]]
        )
        self.assertTrue(triangles_intersect(first, crossing, (0, 1, 2), (3, 4, 5)))
        self.assertFalse(triangles_intersect(first, adjacent, (0, 1, 2), (1, 6, 7)))

    def test_adjacency_removal_and_addition_update_dependencies(self) -> None:
        before = self.model.dependency_set("crown_r1c2")
        removed = remove_adjacency(self.model, "crown_r1c2", "u_min")
        after_remove = removed.dependency_set("crown_r1c2")
        self.assertEqual(before, sorted(before))
        self.assertNotIn("crown_r1c1", after_remove)
        restored = add_adjacency(
            removed, "crown_r1c2", "u_min", "crown_r1c1"
        )
        self.assertIn("crown_r1c1", restored.dependency_set("crown_r1c2"))


if __name__ == "__main__":
    unittest.main()
