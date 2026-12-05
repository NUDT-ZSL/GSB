from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from studio_seam.curves import analytic_interval_difference, tone_curve
from studio_seam.diagnostics import score_attribution
from studio_seam.geometry import load_json, resolve_asset, validate_geometry
from studio_seam.io_utils import load_rgb_image
from studio_seam.persistence import list_block_states
from studio_seam.pipeline import run_pipeline
from studio_seam.verification import verify_determinism, verify_local_recompute

DESCRIPTION = ROOT / "data" / "block_boundaries.json"
SEED = 20261206


class GeometryAndCurveTests(unittest.TestCase):
    def test_curve_attenuation_difference_is_analytic(self) -> None:
        values = np.linspace(0.05, 0.95, 101)
        params_a = {"gamma": 1.18, "attenuation": 0.10, "offset": 0.0}
        params_b = {"gamma": 1.18, "attenuation": 0.32, "offset": 0.0}
        observed = tone_curve(values, params_a) - tone_curve(values, params_b)
        expected = (0.32 - 0.10) * values * (1.0 - values)
        np.testing.assert_allclose(observed, expected, rtol=1e-12, atol=1e-12)

        interval = analytic_interval_difference(0.45, 0.65, params_a, params_b)
        self.assertGreater(interval["grid_mean_delta_a_minus_b"], 0.04)

    def test_geometry_validation_marks_invalid_blocks_and_keeps_legal_list(self) -> None:
        description = load_json(DESCRIPTION)
        frame = load_rgb_image(resolve_asset(DESCRIPTION, description["frame"]["path"]))
        gain = np.load(resolve_asset(DESCRIPTION, description["gain_field"]["path"]))
        report = validate_geometry(
            description, (frame.shape[1], frame.shape[0]), gain.shape
        )

        self.assertTrue(report["processing_allowed"])
        self.assertEqual(report["status"], "valid_with_excluded_geometry")
        legal_ids = [block["block_id"] for block in report["legal_blocks"]]
        self.assertEqual(
            legal_ids,
            ["B01", "B02", "B03", "B04", "B05", "B06", "B07", "B08"],
        )
        invalid_ids = {row["block_id"] for row in report["invalid_blocks"]}
        self.assertEqual(invalid_ids, {"B-BAD-OOB", "B-BAD-OPEN"})
        reasons = {row["block_id"]: "; ".join(row["reasons"])
                   for row in report["invalid_blocks"]}
        self.assertIn("out_of_bounds", reasons["B-BAD-OOB"])
        self.assertIn("block_not_closed", reasons["B-BAD-OPEN"])
        self.assertEqual(report["summary"]["legal_boundary_count"], 7)
        self.assertTrue(report["topology_connected"])


class EndToEndAcceptanceTests(unittest.TestCase):
    def test_full_chain_attribution_and_local_recompute(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as temporary:
            temporary_path = Path(temporary)
            result = run_pipeline(
                DESCRIPTION,
                temporary_path / "full",
                seed=SEED,
                run_id="test-full",
                persist_db=True,
                db_path=temporary_path / "studio.db",
                fresh_db=True,
            )

            self.assertTrue(result.correction_summary["all_blocks_passed"])
            self.assertLessEqual(
                result.correction_summary["max_abs_block_center_deviation"],
                result.description["reference"]["correction_tolerance"],
            )
            self.assertEqual(result.truth_score["reviewed_misclassified"], 0)
            self.assertEqual(result.truth_score["reviewed_correct"], 7)
            self.assertTrue(all(row["flagged"] for row in result.seam_records))
            causes = {row["ground_truth_cause"] for row in result.attribution_records}
            self.assertEqual(
                causes,
                {"vignette_residual", "curve_inconsistency", "attenuation_mismatch"},
            )
            for review in result.attribution_records:
                self.assertTrue(review["review_passed"])
                self.assertTrue(review["review_truth_match"])

            local_report = verify_local_recompute(
                result,
                output_dir=temporary_path / "verify",
                db_path=temporary_path / "studio.db",
                target_block="B02",
                parameter_name="attenuation",
                new_value=0.14,
            )
            self.assertTrue(local_report["consistent"])
            self.assertTrue(
                local_report["pixel_comparison"]["local_mapped_vs_full_exact"]
            )
            self.assertIsNone(
                local_report["boundary_comparison"]["first_divergent_boundary_id"]
            )
            self.assertEqual(
                local_report["recompute_scope"]["recomputed_boundary_ids"],
                ["E01-B01-B02", "E02-B02-B03"],
            )
            states = {row["block_id"]: row for row in list_block_states(
                temporary_path / "studio.db"
            )}
            self.assertEqual(states["B02"]["current_version"], 2)
            self.assertEqual(states["B02"]["status"], "committed")
            self.assertEqual(states["B01"]["status"], "committed")

            determinism_report = verify_determinism(
                SEED, output_dir=temporary_path / "determinism"
            )
            self.assertTrue(determinism_report["consistent"])
            self.assertTrue(determinism_report["mapped_luminance_exact"])
            self.assertTrue(determinism_report["boundary_seam_records_match"])
            self.assertTrue(determinism_report["attribution_records_match"])

            summary_path = temporary_path / "verify" / "local_recompute_check.json"
            payload = json.loads(summary_path.read_text(encoding="utf-8"))
            self.assertIn("block_states_after_adjustment_pending", payload["database"])
            pending_b02 = next(
                row for row in payload["database"]["block_states_after_adjustment_pending"]
                if row["block_id"] == "B02"
            )
            self.assertEqual(pending_b02["status"], "pending_recompute")


if __name__ == "__main__":
    unittest.main(verbosity=2)
