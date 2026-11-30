from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

from multicam_calib.geometry import estimate_homography, triangulate_linear
from multicam_calib.verification import verify_report


ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "data" / "synthetic"


class GeometryTests(unittest.TestCase):
    def test_homography_and_triangulation(self):
        board_points = np.array(
            [[0.0, 0.0], [20.0, 0.0], [40.0, 0.0], [0.0, 20.0], [40.0, 20.0]]
        )
        H = np.array(
            [[2.0, 0.1, 300.0], [0.05, 1.9, 200.0], [0.0001, 0.0002, 1.0]]
        )
        homogeneous = np.column_stack([board_points, np.ones(len(board_points))])
        pixels_h = (H @ homogeneous.T).T
        pixels = pixels_h[:, :2] / pixels_h[:, 2:3]
        estimated, _ = estimate_homography(board_points, pixels)
        projected_h = (estimated @ homogeneous.T).T
        projected = projected_h[:, :2] / projected_h[:, 2:3]
        self.assertLess(float(np.max(np.abs(projected - pixels))), 1e-9)

        cameras = [
            (np.eye(3), np.array([0.0, 0.0, 0.0])),
            (np.eye(3), np.array([200.0, 0.0, 0.0])),
        ]
        X = np.array([40.0, 20.0, 500.0])
        projections = []
        normalized = []
        for R_wc, t_wc in cameras:
            R_cw = R_wc.T
            t_cw = -R_cw @ t_wc
            projections.append(np.column_stack([R_cw, t_cw]))
            Xc = R_cw @ X + t_cw
            normalized.append(Xc[:2] / Xc[2])
        estimated_X = triangulate_linear(projections, normalized)
        self.assertLess(float(np.linalg.norm(estimated_X - X)), 1e-8)


class ReportTests(unittest.TestCase):
    @unittest.skipUnless(
        (ROOT / "reports" / "calibration_report.json").exists(),
        "checked-in calibration report is missing",
    )
    def test_checked_in_report_verifies_independently(self):
        report = json.loads(
            (ROOT / "reports" / "calibration_report.json").read_text(encoding="utf-8")
        )
        self.assertTrue(report["ground_truth_verification"]["passed"])
        self.assertTrue(report["quality_summary"]["usable_for_measurement"])
        result = verify_report(
            ROOT / "reports" / "calibration_report.json",
            SAMPLE,
            SAMPLE / "board.json",
        )
        self.assertTrue(result["passed"], result)
        self.assertEqual(result["report_quality_status"], "partial")


class CliErrorTests(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, "-m", "multicam_calib", *args],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )

    def test_missing_input_returns_two(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            result = self.run_cli(
                "calibrate",
                "--input",
                str(Path(temp_dir) / "missing"),
                "--report",
                str(Path(temp_dir) / "report.json"),
            )
            self.assertEqual(result.returncode, 2)
            self.assertIn("ERROR INPUT_NOT_FOUND", result.stderr)

    def test_malformed_json_returns_three(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            observations = Path(temp_dir) / "observations.json"
            observations.write_text("{not-json", encoding="utf-8")
            result = self.run_cli(
                "calibrate",
                "--input",
                str(observations),
                "--board",
                str(SAMPLE / "board.json"),
                "--report",
                str(Path(temp_dir) / "report.json"),
            )
            self.assertEqual(result.returncode, 3)
            self.assertIn("ERROR OBSERVATION_FORMAT_INVALID", result.stderr)

    def test_all_cameras_failed_returns_four_and_writes_report(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            board_doc = json.loads((SAMPLE / "board.json").read_text(encoding="utf-8"))
            (temp / "board.json").write_text(json.dumps(board_doc), encoding="utf-8")
            observations = {
                "schema_version": "1.0",
                "cameras": [
                    {
                        "id": "badcam",
                        "width": 1600,
                        "height": 1200,
                        "frames": [
                            {
                                "frame_id": "f0",
                                "marker_ids": [0, 1, 2, 3],
                                "pixels": [[10, 10], [20, 20], [30, 30], [40, 40]],
                            }
                        ],
                    }
                ],
                "tie_points": [],
            }
            (temp / "observations.json").write_text(
                json.dumps(observations), encoding="utf-8"
            )
            report_path = temp / "report.json"
            result = self.run_cli(
                "calibrate",
                "--input",
                str(temp),
                "--report",
                str(report_path),
            )
            self.assertEqual(result.returncode, 4)
            self.assertIn("ERROR ALL_CAMERAS_FAILED", result.stderr)
            report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(report["quality_summary"]["status"], "fail")
            self.assertEqual(report["quality_summary"]["active_cameras"], [])


if __name__ == "__main__":
    unittest.main()

