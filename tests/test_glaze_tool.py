from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from glaze_tool.condition import build_condition
from glaze_tool.errors import BusinessError
from glaze_tool.generation import generate_surface
from glaze_tool.io_utils import load_json, write_json
from glaze_tool.partial import partial_regenerate
from glaze_tool.ranking import rank_candidates
from glaze_tool.shape import load_mesh
from glaze_tool.snapshots import query_snapshot, rerun_snapshot, save_snapshot
from glaze_tool.texture import export_texture
from glaze_tool.validation import build_violation_report


ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "samples"


class GlazeToolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.manifest = load_json(SAMPLES / "manifest.json")
        cls.condition = build_condition(
            SAMPLES / "formulas" / "glaze_a.json",
            SAMPLES / "curves" / "curve_a.json",
        )
        cls.mesh = load_mesh(SAMPLES / "meshes" / "bowl_a.json")
        cls.params = load_json(SAMPLES / "shapes" / "bowl_a_params.json")
        cls.result = generate_surface(
            cls.condition, cls.mesh, cls.params, cls.manifest["seed"], cls.manifest["steps"]
        )
        cls.violations = build_violation_report(
            cls.mesh, cls.result["colors"], cls.result["shape_field"], cls.params
        )

    def test_condition_normalization_and_source_list(self) -> None:
        self.assertAlmostEqual(sum(self.condition["composition_values"]), 1.0, places=12)
        self.assertEqual(
            len(self.condition["vector"]),
            len(self.condition["oxide_order"]) + self.condition["target_samples"],
        )
        self.assertEqual(
            len(self.condition["field_sources"]), len(self.condition["vector"])
        )
        self.assertGreater(self.condition["normalization_factor"], 0.0)

    def test_business_errors(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            write_json(temp / "bad_formula.json", {"oxides": {"SiO2": 1.0, "CaO": 0.0}})
            write_json(
                temp / "bad_curve.json",
                {
                    "target_samples": 5,
                    "points": [[0, 20], [10, 900], [5, 1000]],
                },
            )
            with self.assertRaises(BusinessError) as nonpositive:
                build_condition(temp / "bad_formula.json", SAMPLES / "curves" / "curve_a.json")
            self.assertEqual(nonpositive.exception.code, "E_FORMULA_NONPOSITIVE")
            with self.assertRaises(BusinessError) as monotonic:
                build_condition(SAMPLES / "formulas" / "glaze_a.json", temp / "bad_curve.json")
            self.assertEqual(monotonic.exception.code, "E_CURVE_TIME_NOT_MONOTONIC")

    def test_csv_tables_are_supported(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            (temp / "formula.csv").write_text(
                "oxide,mass_parts\nSiO2,60\nAl2O3,12\nFe2O3,4\n",
                encoding="utf-8",
            )
            (temp / "curve.csv").write_text(
                "time,temperature\n0,20\n300,1100\n600,50\n",
                encoding="utf-8",
            )
            condition = build_condition(temp / "formula.csv", temp / "curve.csv")
            self.assertAlmostEqual(sum(condition["composition_values"]), 1.0, places=12)
            self.assertEqual(condition["target_samples"], 25)

    def test_shape_truth_and_flags(self) -> None:
        truth = load_json(SAMPLES / "truth" / "shape_truth.json")
        entry = truth["meshes"]["meshes/bowl_a.json"]
        flagged = set(self.result["shape_field"]["summary"]["violating_vertex_indices"])
        self.assertTrue(set(entry["must_violate"]) <= flagged)
        self.assertFalse(set(entry["must_pass"]) & flagged)
        reasons = {
            reason
            for vertex in self.result["shape_field"]["violations"]
            for reason in vertex["reasons"]
        }
        self.assertIn("zero_thickness", reasons)
        self.assertIn("curvature_jump", reasons)

    def test_deterministic_repeat(self) -> None:
        repeated = generate_surface(
            self.condition, self.mesh, self.params, self.manifest["seed"], self.manifest["steps"]
        )
        self.assertTrue(np.array_equal(self.result["colors"], repeated["colors"]))
        self.assertEqual(self.result["logs"], repeated["logs"])
        different = generate_surface(
            self.condition, self.mesh, self.params, self.manifest["seed"] + 1, self.manifest["steps"]
        )
        self.assertFalse(np.array_equal(self.result["colors"], different["colors"]))

    def test_colors_respect_per_vertex_palette(self) -> None:
        low = np.ceil(self.result["vertex_palette_interval"][:, 0] * 255.0 - 1e-10)
        high = np.floor(self.result["vertex_palette_interval"][:, 1] * 255.0 + 1e-10)
        self.assertFalse(np.any(self.result["colors"] < low))
        self.assertFalse(np.any(self.result["colors"] > high))

    def test_texture_output_and_pixel_trace(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            mapping = export_texture(
                self.mesh,
                self.result["colors"],
                temp / "texture.png",
                temp / "texture_map.json",
                temp / "texture_samples.jsonl",
                max_size=64,
            )
            self.assertTrue((temp / "texture.png").exists())
            self.assertTrue((temp / "texture_samples.jsonl").exists())
            self.assertGreater(mapping["covered_pixel_count"], 0)
            self.assertGreaterEqual(mapping["size"]["width"], 8)
            self.assertGreaterEqual(mapping["size"]["height"], 2)
            sample = json.loads((temp / "texture_samples.jsonl").read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(len(sample["barycentric"]), 3)
            self.assertEqual(len(sample["vertices"]), 3)
            self.assertEqual(len(sample["rgb"]), 3)

    def test_continuity_causes_are_distinguishable(self) -> None:
        counts = self.violations["summary"]["continuity_cause_counts"]
        self.assertGreater(counts["formula_only"], 0)
        self.assertGreater(counts["shape_only"], 0)
        self.assertGreater(counts["both"], 0)
        for item in self.violations["continuity_violations"]:
            self.assertIn(item["cause"], {"formula_only", "shape_only", "both"})
            self.assertIn("color_delta", item)
            self.assertIn("curvature", item)
            self.assertIn("thickness", item)

    def test_partial_regeneration_exact_outside(self) -> None:
        formula_condition = build_condition(
            SAMPLES / "formulas" / "glaze_a_fe_plus.json",
            SAMPLES / "curves" / "curve_a.json",
        )
        formula_report = partial_regenerate(
            self.condition,
            formula_condition,
            self.mesh,
            self.params,
            self.manifest["seed"],
            self.manifest["steps"],
            topology_radius=0,
        )
        self.assertTrue(formula_report["difference_report"]["outside_bitwise_equal"])
        self.assertGreater(formula_report["difference_report"]["outside_vertex_count"], 0)
        self.assertGreater(len(formula_report["dependency_closure"]["boundary_vertices"]), 0)

        curve_condition = build_condition(
            SAMPLES / "formulas" / "glaze_a.json",
            SAMPLES / "curves" / "curve_a_hold_plus.json",
        )
        curve_report = partial_regenerate(
            self.condition,
            curve_condition,
            self.mesh,
            self.params,
            self.manifest["seed"],
            self.manifest["steps"],
            topology_radius=0,
        )
        self.assertTrue(curve_report["difference_report"]["outside_bitwise_equal"])
        self.assertGreater(curve_report["difference_report"]["outside_vertex_count"], 0)
        self.assertGreater(len(curve_report["dependency_closure"]["boundary_vertices"]), 0)

    def test_ranking_tie_break(self) -> None:
        candidate = self.manifest["candidates"][1]
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            manifest = {
                "seed": self.manifest["seed"],
                "steps": self.manifest["steps"],
                "candidates": [
                    {
                        **candidate,
                        "id": "duplicate-late",
                        "generation_order": 2,
                        "formula": str((SAMPLES / candidate["formula"]).resolve()),
                        "curve": str((SAMPLES / candidate["curve"]).resolve()),
                        "mesh": str((SAMPLES / candidate["mesh"]).resolve()),
                        "params": str((SAMPLES / candidate["params"]).resolve()),
                    },
                    {
                        **candidate,
                        "id": "duplicate-early",
                        "generation_order": 1,
                        "formula": str((SAMPLES / candidate["formula"]).resolve()),
                        "curve": str((SAMPLES / candidate["curve"]).resolve()),
                        "mesh": str((SAMPLES / candidate["mesh"]).resolve()),
                        "params": str((SAMPLES / candidate["params"]).resolve()),
                    },
                ],
            }
            write_json(temp / "manifest.json", manifest)
            ranking = rank_candidates(temp / "manifest.json")
            self.assertEqual(ranking["ranking"][0]["score"], ranking["ranking"][1]["score"])
            self.assertEqual(ranking["ranking"][0]["id"], "duplicate-early")

    def test_snapshot_replace_query_and_rerun(self) -> None:
        new_condition = build_condition(
            SAMPLES / "formulas" / "glaze_a_fe_plus.json",
            SAMPLES / "curves" / "curve_a.json",
        )
        new_result = generate_surface(
            new_condition, self.mesh, self.params, self.manifest["seed"], self.manifest["steps"]
        )
        new_violations = build_violation_report(
            self.mesh, new_result["colors"], new_result["shape_field"], self.params
        )
        mesh_payload = load_json(SAMPLES / "meshes" / "bowl_a.json")
        shape_payload = load_json(SAMPLES / "shapes" / "bowl_a_params.json")
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory) / "snapshots.sqlite"
            first = save_snapshot(
                db,
                "v1",
                self.condition,
                self.result["shape_field"],
                self.result["colors"],
                self.violations,
                mesh_payload,
                shape_payload,
                self.result["logs"],
                {"test": "first"},
                self.manifest["seed"],
                self.manifest["steps"],
            )
            self.assertEqual(first["action"], "insert")
            second = save_snapshot(
                db,
                "v1",
                new_condition,
                new_result["shape_field"],
                new_result["colors"],
                new_violations,
                mesh_payload,
                shape_payload,
                new_result["logs"],
                {"test": "second"},
                self.manifest["seed"],
                self.manifest["steps"],
            )
            self.assertEqual(second["action"], "replace")
            self.assertTrue(second["version_changed"])
            snapshot = query_snapshot(db, "v1")
            self.assertEqual(snapshot["payload_hash"], second["payload_hash"])
            replay = rerun_snapshot(snapshot)
            self.assertTrue(replay["colors_equal"])
            self.assertTrue(replay["violations_equal"])


if __name__ == "__main__":
    unittest.main()

