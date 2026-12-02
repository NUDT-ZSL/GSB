"""Unit + end-to-end tests for the SmokeEgress kernel.

The heavy fixed-seed scene is exercised by ``run.sh all`` / ``cli verify``;
these tests build a small but topologically identical L-corridor scene in
临时目录 so ``python3 -m unittest discover -s tests`` stays fast and offline.
"""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np

from smoke_egress import (
    E_EXTINCTION,
    E_POWER,
    E_SCHEMA,
    EXIT_EXTINCTION,
    EXIT_POWER,
    EXIT_SCHEMA,
    SNAPSHOT_SCHEMA,
)
from smoke_egress.config import SolveConfig
from smoke_egress.errors import ExtinctionError, PowerError, SchemaError, SnapshotStaleError
from smoke_egress.geometry import (
    Patch,
    corridor_boxes,
    form_factor_matrix,
    patch_arrays,
    segments_inside_union,
    vf_parallel_opposed,
    vf_perpendicular_shared_edge,
    view_factor_patch_pair,
)
from smoke_egress.generator import CorridorSpec, build_scene, write_scene
from smoke_egress.incremental import incremental_power, incremental_smoke
from smoke_egress.pipeline import solve_scene
from smoke_egress.revisions import apply_power_revision, apply_smoke_exhaust, write_revised_scene
from smoke_egress.schema import load_scene
from smoke_egress.snapshot import assert_snapshot_current, write_snapshot
from smoke_egress.smoke_field import SmokeField, exact_tau_segment, optical_depth_quad
from smoke_egress.verify import run_acceptance


def small_spec(seed: int = 4242) -> CorridorSpec:
    return CorridorSpec(
        lx=6.0, ly=5.0, width=1.6, height=2.6,
        near_cell=3.0, corner_split=1, far_cell=2.5, wall_cell=3.0,
        vertical_bands=1, vp_spacing=1.6, vp_start=0.8, view_z=0.15,
        fixture_long=0.5, fixture_short=0.2,
        power_near_lm=1200.0, power_corner_lm=1800.0,
        smoke_grid_dx=0.5, seed=seed,
    )


def fast_config() -> SolveConfig:
    return SolveConfig(
        form_quad_order=8, form_analytic_order=16, viewpoint_quad_order=8,
        path_samples=64, sensitivity_counts=(8, 16, 32),
        radiosity_max_iter=300,
        ff_analytic_tol=5e-3, ff_canonical_tol=1e-5,
        ff_recip_rel_tol=2e-2, ff_rowsum_tol=0.05,
        trans_ref_tol=5e-3, trans_sens_tol=5e-3,
        ref_irradiance_rel_tol=0.1,
        incr_patch_tol=1e-6, incr_view_tol=1e-8,
        order_indep_tol=1e-8,
    )


class SceneFixture(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="smoke_test_"))
        self.scene = build_scene(seed=4242, spec=small_spec())
        self.scene_dir = self.tmp / "scene"
        write_scene(self.scene, self.scene_dir)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestGenerationAndValidation(SceneFixture):
    def test_deterministic_generation(self) -> None:
        other = build_scene(seed=4242, spec=small_spec())
        self.assertEqual(self.scene.field.content_hash(), other.field.content_hash())
        self.assertEqual(self.scene.light_config_version(), other.light_config_version())
        self.assertEqual(len(self.scene.patches), len(other.patches))
        reloaded = load_scene(self.scene_dir)
        self.assertEqual(len(reloaded.patches), len(self.scene.patches))
        self.assertTrue((reloaded.field.beta >= 0).all())

    def test_area_budgets_close(self) -> None:
        from smoke_egress.schema import validate_scene
        report = validate_scene(self.scene)
        self.assertAlmostEqual(report["area_by_role"]["floor"],
                              self.scene.spec.width * self.scene.spec.total_length, places=6)
        expected_wall = 2.0 * (self.scene.spec.lx + self.scene.spec.ly) * self.scene.spec.height
        self.assertAlmostEqual(report["area_by_role"]["wall"], expected_wall, delta=0.2)

    def test_extinction_out_of_range_code(self) -> None:
        bad = self.tmp / "bad_beta"
        shutil.copytree(self.scene_dir, bad)
        data = np.load(bad / "smoke_field.npz")
        beta = data["beta"].copy()
        beta[0, 0] = 99.0
        np.savez_compressed(bad / "smoke_field.npz", xs=data["xs"], ys=data["ys"], beta=beta)
        with self.assertRaises(ExtinctionError) as ctx:
            load_scene(bad)
        self.assertEqual(ctx.exception.code, E_EXTINCTION)
        self.assertEqual(ctx.exception.exit_code, EXIT_EXTINCTION)

    def test_illegal_power_code_and_cli_exit(self) -> None:
        from smoke_egress.cli import main as cli_main
        bad = self.tmp / "bad_power"
        shutil.copytree(self.scene_dir, bad)
        path = bad / "scene.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["lights"][0]["power_lm"] = -5.0
        path.write_text(json.dumps(payload), encoding="utf-8")
        with self.assertRaises(PowerError) as ctx:
            load_scene(bad)
        self.assertEqual(ctx.exception.code, E_POWER)
        self.assertEqual(ctx.exception.exit_code, EXIT_POWER)
        exit_code = cli_main(["validate", "--scene-dir", str(bad)])
        self.assertEqual(exit_code, EXIT_POWER)

    def test_missing_patch_code(self) -> None:
        bad = self.tmp / "missing_patch"
        shutil.copytree(self.scene_dir, bad)
        path = bad / "scene.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["patches"] = [p for p in payload["patches"] if p["patch_id"] != "F-T1-00"]
        path.write_text(json.dumps(payload), encoding="utf-8")
        with self.assertRaises(SchemaError) as ctx:
            load_scene(bad)
        self.assertEqual(ctx.exception.code, E_SCHEMA)
        self.assertEqual(ctx.exception.exit_code, EXIT_SCHEMA)


class TestGeometryAnalytic(unittest.TestCase):
    def test_closed_form_matches_quadrature_canonical(self) -> None:
        scene = build_scene(seed=7, spec=small_spec(seed=7))
        for check in scene.form_factor_checks:
            if check["kind"] != "canonical":
                continue
            source = Patch.from_dict(check["source_patch"])
            target = Patch.from_dict(check["target_patch"])
            numeric = view_factor_patch_pair(source, target, order=24)
            self.assertAlmostEqual(numeric, check["f_analytic"], delta=1e-5,
                                   msg=check["check_id"])

    def test_parallel_formula_limits(self) -> None:
        self.assertGreater(vf_parallel_opposed(2, 2, 1), 0.41)
        self.assertLess(vf_parallel_opposed(1, 1, 1), 0.21)
        self.assertAlmostEqual(vf_perpendicular_shared_edge(1, 1, 1), 0.20004378, delta=1e-6)

    def test_visibility_slab_cases(self) -> None:
        boxes = corridor_boxes(6.0, 5.0, 0.8, 2.6)
        cases = [
            ((3.0, 0.0, 0.0), (3.0, 0.0, 2.6), True),
            ((6.0, 2.0, 1.0), (6.0, 4.5, 1.0), True),
            ((7.0, 3.0, 0.7), (2.0, 0.8, 0.7), False),
        ]
        a = np.array([c[0] for c in cases], float)
        b = np.array([c[1] for c in cases], float)
        result = segments_inside_union(a, b, boxes)
        for case, got in zip(cases, result):
            self.assertEqual(bool(got), case[2], msg=str(case))


class TestTransmittance(unittest.TestCase):
    def _uniform_field(self, beta: float) -> SmokeField:
        xs = np.linspace(-1.0, 6.0, 15)
        ys = np.linspace(-1.0, 6.0, 15)
        return SmokeField(version="test", seed=1, xs=xs, ys=ys,
                          beta=np.full((15, 15), beta), generator_params={})

    def test_uniform_field_beer_lambert_exact(self) -> None:
        field = self._uniform_field(0.5)
        a = np.array([[0.0, 0.0, 0.0]])
        b = np.array([[4.0, 0.0, 0.0]])
        tau_q = optical_depth_quad(a, b, field, 128, method="simpson")[0]
        tau_exact, _ = exact_tau_segment(a[0], b[0], field)
        self.assertAlmostEqual(tau_q, 2.0, delta=1e-10)
        self.assertAlmostEqual(tau_exact, 2.0, delta=1e-10)

    def test_zero_extinction_transmittance_one(self) -> None:
        field = self._uniform_field(0.0)
        tau, cells = exact_tau_segment((0, 0, 0), (3, 3, 1), field)
        self.assertEqual(tau, 0.0)
        self.assertIsInstance(cells, set)


class TestPipelineAndIncremental(SceneFixture):
    def test_full_small_pipeline_invariants(self) -> None:
        cfg = fast_config()
        result = solve_scene(self.scene, cfg)
        self.assertTrue(result.rad.converged)
        self.assertGreater(result.rad.iterations, 0)
        self.assertEqual(result.monotonic["patch_violations"], 0)
        self.assertEqual(result.monotonic["view_violations"], 0)
        self.assertLess(result.order_check["max_abs_diff_under_patch_shuffle"], 1e-8)
        self.assertEqual(result.ff_report["analytic_passed"],
                         result.ff_report["analytic_total"])
        self.assertGreaterEqual(len(result.segments), 2)
        self.assertEqual(len(result.recommendations), len(result.segments))

    def test_non_convergence_trajectory_retained(self) -> None:
        cfg = fast_config()
        from smoke_egress.radiosity import solve_radiosity
        arr = patch_arrays(self.scene.patches)
        boxes = corridor_boxes(self.scene.spec.lx, self.scene.spec.ly,
                                self.scene.spec.half_width, self.scene.spec.height)
        f_mat, _ = form_factor_matrix(self.scene.patches, order=8, occlusion_boxes=boxes)
        rad = solve_radiosity(f_mat, arr["rho"], arr["emission"], cfg, max_iter=2)
        self.assertFalse(rad.converged)
        self.assertEqual(len(rad.trajectory), 2)
        self.assertTrue(all("residual" in str(t) or "update_residual" in t for t in rad.trajectory))

    def test_smoke_incremental_matches_full(self) -> None:
        cfg = fast_config()
        base = solve_scene(self.scene, cfg)
        new_scene, info = apply_smoke_exhaust(
            self.scene, scale=0.3,
            center=(self.scene.spec.lx, self.scene.spec.ly * 0.55),
            radii=(1.0, 1.4))
        self.assertNotEqual(info["old_smoke_version"], info["new_smoke_version"])
        _incr, full, report = incremental_smoke(base, new_scene, cfg)
        self.assertTrue(report["incremental_vs_full"]["passed"],
                        msg=json.dumps(report["incremental_vs_full"], indent=2))
        self.assertGreater(report["changed_grid_cells"], 0)
        self.assertGreater(len(report["affected_scope"]["patches"]), 0)

    def test_power_incremental_matches_full(self) -> None:
        cfg = fast_config()
        base = solve_scene(self.scene, cfg)
        new_scene, info = apply_power_revision(self.scene, "L_CORNER", 3000.0)
        self.assertNotEqual(info["old_light_config_version"], info["new_light_config_version"])
        _incr, full, report = incremental_power(base, new_scene, "L_CORNER", 3000.0, cfg)
        self.assertTrue(report["incremental_vs_full"]["passed"],
                        msg=json.dumps(report["incremental_vs_full"], indent=2))
        self.assertEqual(report["recompute_counts"]["paths_recomputed"], 0)

    def test_snapshot_staleness_rejected(self) -> None:
        cfg = fast_config()
        base = solve_scene(self.scene, cfg)
        snap_dir = self.tmp / "snap"
        record = {
            "schema": SNAPSHOT_SCHEMA,
            "versions": self.scene.versions,
            "canonical_sha256": "x",
        }
        snap_path = write_snapshot(snap_dir, record)
        assert_snapshot_current(json.loads(snap_path.read_text(encoding="utf-8")),
                                self.scene.versions)
        new_scene, _ = apply_smoke_exhaust(
            self.scene, scale=0.4,
            center=(self.scene.spec.lx, self.scene.spec.ly * 0.5),
            radii=(1.2, 1.5))
        rev_dir = self.tmp / "rev_scene"
        write_revised_scene(new_scene, rev_dir)
        from smoke_egress.snapshot import check_snapshot_against_scene
        with self.assertRaises(SnapshotStaleError) as ctx:
            check_snapshot_against_scene(snap_path, rev_dir)
        self.assertEqual(ctx.exception.code, "E_SNAP")
        self.assertEqual(ctx.exception.exit_code, 4)

    def test_end_to_end_acceptance_small_scene(self) -> None:
        cfg = fast_config()
        run_dir = self.tmp / "run"
        acceptance = run_acceptance(self.scene_dir, run_dir, cfg,
                                      run_revisions=True, verbose=False)
        self.assertTrue(acceptance["passed"],
                        msg=json.dumps({k: v.get("passed") for k, v in acceptance["checks"].items()},
                                       indent=2))
        self.assertTrue((run_dir / "acceptance.json").is_file())
        self.assertTrue((run_dir / "diagnostic_report.md").is_file())
        self.assertTrue((run_dir / "snapshot.json").is_file())
        self.assertTrue((run_dir / "incremental_smoke.json").is_file())
        self.assertTrue((run_dir / "incremental_power.json").is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
