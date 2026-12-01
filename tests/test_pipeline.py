"""Unit and end-to-end tests for the brush-depth kernel.

Run from the project root:
    python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from brushdepth.cli import main as cli_main
from brushdepth.config import PipelineConfig
from brushdepth.diffusion import _rb_gauss_seidel, kernel_weights
from brushdepth.errors import SnapshotError
from brushdepth.generator import generate_samples
from brushdepth.judge import judge_pairs, reversed_pairs_report
from brushdepth.pipeline import run_pipeline
from brushdepth.reference import reference_recompute
from brushdepth.classify import classify_holes, compute_distance_info
from brushdepth.schema import SchemaError, load_sample
from brushdepth.snapshot import (
    assert_snapshots_consistent,
    compare_snapshot_hashes,
    load_snapshot_manifest,
    retrieve_snapshot,
)
from brushdepth.verify import verify_run


class TestGeneratorDeterministic(unittest.TestCase):
    def test_fixed_seed_reproduces_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = root / "a"
            second = root / "b"
            dirs_a = generate_samples(first, master_seed=20261202)
            dirs_b = generate_samples(second, master_seed=20261202)
            self.assertEqual([d.name for d in dirs_a], [d.name for d in dirs_b])
            for dir_a, dir_b in zip(dirs_a, dirs_b):
                for name in ["sample.json", "stroke_masks.npy", "hole_mask.npy",
                             "depth_truth.npy", "scan_depth.npy"]:
                    self.assertEqual(
                        (dir_a / name).read_bytes(), (dir_b / name).read_bytes(),
                        f"non-deterministic file {dir_a.name}/{name}")

    def test_scenario_coverage(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            samples = Path(tmp) / "samples"
            generate_samples(samples)
            ids = sorted(p.name for p in samples.iterdir() if p.is_dir())
            self.assertEqual(len(ids), 5)
            manifest = json.loads((samples / "s01_cross_close" / "sample.json").read_text())
            kinds = {h["kind_truth"] for h in manifest["holes"]}
            self.assertIn("background_side", kinds)
            self.assertIn("intra_stroke", kinds)
            self.assertEqual(manifest["overlap_pairs"][0]["human_order"], "b_later")
            multi = json.loads((samples / "s04_multi_pairs" / "sample.json").read_text())
            self.assertEqual(len(multi["overlap_pairs"]), 4)


class TestSchemaValidation(unittest.TestCase):
    def _make_bad_root(self) -> Path:
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name) / "bad"
        good = Path(tempfile.mkdtemp())
        generate_samples(good, only=["s01_cross_close"])
        src = good / "s01_cross_close"

        bad_missing = root / "bad_missing_depth"
        shutil.copytree(src, bad_missing)
        (bad_missing / "depth_truth.npy").unlink()

        bad_size = root / "bad_size_conflict"
        shutil.copytree(src, bad_size)
        np.save(bad_size / "hole_mask.npy", np.zeros((100, 100), dtype=np.uint8))

        bad_binary = root / "bad_nonbinary_mask"
        shutil.copytree(src, bad_binary)
        mask = np.load(bad_binary / "hole_mask.npy").astype(np.float64)
        mask = np.where(mask > 0, 0.5, 0.0)
        np.save(bad_binary / "hole_mask.npy", mask)

        bad_endpoint = root / "bad_endpoint_outside"
        shutil.copytree(src, bad_endpoint)
        manifest_path = bad_endpoint / "sample.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["strokes"][0]["polyline"][-1] = [2.0, 2.0]
        manifest_path.write_text(json.dumps(manifest))

        bad_sequence = root / "bad_polyline_sequence"
        shutil.copytree(src, bad_sequence)
        manifest_path = bad_sequence / "sample.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["strokes"][0]["polyline"][1] = list(manifest["strokes"][0]["polyline"][0])
        manifest_path.write_text(json.dumps(manifest))
        return root

    def tearDown(self) -> None:
        if hasattr(self, "_tmp"):
            self._tmp.cleanup()

    def test_e_schema_codes_and_fields(self) -> None:
        root = self._make_bad_root()
        expectations = {
            "bad_missing_depth": "depth_truth.npy",
            "bad_size_conflict": "hole_mask.shape",
            "bad_nonbinary_mask": "hole_mask",
            "bad_endpoint_outside": "skeleton[0].endpoint",
            "bad_polyline_sequence": "polyline",
        }
        for name, expected_field in expectations.items():
            with self.subTest(name=name):
                with self.assertRaises(SchemaError) as ctx:
                    load_sample(root / name)
                err = ctx.exception
                self.assertEqual(err.code, "E_SCHEMA")
                self.assertTrue(err.sample_id)
                fields = [issue.field for issue in err.issues]
                self.assertTrue(any(expected_field in field for field in fields),
                                f"expected field {expected_field} in {fields}")

    def test_cli_validate_and_run_return_e_schema(self) -> None:
        root = self._make_bad_root()
        code = cli_main(["validate", "--samples-dir", str(root)])
        self.assertEqual(code, 2)
        code = cli_main(["run", "--samples-dir", str(root), "--out", str(root / "out")])
        self.assertEqual(code, 2)


class TestEndToEndAcceptance(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name)
        cls.samples = cls.root / "samples"
        cls.run_dir = cls.root / "run1"
        generate_samples(cls.samples)
        cls.config = PipelineConfig()
        cls.run_report = run_pipeline(cls.samples, cls.run_dir, cls.config)
        cls.acceptance = verify_run(cls.samples, cls.run_dir, rerun_snapshots=True)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_acceptance_passes(self) -> None:
        self.assertTrue(self.acceptance["passed"],
                        json.dumps(self.acceptance, ensure_ascii=False)[:2000])
        totals = self.acceptance["checks"]["totals"]
        self.assertEqual(totals["pairs"], 8)
        self.assertEqual(totals["pairs_correct"], 8)
        self.assertEqual(totals["holes"], 23)
        self.assertEqual(totals["holes_label_correct"], 23)
        self.assertEqual(totals["holes_owner_correct"], 13)
        self.assertTrue(self.acceptance["checks"]["snapshot_determinism"]["passed"])
        self.assertTrue((self.run_dir / "acceptance.json").is_file())

    def test_repair_matches_truth_within_tolerance(self) -> None:
        for sample_acc in self.acceptance["samples"]:
            repair = sample_acc["repair_vs_truth"]
            self.assertTrue(repair["passed"], sample_acc["sample_id"])
            self.assertLessEqual(repair["max_abs_error_hole_pixels"], repair["depth_tol"])

    def test_outputs_exist(self) -> None:
        for sample_dir in sorted(self.samples.iterdir()):
            if not sample_dir.is_dir():
                continue
            out = self.run_dir / sample_dir.name
            for name in ["repaired_depth.npy", "reference_depth.npy", "hole_labels.npy",
                         "hole_components.npy", "hole_report.json", "overlap_judgments.json",
                         "reference_check.json", "diagnostics_naive_baseline.json",
                         "hole_labels.png", "depth_repaired.png"]:
                self.assertTrue((out / name).exists(), f"missing {out / name}")
            self.assertTrue((self.run_dir / "snapshots" / sample_dir.name).is_dir())

    def test_snapshot_retrieval(self) -> None:
        record = retrieve_snapshot(self.run_dir, "s01_cross_close", "H02")
        self.assertEqual(record["sample_id"], "s01_cross_close")
        self.assertEqual(record["hole_id"], "H02")
        self.assertGreater(len(record["diffusion_source_pixels"]), 0)
        self.assertGreater(len(record["repaired_hole_depth"]), 0)
        self.assertIn("canonical_sha256", record)
        record_numeric = retrieve_snapshot(self.run_dir, "s01_cross_close", "2")
        self.assertEqual(record_numeric["hole_id"], "H02")

    def test_judgment_evidence_and_corruption_flips(self) -> None:
        doc = json.loads((self.run_dir / "s01_cross_close" / "overlap_judgments.json").read_text())
        self.assertEqual(doc["reversed_count"], 0)
        judgment = doc["judgments"][0]
        for key in ["mean_depth_a", "mean_depth_b", "junction_normal_gradient",
                    "pixels_participating_a", "pixels_participating_b"]:
            self.assertIn(key, judgment["signals"])

        sample = load_sample(self.samples / "s01_cross_close")
        repaired = np.load(self.run_dir / "s01_cross_close" / "repaired_depth.npy").astype(float)
        corrupted = repaired.copy()
        b_mask = sample.stroke_masks[1].astype(bool)  # stroke B is the later cover stroke
        corrupted[b_mask] -= 0.6
        flipped = judge_pairs(sample, corrupted, self.config)
        self.assertTrue(flipped[0]["reversed"])
        evidence = reversed_pairs_report(flipped)
        self.assertEqual(len(evidence), 1)
        bundle = evidence[0]
        for key in ["mean_depth_a", "mean_depth_b", "junction_normal_gradient",
                    "pixels_participating_a", "pixels_participating_b",
                    "gradient_edge_samples_a", "gradient_edge_samples_b"]:
            self.assertIn(key, bundle)
        self.assertGreater(bundle["pixels_participating_a"], 0)
        self.assertGreater(bundle["pixels_participating_b"], 0)

    def test_reference_top_differences_attributed(self) -> None:
        doc = json.loads((self.run_dir / "s03_truncated_long" / "reference_check.json").read_text())
        self.assertTrue(doc["cross_check"]["within_threshold"])
        self.assertGreaterEqual(len(doc["top_differences"]), 1)
        for item in doc["top_differences"]:
            self.assertIn(item["attribution"], {
                "implementation:stencil_or_solver",
                "implementation:main_kernel_discretization",
                "implementation:reference_solver_discretization",
                "constraint:orientation_or_source_setting",
                "constraint:source_attribution",
            })
        self.assertEqual(doc["attribution"]["error_source_classification"], "implementation")


class TestSnapshotDeterminism(unittest.TestCase):
    def test_rerun_hashes_match_and_tamper_raises_e_snap(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            samples = root / "samples"
            generate_samples(samples, only=["s01_cross_close"])
            cfg = PipelineConfig()
            out1 = root / "run1"
            out2 = root / "run2"
            run_pipeline(samples, out1, cfg)
            run_pipeline(samples, out2, cfg)
            manifest1 = load_snapshot_manifest(out1)
            manifest2 = load_snapshot_manifest(out2)
            self.assertEqual(compare_snapshot_hashes(manifest1, manifest2), [])
            assert_snapshots_consistent(manifest1, manifest2)

            manifest1["snapshots"]["s01_cross_close/H01"]["canonical_sha256"] = "deadbeef"
            mismatches = compare_snapshot_hashes(manifest1, manifest2)
            self.assertTrue(mismatches)
            with self.assertRaises(SnapshotError) as ctx:
                assert_snapshots_consistent(manifest1, manifest2)
            self.assertEqual(ctx.exception.code, "E_SNAP")


class TestDiffusionKernelMath(unittest.TestCase):
    def test_weights_are_centrally_symmetric(self) -> None:
        for theta in [0.0, 17.3, 90.0, 147.258, 176.1]:
            weights = kernel_weights(theta, 6.0)
            for (dy, dx), weight in weights.items():
                self.assertAlmostEqual(weight, weights[(-dy, -dx)], places=12)
            self.assertAlmostEqual(sum(weights.values()), 1.0, places=12)

    def test_slanted_linear_roof_recovered_exactly(self) -> None:
        height = width = 96
        xs, ys = np.meshgrid(np.arange(width), np.arange(height))
        polyline = np.array([[12.0, 46.0], [48.0, 49.0], [84.0, 52.0]])
        from brushdepth.geometry import polyline_distance_field
        from brushdepth.generator import oriented_rectangle_mask

        info = polyline_distance_field(xs.astype(float), ys.astype(float), polyline)
        distance = info.distance
        half_width = 10.0
        center, gradient = 0.5, 0.006
        truth = np.where(distance <= half_width, center - gradient * distance, 0.0)
        angle = float(np.degrees(np.arctan2(3.0, 36.0)))
        hole = oriented_rectangle_mask((height, width), center=(48.0, 49.0),
                                       half_length=5.0, half_width=8.5, angle_deg=angle)
        u = np.full((height, width), np.nan)
        stroke_domain = (distance <= half_width) & ~hole
        u[stroke_domain] = truth[stroke_domain]
        anchor = hole & (distance <= PipelineConfig().anchor_distance)
        u[anchor] = (center - gradient * distance[anchor])
        unknown = hole & ~anchor
        u[unknown] = center
        solved, iterations, change = _rb_gauss_seidel(
            u, unknown, angle % 180.0, PipelineConfig())
        self.assertLess(change, 1e-9)
        error = np.abs(solved[hole] - truth[hole]).max()
        self.assertLess(error, 1e-5, f"slanted roof recovery error {error}")

    def test_constrained_sources_block_background_leakage(self) -> None:
        height = width = 64
        yy, xx = np.mgrid[0:height, 0:width]
        center_y, half_width = 32, 10
        distance = np.abs(yy - center_y).astype(float)
        mask = distance <= half_width
        center, gradient = 0.5, 0.01
        truth = np.where(mask, center - gradient * distance, 0.0)
        cfg = PipelineConfig(convergence_tol=1e-11)

        def policies(hole: np.ndarray) -> tuple[float, float]:
            # Constrained kernel: stroke-domain sources only + skeleton anchors + anisotropy.
            u_constrained = np.full((height, width), np.nan)
            sources = mask & ~hole
            u_constrained[sources] = truth[sources]
            anchor = hole & (distance <= cfg.anchor_distance)
            u_constrained[anchor] = center - gradient * distance[anchor]
            unknown = hole & ~anchor
            u_constrained[unknown] = center
            constrained, _, _ = _rb_gauss_seidel(u_constrained, unknown, 0.0, cfg)
            constrained_err = float(
                np.abs(constrained[hole & mask] - truth[hole & mask]).max())

            # Naive practice: every observed pixel (including background zeros) is a
            # source, isotropic kernel, no skeleton anchors.
            u_naive = truth.copy()
            u_naive[hole] = float(np.nanmean(truth[~hole]))
            naive, _, _ = _rb_gauss_seidel(
                u_naive, hole, 0.0,
                PipelineConfig(anisotropy_ratio=1.0, convergence_tol=1e-11))
            naive_err = float(np.abs(naive[hole & mask] - truth[hole & mask]).max())
            return constrained_err, naive_err

        # Realistic truncation band with stroke margin: constrained recovery is exact.
        inner_band = np.zeros((height, width), dtype=bool)
        inner_band[24:41, 26:39] = True
        constrained_inner, naive_inner = policies(inner_band)
        self.assertLess(constrained_inner, 1e-6)
        self.assertGreater(naive_inner, 0.01)

        # Harsh full-width band touching stroke edges: naive lets background depth
        # flood into the stroke while the constrained source policy stays bounded.
        edge_band = np.zeros((height, width), dtype=bool)
        edge_band[22:43, 26:39] = True
        constrained_edge, naive_edge = policies(edge_band)
        self.assertLess(constrained_edge, 0.05)
        self.assertGreater(naive_edge, 0.1)
        self.assertGreater(naive_edge, constrained_edge * 3.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
