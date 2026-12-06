from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np

from composite_inspection.boundaries import BoundarySet, parse_boundaries
from composite_inspection.generator import generate_sample
from composite_inspection.io_utils import load_json, load_npz
from composite_inspection.mesh import chord_errors, compute_adaptive_levels
from composite_inspection.pipeline import run_pipeline
from composite_inspection.surface import BezierSurface


class KernelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temporary = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temporary.name)
        cls.sample = cls.root / "composite"
        generate_sample(cls.sample)
        cls.config = load_json(cls.sample / "config.json")
        cls.surface = BezierSurface.from_config(cls.config)
        cls.parsed, cls.rejected = parse_boundaries(
            load_json(cls.sample / "boundaries.json"), cls.config["tolerances"]
        )
        cls.levels = compute_adaptive_levels(
            cls.config,
            cls.surface,
            BoundarySet([curve for curve in cls.parsed if curve.valid]),
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temporary.cleanup()

    def test_surface_truth(self) -> None:
        truth = load_npz(self.sample / "surface_truth.npz")
        calculated = self.surface.evaluate(truth["uv_samples"])
        np.testing.assert_allclose(calculated, truth["positions"], rtol=0.0, atol=1e-12)

    def test_boundary_rejections(self) -> None:
        codes = {item["curve_id"]: item["code"] for item in self.rejected}
        self.assertEqual(codes["B06"], "E_BOUNDARY_NOT_CLOSED")
        self.assertEqual(codes["B07"], "E_BOUNDARY_SELF_INTERSECTION")
        self.assertEqual(codes["B08"], "E_BOUNDARY_NOT_CLOSED")
        self.assertEqual(
            [curve.curve_id for curve in self.parsed if curve.valid],
            ["B01", "B02", "B03", "B04", "B05"],
        )

    def test_adaptive_counts_and_chord(self) -> None:
        self.assertEqual(len(self.levels.rows), 80)
        self.assertEqual(len(self.levels.mesh.faces), 18944)
        self.assertEqual(len(self.levels.mesh.vertex_uv), 11376)
        errors = chord_errors(self.surface, self.levels.mesh, subdivisions=10)
        self.assertLessEqual(float(errors.max()), float(self.config["tolerances"]["chord_error_mm"]))

    def test_pipeline_and_restore(self) -> None:
        output = self.root / "run"
        summary = run_pipeline(self.sample, output, render=False, incremental=True)
        self.assertEqual(summary["counts"]["mesh_faces"], 18944)
        report = load_json(output / "checkpoint_restore_report.json")
        self.assertTrue(report["restore_exact"])
        incremental = load_json(output / "incremental" / "incremental_report.json")
        self.assertTrue(incremental["all_consistent"])


if __name__ == "__main__":
    unittest.main()
