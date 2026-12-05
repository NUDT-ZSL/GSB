from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

import generate_scene
from gsb_render.cli import main as cli_main
from gsb_render.controlled import run_all_controlled
from gsb_render.errors import VerificationError
from gsb_render.io_utils import canonical_json_bytes, dump_json, load_json
from gsb_render.metrics import convergence_summary
from gsb_render.pipeline import execute_verification
from gsb_render.analytic import sphere_irradiance
from gsb_render.sampling import mis_weights_from_pdfs
from gsb_render.validation import validate_config, validate_scene_references

ROOT = Path(__file__).resolve().parents[1]


def small_config(path: Path, *, ratios=(0.45, 0.35, 0.20), depth: int = 2) -> Path:
    cfg = generate_scene.build_config(
        "test_small",
        {"bsdf": ratios[0], "light": ratios[1], "cosine": ratios[2]},
        depth,
        budgets=[2, 4],
    )
    cfg.update({
        "width": 32,
        "height": 24,
        "rounds": 1,
        "samples_per_round": 2,
        "reference_samples": 2,
        "caustic_layers": 512,
        "caustic_reference_layers": 1024,
        "caustic_grid": [64, 48],
    })
    config_path = path / "config.json"
    dump_json(config_path, cfg)
    return config_path


class DeterministicSceneTests(unittest.TestCase):
    def test_scene_bytes_and_primitive_order_are_deterministic(self) -> None:
        first = generate_scene.build_scene()
        second = generate_scene.build_scene()
        self.assertEqual(canonical_json_bytes(first), canonical_json_bytes(second))
        self.assertEqual([p["id"] for p in first["primitives"]], [p["id"] for p in second["primitives"]])
        self.assertEqual(first["seed"], second["seed"])

    def test_generated_fixture_files_exist(self) -> None:
        self.assertTrue((ROOT / "generated/street_scene.json").exists())
        self.assertTrue((ROOT / "generated/config_v001_balanced_mis_depth4.json").exists())


class MISAndAnalyticTests(unittest.TestCase):
    def test_mis_weights_form_unit_decomposition(self) -> None:
        rng = np.random.default_rng(7)
        pdf_table = rng.uniform(1e-4, 10.0, size=(128, 3))
        weights, fused = mis_weights_from_pdfs(pdf_table, (0.45, 0.35, 0.20))
        self.assertEqual(weights.shape, (128, 3))
        np.testing.assert_allclose(weights.sum(axis=1), 1.0, atol=1e-12)
        np.testing.assert_allclose(fused, np.sum(pdf_table * np.array([0.45, 0.35, 0.20]), axis=1))

    def test_sphere_irradiance_closed_form(self) -> None:
        light = {"position": [0.0, 0.0, 0.0], "radius": 1.0, "radiance": [1.0, 1.0, 1.0]}
        point = np.array([[0.0, 0.0, 2.0]])
        normal = np.array([[0.0, 0.0, -1.0]])
        irradiance = sphere_irradiance(point, normal, light)[0]
        np.testing.assert_allclose(irradiance, [np.pi / 4] * 3, rtol=1e-12)

    def test_convergence_summary_accepts_monotonic_curve(self) -> None:
        summary = convergence_summary([
            {"samples": 8, "mean_mae_analytic_lum": 0.010, "mean_nmae_analytic_lum": 0.20},
            {"samples": 16, "mean_mae_analytic_lum": 0.008, "mean_nmae_analytic_lum": 0.16},
            {"samples": 32, "mean_mae_analytic_lum": 0.006, "mean_nmae_analytic_lum": 0.12},
            {"samples": 64, "mean_mae_analytic_lum": 0.004, "mean_nmae_analytic_lum": 0.08},
        ])
        self.assertTrue(summary["monotonic_decreasing"])
        self.assertTrue(summary["converges"])
        self.assertLess(summary["error_ratio_last_over_first"], 0.85)


class ValidationCliTests(unittest.TestCase):
    def test_bad_weight_and_depth_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            scene = generate_scene.build_scene()
            scene_path = tmp_path / "scene.json"
            dump_json(scene_path, scene)
            bad_weight = generate_scene.build_config("bad", {"bsdf": 0.6, "light": 0.3, "cosine": 0.2}, 4, budgets=[8])
            weight_path = tmp_path / "bad_weight.json"
            dump_json(weight_path, bad_weight)
            diagnostic = tmp_path / "diag.json"
            code = cli_main(["--diagnostic", str(diagnostic), "validate", "--scene", str(scene_path), "--config", str(weight_path)])
            self.assertEqual(code, 2)
            payload = json.loads(diagnostic.read_text(encoding="utf-8"))
            self.assertEqual(payload["business_code"], "WEIGHT_SUM_INVALID")
            self.assertEqual(payload["field"], "strategy_ratios")

            bad_depth = generate_scene.build_config("bad", {"bsdf": 0.45, "light": 0.35, "cosine": 0.2}, 9, budgets=[8])
            depth_path = tmp_path / "bad_depth.json"
            dump_json(depth_path, bad_depth)
            code = cli_main(["--diagnostic", str(diagnostic), "validate", "--scene", str(scene_path), "--config", str(depth_path)])
            self.assertEqual(code, 3)

    def test_missing_material_and_light_categories(self) -> None:
        scene = generate_scene.build_scene()
        bad_material = json.loads(json.dumps(scene))
        bad_material["primitives"][0]["material"] = "missing_material"
        with self.assertRaises(VerificationError) as material_ctx:
            validate_scene_references(bad_material)
        self.assertEqual(material_ctx.exception.business_code, "MISSING_MATERIAL")
        self.assertIn("cabinet_left_base", material_ctx.exception.location or "")

        bad_light = json.loads(json.dumps(scene))
        bad_light["caustic_families"][0]["light_id"] = "missing_light"
        with self.assertRaises(VerificationError) as light_ctx:
            validate_scene_references(bad_light)
        self.assertEqual(light_ctx.exception.business_code, "MISSING_LIGHT")
        self.assertEqual(light_ctx.exception.exit_code, 4)

    def test_config_ratio_validation(self) -> None:
        with self.assertRaises(VerificationError) as ctx:
            validate_config({"strategy_ratios": {"bsdf": 1.0, "light": 0.0, "cosine": 0.0}, "max_depth": 9})
        self.assertEqual(ctx.exception.business_code, "DEPTH_OUT_OF_RANGE")


class PipelineReplayTests(unittest.TestCase):
    def test_small_pipeline_replay_pixel_exact(self) -> None:
        scene = generate_scene.build_scene()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            scene_path = tmp_path / "street_scene.json"
            dump_json(scene_path, scene)
            config_path = small_config(tmp_path)
            first_dir = tmp_path / "record_a"
            second_dir = tmp_path / "record_b"
            manifest_a = execute_verification(
                scene_path, config_path, first_dir,
                run_reference=False, run_controlled=False, logger=lambda _message: None,
            )
            manifest_b = execute_verification(
                scene_path, config_path, second_dir,
                run_reference=False, run_controlled=False, logger=lambda _message: None,
            )
            self.assertEqual(manifest_a["record_version"], "test_small")
            for view_index in range(len(scene["cameras"])):
                irr_a = np.load(first_dir / f"irradiance_view_{view_index}.npy")
                irr_b = np.load(second_dir / f"irradiance_view_{view_index}.npy")
                var_a = np.load(first_dir / f"variance_view_{view_index}.npy")
                var_b = np.load(second_dir / f"variance_view_{view_index}.npy")
                np.testing.assert_array_equal(irr_a, irr_b)
                np.testing.assert_array_equal(var_a, var_b)
            self.assertTrue((first_dir / "mis_weight_records.csv").exists())
            self.assertTrue((first_dir / "caustic_regions.json").exists())
            self.assertTrue((first_dir / "render_record.json").exists())


class ControlledExperimentTests(unittest.TestCase):
    def test_three_scene_variance_table_and_caustic_recall(self) -> None:
        cfg = validate_config(load_json(ROOT / "generated/config_v001_balanced_mis_depth4.json"))
        report = run_all_controlled(cfg, samples=64)
        strategies = {row["strategy"] for row in report["rows"]}
        self.assertIn("single_bsdf", strategies)
        self.assertIn("single_light", strategies)
        self.assertIn("single_cosine", strategies)
        self.assertIn("mis_balance_three_candidate", strategies)
        by_scene = {summary["scene_id"]: summary for summary in report["summaries"]}
        mirror = next(value for key, value in by_scene.items() if "镜面" in key)
        diffuse = next(value for key, value in by_scene.items() if "漫反射" in key)
        self.assertGreater(mirror["reduction_vs_worst_single"], 0.5)
        self.assertGreater(diffuse["reduction_vs_worst_single"], 0.5)
        self.assertGreaterEqual(len(report["caustic_regions"]), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
