from __future__ import annotations

import copy
import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from clockwork_demo.consistency import compare_views
from clockwork_demo.diagnostics import filter_diagnostics
from clockwork_demo.engine import run_analysis
from clockwork_demo.errors import ProjectValidationError
from clockwork_demo.parser import (
    load_json,
    parse_project,
    parse_revisions,
)
from clockwork_demo.simulation import simulate_project


ROOT = Path(__file__).resolve().parents[1]
PROJECT_PATH = ROOT / "data" / "clock_project.json"
REVISIONS_PATH = ROOT / "data" / "revisions.json"
ESCAPEMENT_REVISIONS_PATH = ROOT / "data" / "revisions_escapement.json"
REFERENCE_PATH = ROOT / "reference" / "independent_reference.json"


class ReferenceAcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.raw_project = load_json(PROJECT_PATH)
        cls.reference = load_json(REFERENCE_PATH)
        cls.project = parse_project(cls.raw_project)
        (
            cls.revised_project,
            cls.revision_set,
            cls.applied_info,
        ) = parse_revisions(load_json(REVISIONS_PATH), cls.project)

    def test_units_are_normalized_to_si(self) -> None:
        self.assertAlmostEqual(
            self.project.axes["axis_center"].position_m[0], 0.01125
        )
        self.assertAlmostEqual(
            self.project.gears["gear_barrel_wheel"].module_m, 0.00025
        )
        self.assertAlmostEqual(
            self.project.escapement.inertia_kg_m2, 2.6e-6
        )
        self.assertAlmostEqual(
            self.project.escapement.stiffness_nm_per_rad, 9.8e-5
        )
        self.assertAlmostEqual(
            self.project.escapement.release_phases_rad[0], math.pi / 2
        )

    def test_baseline_matches_independent_reference(self) -> None:
        self._assert_run_matches_reference(
            simulate_project(self.project),
            self.reference["baseline"],
        )
        self.assertEqual(
            self.reference["baseline"]["mismatched_meshes"][0]["mesh_id"],
            "mesh_center_hour",
        )

    def test_revised_matches_independent_reference(self) -> None:
        run = simulate_project(self.revised_project)
        self._assert_run_matches_reference(
            run, self.reference["revised"]
        )
        self.assertEqual(self.reference["revised"]["mismatched_meshes"], [])
        releases = run["release_records"]
        self.assertEqual(
            len(releases),
            sum(segment["release_count"] for segment in run["segments"]),
        )
        previous_time = -math.inf
        previous_angle = 0.0
        for release in releases:
            self.assertGreaterEqual(release["time_s"], previous_time)
            previous_time = release["time_s"]
            self.assertIn(round(release["phase_deg"]), {90, 270})
            self.assertAlmostEqual(release["wheel_step_deg"], 6.0)
            self.assertAlmostEqual(
                release["escape_wheel_angle_before_deg"],
                previous_angle,
            )
            self.assertAlmostEqual(
                release["escape_wheel_angle_after_deg"],
                release["escape_wheel_angle_before_deg"] + 6.0,
            )
            previous_angle = release["escape_wheel_angle_after_deg"]

    def test_set_hands_reverse_positions_by_cumulative_ratio(self) -> None:
        run = simulate_project(self.revised_project)
        segment = next(
            item for item in run["segments"] if item["segment_id"] == "S05"
        )
        operation = next(
            item
            for item in segment["operations"]
            if item["type"] == "set_hands"
        )
        target_ratio = run["train_analysis"]["axes"]["axis_center"][
            "cumulative_ratio"
        ]
        root_delta = operation["applied_delta_deg"] / target_ratio
        for axis_id, axis in run["train_analysis"]["axes"].items():
            expected = root_delta * axis["cumulative_ratio"]
            self.assertAlmostEqual(
                operation["differences_from_current_deg"][axis_id],
                expected,
                places=6,
                msg=axis_id,
            )

    def _assert_run_matches_reference(
        self,
        run: dict,
        reference: dict,
    ) -> None:
        self.assertAlmostEqual(
            run["escapement_model"]["period_s"],
            reference["period_s"],
            places=9,
        )
        self.assertAlmostEqual(
            run["train_analysis"]["escapement_rpm"],
            reference["escape_wheel_rpm"],
            places=9,
        )
        for axis_id, expected in reference["axes"].items():
            actual = run["train_analysis"]["axes"][axis_id]
            self.assertAlmostEqual(
                actual["cumulative_ratio"],
                expected["cumulative_ratio"],
                places=9,
                msg=axis_id,
            )
            self.assertAlmostEqual(
                actual["speed_rpm"],
                expected["speed_rpm"],
                places=9,
                msg=axis_id,
            )
            self.assertEqual(
                actual["direction_sign"],
                expected["direction_sign"],
                axis_id,
            )
        self.assertEqual(
            len(run["segments"]),
            len(reference["segments"]),
        )
        for actual_segment, expected_segment in zip(
            run["segments"], reference["segments"]
        ):
            self.assertEqual(
                actual_segment["segment_id"],
                expected_segment["segment_id"],
            )
            self.assertEqual(
                actual_segment["release_count"],
                expected_segment["release_count"],
                actual_segment["segment_id"],
            )
            for hand_id, expected_angle in expected_segment[
                "hands_deg"
            ].items():
                actual_angle = actual_segment["hands"][hand_id]["angle_deg"]
                self.assertAlmostEqual(
                    _angle_delta(actual_angle, expected_angle),
                    0.0,
                    places=8,
                    msg=f"{actual_segment['segment_id']}/{hand_id}",
                )


class RevisionLocalityTests(unittest.TestCase):
    def test_local_full_consistency_closure_and_diagnostic(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            outcome = run_analysis(PROJECT_PATH, REVISIONS_PATH, temp_dir)
            self.assertEqual(outcome["status"], "PASS")
            self.assertTrue(outcome["consistency"]["consistent"])
            self.assertTrue(outcome["consistency"]["release_approved"])
            result = outcome["result"]
            self.assertEqual(
                result["revision_impact"]["affected"]["axes"],
                ["axis_hour"],
            )
            self.assertEqual(
                result["revision_impact"]["affected"]["branches"],
                ["branch_motion_works"],
            )
            self.assertEqual(
                result["revision_impact"]["affected"]["segments"],
                ["S03", "S04", "S05", "S06", "S07"],
            )
            self.assertEqual(
                result["revision_impact"]["unaffected"]["segments"],
                ["S01", "S02"],
            )
            self.assertEqual(
                result["revision_impact"]["changed"][
                    "baseline_ratio_mismatches"
                ][0]["mesh_id"],
                "mesh_center_hour",
            )
            self.assertEqual(
                result["revision_impact"]["changed"][
                    "revised_ratio_mismatches"
                ],
                [],
            )
            by_id = {
                segment["segment_id"]: segment
                for segment in result["segments"]
            }
            self.assertEqual(
                by_id["S01"]["result_origin"], "reused_baseline"
            )
            self.assertEqual(
                by_id["S03"]["result_origin"], "local_recomputed"
            )
            self.assertEqual(by_id["S03"]["recomputed_axes"], ["axis_hour"])
            for segment in result["segments"]:
                deviation = segment["deviation"]
                self.assertTrue(deviation["closed"])
                self.assertAlmostEqual(
                    deviation["allocation_sum_deg"],
                    deviation["observable_deviation_deg"],
                    places=9,
                )
                self.assertAlmostEqual(
                    deviation["closure_error_deg"], 0.0, places=9
                )
                labels = [
                    item["label"] for item in deviation["cause_ranking"]
                ]
                self.assertEqual(
                    sorted(labels),
                    ["escapement_parameter", "gear_ratio_mismatch"],
                )

            diagnostics = outcome["diagnostics"]
            self.assertIsNotNone(diagnostics)
            result_path = Path(temp_dir) / "clockwork_result.json"
            self.assertEqual(
                diagnostics["source"]["result_sha256"],
                _sha256(result_path),
            )
            filtered = filter_diagnostics(
                diagnostics,
                segment_id="S05",
                axis_id="axis_hour",
            )
            self.assertEqual(len(filtered["segments"]), 1)
            query_segment = filtered["segments"][0]
            self.assertEqual(
                query_segment["axis"]["speed_rpm"],
                by_id["S05"]["axes"]["axis_hour"]["speed_rpm"],
            )
            self.assertTrue(query_segment["release_records"])
            self.assertEqual(
                query_segment["cause_allocation"],
                by_id["S05"]["deviation"],
            )

            full = load_json(Path(temp_dir) / "full_recompute.json")
            corrupted = copy.deepcopy(result)
            corrupted["segments"][0]["axes"]["axis_barrel"][
                "speed_rpm"
            ] = 123.0
            corrupted["segments"][3]["axes"]["axis_hour"][
                "angle_after_deg"
            ] += 5.0
            comparison = compare_views(corrupted, full)
            self.assertFalse(comparison["consistent"])
            self.assertEqual(
                comparison["first_mismatch"]["segment_id"], "S01"
            )
            self.assertEqual(
                comparison["first_mismatch"]["axis_id"], "axis_barrel"
            )
            self.assertGreaterEqual(len(comparison["mismatches"]), 2)
            locations = {
                (item["segment_id"], item["axis_id"])
                for item in comparison["mismatches"]
            }
            self.assertIn(("S01", "axis_barrel"), locations)
            self.assertIn(("S04", "axis_hour"), locations)

    def test_escapement_revision_uses_global_clock_dependency(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            outcome = run_analysis(
                PROJECT_PATH,
                ESCAPEMENT_REVISIONS_PATH,
                temp_dir,
            )
            self.assertEqual(outcome["status"], "PASS")
            result = outcome["result"]
            self.assertEqual(
                result["revision_impact"]["affected"]["segments"],
                ["S03", "S04", "S05", "S06", "S07"],
            )
            self.assertEqual(
                len(result["revision_impact"]["affected"]["axes"]),
                len(parse_project(load_json(PROJECT_PATH)).axes),
            )
            self.assertEqual(
                result["revision_impact"]["unaffected"]["segments"],
                ["S01", "S02"],
            )
            self.assertTrue(result["consistency"]["consistent"])
            self.assertEqual(
                result["escapement_model"]["period_s"], 1.0
            )


class ValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.raw = load_json(PROJECT_PATH)
        cls.revisions = load_json(REVISIONS_PATH)

    def test_zero_teeth_is_rejected_with_business_code(self) -> None:
        raw = copy.deepcopy(self.raw)
        ge = next(
            gear
            for gear in raw["gears"]
            if gear["id"] == "gear_third_wheel"
        )
        ge["teeth"] = 0
        codes = _parse_error_codes(raw)
        self.assertIn("CW3001", codes)

    def test_cycle_is_rejected_with_business_code(self) -> None:
        raw = copy.deepcopy(self.raw)
        raw["meshes"].append(
            {
                "id": "mesh_hour_center_cycle",
                "branch_id": "branch_motion_works",
                "driver_gear_id": "gear_hour_wheel",
                "driven_gear_id": "gear_center_pinion",
                "engagement": "external",
            }
        )
        raw["design_reference"]["mesh_ratios"][
            "mesh_hour_center_cycle"
        ] = 12.0
        codes = _parse_error_codes(raw)
        self.assertTrue(
            {"CW2003", "CW2005"}.issubset(set(codes)),
            codes,
        )

    def test_mesh_module_mismatch_is_rejected(self) -> None:
        raw = copy.deepcopy(self.raw)
        gear = next(
            gear
            for gear in raw["gears"]
            if gear["id"] == "gear_escape_pinion"
        )
        gear["module"] = 0.3
        codes = _parse_error_codes(raw)
        self.assertIn("CW3003", codes)

    def test_mesh_center_distance_mismatch_is_rejected(self) -> None:
        raw = copy.deepcopy(self.raw)
        axis = next(
            axis for axis in raw["axes"] if axis["id"] == "axis_hour"
        )
        axis["position"]["y"] = -19.5
        codes = _parse_error_codes(raw)
        self.assertIn("CW3006", codes)

    def test_unknown_unit_is_rejected(self) -> None:
        raw = copy.deepcopy(self.raw)
        raw["units"]["length"] = "inch"
        codes = _parse_error_codes(raw)
        self.assertIn("CW1002", codes)

    def test_stale_revision_is_rejected(self) -> None:
        revisions = copy.deepcopy(self.revisions)
        revisions["revisions"][0]["old_value"] = 121
        project = parse_project(self.raw)
        with self.assertRaises(ProjectValidationError) as caught:
            parse_revisions(revisions, project)
        self.assertIn(
            "CW6002",
            [error.code for error in caught.exception.errors],
        )

    def test_revision_units_are_converted_to_project_units_on_write(self) -> None:
        project = parse_project(self.raw)
        revisions = {
            "schema_version": "1.0",
            "project_id": project.id,
            "revisions": [
                {
                    "id": "REV-SI-UNIT",
                    "order": 1,
                    "target_type": "escapement",
                    "target_id": "esc_main",
                    "field": "stiffness",
                    "old_value": 9.8e-5,
                    "new_value": 9.869604401089358e-5,
                    "unit": "N_m_per_rad",
                }
            ],
        }
        revised, _, _ = parse_revisions(revisions, project)
        self.assertAlmostEqual(
            revised.escapement.stiffness_nm_per_rad,
            9.869604401089358e-5,
        )
        self.assertAlmostEqual(
            revised.raw["escapement"]["stiffness"],
            0.09869604401089358,
        )

    def test_tooth_only_revision_is_accepted(self) -> None:
        project = parse_project(self.raw)
        revisions = copy.deepcopy(self.revisions)
        revisions["revisions"] = [revisions["revisions"][0]]
        revised, _, _ = parse_revisions(revisions, project)
        gear = revised.gears["gear_hour_wheel"]
        self.assertEqual(gear.teeth, 144)
        self.assertAlmostEqual(
            revised.axes["axis_hour"].position_m[1], -0.0165
        )

    def test_rejected_run_writes_structured_result(self) -> None:
        raw = copy.deepcopy(self.raw)
        gear = next(
            gear
            for gear in raw["gears"]
            if gear["id"] == "gear_hour_wheel"
        )
        gear["teeth"] = 0
        with tempfile.TemporaryDirectory() as temp_dir:
            project_path = Path(temp_dir) / "invalid.json"
            project_path.write_text(
                json.dumps(raw, ensure_ascii=False),
                encoding="utf-8",
            )
            outcome = run_analysis(
                project_path,
                REVISIONS_PATH,
                Path(temp_dir) / "out",
            )
            self.assertEqual(outcome["status"], "REJECTED")
            result = load_json(Path(temp_dir) / "out" / "clockwork_result.json")
            self.assertEqual(result["status"], "REJECTED")
            self.assertIn(
                "CW3001",
                [error["code"] for error in result["errors"]],
            )


class CliSmokeTests(unittest.TestCase):
    def test_cli_run_and_diagnose(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            run = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "run_demo.py"),
                    "--project",
                    str(PROJECT_PATH),
                    "--revisions",
                    str(REVISIONS_PATH),
                    "--output-dir",
                    temp_dir,
                ],
                cwd=ROOT,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertIn("consistency: PASS", run.stdout)
            for name in (
                "clockwork_result.json",
                "full_recompute.json",
                "local_recompute.json",
                "diagnostics.json",
                "diagnostics.txt",
                "consistency.json",
                "run_manifest.json",
            ):
                self.assertTrue((Path(temp_dir) / name).exists(), name)
            diagnose = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "run_demo.py"),
                    "diagnose",
                    "--results-dir",
                    temp_dir,
                    "--segment",
                    "S05",
                    "--axis",
                    "axis_hour",
                    "--json",
                ],
                cwd=ROOT,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(diagnose.returncode, 0, diagnose.stderr)
            payload = json.loads(diagnose.stdout)
            self.assertEqual(payload["filter"]["segment_id"], "S05")
            self.assertEqual(payload["filter"]["axis_id"], "axis_hour")
            self.assertEqual(len(payload["segments"]), 1)


def _parse_error_codes(raw: dict) -> list[str]:
    with unittest.TestCase().assertRaises(
        ProjectValidationError
    ) as caught:
        parse_project(raw)
    return [error.code for error in caught.exception.errors]


def _angle_delta(actual: float, expected: float) -> float:
    return (actual - expected + 180.0) % 360.0 - 180.0


def _sha256(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    digest.update(path.read_bytes())
    return digest.hexdigest()


if __name__ == "__main__":
    unittest.main()
