from __future__ import annotations

import json
import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from mine_survey.checks import _line_self_intersection_points, run_checks
from mine_survey.cli import main as cli_main
from mine_survey.errors import (
    E_CHAINAGE_MONOTONIC,
    E_CONFIDENCE_RANGE,
    E_SECTION_REFERENCE,
)
from mine_survey.geometry import build_axis, build_mesh
from mine_survey.model import validate_project
from mine_survey.pipeline import GEOMETRY_FILES, run_analysis
from mine_survey.sample import adjusted_copy, generate_project
from mine_survey.strokes import build_strokes
from mine_survey.util import sha256_file, write_json


class AcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.project, cls.truth = generate_project(seed=9917)

    def test_axis_mesh_and_standard_checks(self) -> None:
        project = validate_project(self.project)
        axis = build_axis(project)
        mesh = build_mesh(project, axis)
        strokes = build_strokes(project, axis)
        checks = run_checks(project, axis, mesh, strokes)
        self.assertEqual(len(axis["sections"]), len(project["sections"]))
        self.assertGreater(mesh["summary"]["triangle_count"], 0)
        self.assertEqual(checks["summary"]["error_count"], 0)
        for branch in mesh["branches"]:
            self.assertEqual(branch["surface_checks"]["parameter_space_flips"], 0)
            self.assertEqual(branch["surface_checks"]["degenerate_triangles"], 0)

    def test_invalid_inputs_have_stable_business_codes(self) -> None:
        chainage = json.loads(json.dumps(self.project))
        chainage["centerline_points"][0]["chainage"] = (
            chainage["centerline_points"][1]["chainage"] + 1.0
        )
        confidence = json.loads(json.dumps(self.project))
        confidence["centerline_points"][1]["confidence"] = -0.1
        reference = json.loads(json.dumps(self.project))
        reference["sections"][0]["centerline_ref"] = "missing"
        for value, expected in (
            (chainage, E_CHAINAGE_MONOTONIC),
            (confidence, E_CONFIDENCE_RANGE),
            (reference, E_SECTION_REFERENCE),
        ):
            with self.assertRaises(Exception) as context:
                validate_project(value)
            self.assertEqual(getattr(context.exception, "code", None), expected)

    def test_cli_rejects_invalid_input_with_exit_code_two(self) -> None:
        invalid = json.loads(json.dumps(self.project))
        invalid["centerline_points"][1]["confidence"] = 2.0
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "invalid.json"
            write_json(path, invalid)
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                code = cli_main(["validate", "--input", str(path)])
            self.assertEqual(code, 2)
            payload = json.loads(stderr.getvalue())
            self.assertEqual(payload["error"]["code"], E_CONFIDENCE_RANGE)

    def test_repeated_full_runs_are_byte_identical(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            run_analysis(self.project, self.truth, root / "a")
            run_analysis(self.project, self.truth, root / "b")
            for name in GEOMETRY_FILES:
                self.assertEqual(
                    sha256_file(root / "a" / name),
                    sha256_file(root / "b" / name),
                    name,
                )

    def test_incremental_matches_clean_full_recompute(self) -> None:
        adjusted = adjusted_copy(self.project, section_id="SEC-M-06", chainage=48.8)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            run_analysis(self.project, self.truth, root / "full")
            run_analysis(
                adjusted,
                self.truth,
                root / "incremental",
                cache_sources=[root / "full"],
                previous_project=self.project,
            )
            run_analysis(adjusted, self.truth, root / "full_adjusted")
            for name in GEOMETRY_FILES:
                self.assertEqual(
                    sha256_file(root / "incremental" / name),
                    sha256_file(root / "full_adjusted" / name),
                    name,
                )
            incremental = json.loads(
                (root / "incremental" / "incremental.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertTrue(incremental["geometry_consistent"])
            self.assertGreaterEqual(len(incremental["reused_mesh_spans"]), 1)

    def test_width_change_reuses_axis_and_mesh(self) -> None:
        wider = json.loads(json.dumps(self.project))
        wider["config"]["design_width"] = 9.0
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            run_analysis(self.project, self.truth, root / "base")
            run_analysis(
                wider,
                self.truth,
                root / "incremental",
                cache_sources=[root / "base"],
                previous_project=self.project,
            )
            run_analysis(wider, self.truth, root / "full")
            for name in ("axis.json", "mesh.json", "strokes.json"):
                self.assertEqual(
                    sha256_file(root / "incremental" / name),
                    sha256_file(root / "full" / name),
                    name,
                )
            incremental = json.loads(
                (root / "incremental" / "incremental.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(len(incremental["reused_mesh_spans"]), 13)
            self.assertGreater(len(incremental["recomputed_stroke_segments"]), 0)

    def test_degraded_profile_is_stable_and_explainable(self) -> None:
        project, truth = generate_project(seed=9917, profile="degraded")
        with tempfile.TemporaryDirectory() as directory:
            summary = run_analysis(project, truth, Path(directory))
            self.assertIn("status", summary)
            report = json.loads(
                (Path(directory) / "report.json").read_text(encoding="utf-8")
            )
            self.assertTrue(report["truth_available"])
            self.assertGreaterEqual(report["axis"]["max_axis_deviation"], 0.0)

    def test_critical_profile_reports_coverage_gaps(self) -> None:
        project, truth = generate_project(seed=9917, profile="critical")
        with tempfile.TemporaryDirectory() as directory:
            summary = run_analysis(project, truth, Path(directory))
            checks = json.loads(
                (Path(directory) / "checks.json").read_text(encoding="utf-8")
            )
            self.assertGreaterEqual(checks["summary"]["coverage_gap_count"], 2)
            self.assertFalse(summary["overall_pass"])

    def test_bowtie_detector_returns_intersection_point(self) -> None:
        points = [[0, 0], [2, 2], [0, 2], [2, 0], [0, 0]]
        intersections = _line_self_intersection_points(points)
        self.assertTrue(any(abs(point[0] - 1.0) < 1e-9 and abs(point[1] - 1.0) < 1e-9 for point in intersections))

    def test_open_section_mesh_does_not_wrap_seam(self) -> None:
        project = json.loads(json.dumps(self.project))
        for section in project["sections"]:
            if section["branch_id"] == "main":
                section["closed"] = False
        normalized = validate_project(project)
        axis = build_axis(normalized)
        mesh = build_mesh(normalized, axis)
        main = next(branch for branch in mesh["branches"] if branch["id"] == "main")
        expected_per_span = 2 * (normalized["config"]["resample_count"] - 1)
        for span in main["spans"]:
            self.assertEqual(span["triangle_count"], expected_per_span)
            self.assertFalse(span["seam_closed"])

    def test_repeated_closing_vertex_is_flagged_and_removed_once(self) -> None:
        project = json.loads(json.dumps(self.project))
        section = project["sections"][0]
        section["points"].append(section["points"][0])
        normalized = validate_project(project)
        changed = next(
            item for item in normalized["sections"] if item["id"] == section["id"]
        )
        self.assertTrue(changed["closed_duplicate_removed"])
        self.assertEqual(len(changed["points"]), len(section["points"]) - 1)


if __name__ == "__main__":
    unittest.main()
