"""End-to-end smoke and acceptance tests for the offline inspector."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from can_label.demo import _check_injected_defects
from can_label.jsonio import dumps_canonical, load_json
from can_label.pipeline import run_inspection
from can_label.sample_gen import generate_all

CONFIG = PROJECT_ROOT / "configs" / "sample_generation.json"


class GeometryTests(unittest.TestCase):
    def test_curve_frames_and_arc_length(self):
        from can_label.geometry import Curve

        curve = Curve([[[100, 400], [640, 150], [1180, 400]]])
        self.assertGreater(curve.length, 900)
        p0, t0, up0 = curve.frame_at_arc(0.0)
        self.assertGreater(float(t0[0]), 0.8)  # left-to-right tangent
        self.assertLess(float(up0[1]), 0.0)  # visual-up normal points up
        p_mid, _, _ = curve.frame_at_arc(curve.length / 2)
        self.assertLess(float(p_mid[1]), 400)  # arch rises in image coords

    def test_warp_patch_into_quad(self):
        from can_label.geometry import warp_patch_to_quad

        patch = np.ones((20, 30), dtype=float)
        quad = np.array([[100, 100], [130, 100], [130, 120], [100, 120]],
                        dtype=float)
        canvas = warp_patch_to_quad(patch, quad, (200, 200))
        self.assertAlmostEqual(float(canvas[110, 115]), 1.0, delta=0.05)
        self.assertEqual(float(canvas[0, 0]), 0.0)

    def test_canonical_json_deterministic(self):
        obj = {"b": [1.0, 2.0000001], "a": {"x": np.float64(3.14159265)}}
        self.assertEqual(dumps_canonical(obj), dumps_canonical(obj))
        self.assertIn('"a"', dumps_canonical(obj))


class EndToEndBaseCaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="canlabel_test_")
        cls.cfg, cls.generated = generate_all(
            config_path=str(CONFIG), out_root=Path(cls.tmp) / "samples",
            cases=["base"])
        cls.item = cls.generated[0]
        cls.result = run_inspection(
            image_path=cls.item["image"],
            design_path=cls.item["design"],
            plates_config_path=cls.item["plates_config"],
            ground_truth_path=cls.item["ground_truth"],
            out_dir=Path(cls.tmp) / "run")
        cls.gt = load_json(cls.item["ground_truth"])

    def test_output_files_written(self):
        for name in ["char_localization.json", "print_anomalies.json",
                     "evaluation_report.json", "candidate_mask.png"]:
            self.assertTrue((Path(self.tmp) / "run" / name).is_file(), name)
        loc = load_json(Path(self.tmp) / "run" / "char_localization.json")
        ano = load_json(Path(self.tmp) / "run" / "print_anomalies.json")
        self.assertEqual(loc["schema"], "can-label-char-localization/v1")
        self.assertEqual(ano["schema"], "can-label-print-anomalies/v1")
        for anomaly in ano["anomalies"]:
            self.assertIsInstance(anomaly["source_char_index"], int)

    def test_line_and_char_recall(self):
        metrics = self.result["report"]["metrics"]
        self.assertEqual(metrics["line_recall"], 1.0)
        self.assertEqual(metrics["line_precision"], 1.0)
        self.assertEqual(metrics["char_recall"], 1.0)
        self.assertLess(metrics["char_mean_error_px"], 3.0)
        self.assertEqual(metrics["ground_truth_char_count"], 15)

    def test_all_acceptance_checks_pass(self):
        self.assertTrue(self.result["report"]["all_checks_passed"],
                        msg=json.dumps(self.result["report"]["acceptance_checks"],
                                       ensure_ascii=False, indent=2))
        checks = _check_injected_defects(self.gt, self.result["anomalies"])
        failed = [c for c in checks if not c["passed"]]
        self.assertEqual(failed, [], msg=json.dumps(failed, ensure_ascii=False))

    def test_each_injected_defect_type_present(self):
        types = {a["type"] for a in self.result["anomalies"]["anomalies"]}
        for expected in ["width_anomaly", "height_anomaly", "spacing_jump",
                         "broken_stroke", "missing_ink"]:
            self.assertIn(expected, types)

    def test_deterministic_json_bytes(self):
        first = (Path(self.tmp) / "run" / "char_localization.json").read_bytes()
        second_doc = dumps_canonical(self.result["loc"]).encode("utf-8")
        self.assertEqual(first, second_doc)


class CliErrorTests(unittest.TestCase):
    def test_missing_required_args_exit_2_json(self):
        from can_label.cli import main

        with self.assertRaises(SystemExit) as ctx:
            main(["inspect"])
        self.assertEqual(ctx.exception.code, 2)


class AttributionTests(unittest.TestCase):
    def test_attribution_classifies_failure_stages(self):
        import tempfile

        tmp = Path(tempfile.mkdtemp(prefix="canlabel_attr_"))
        _cfg, generated = generate_all(
            config_path=str(CONFIG), out_root=tmp / "samples", cases=["base"])
        item = generated[0]
        cfg_path = tmp / "strict.json"
        cfg_path.write_text(json.dumps({"binary_threshold": 55}), encoding="utf-8")
        result = run_inspection(
            image_path=item["image"],
            design_path=item["design"],
            plates_config_path=item["plates_config"],
            config_path=str(cfg_path),
            ground_truth_path=item["ground_truth"],
            out_dir=tmp / "run")
        report = result["report"]
        valid_stages = {"stroke_extraction", "line_clustering",
                        "char_segmentation"}
        for attr in report["line_attributions"]:
            self.assertIn(attr["attribution_stage"], valid_stages)
        for missed in report["missed_chars"]:
            self.assertIn(missed["attribution_stage"], valid_stages)
        # An over-strict threshold must cause visible misses and attribution.
        self.assertTrue(report["missed_chars"] or report["line_attributions"])
        # Evaluation itself stays structurally valid.
        self.assertIn("metrics", report)
        self.assertIn("acceptance_checks", report)


if __name__ == "__main__":
    unittest.main(verbosity=2)
