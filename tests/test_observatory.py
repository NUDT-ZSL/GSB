import json
import os
import tempfile
import unittest

from observatory.astronomy import (
    equatorial_from_horizontal,
    horizontal_from_equatorial,
    visibility_threshold_deg,
)
from observatory.cli import run
from observatory.generator import generate_scenario
from observatory.incremental import (
    apply_modification,
    build_incremental_report,
    compare_station_results,
    dependency_closure,
)
from observatory.simulator import simulate


def deep_copy(value):
    return json.loads(json.dumps(value))


class AstronomyTests(unittest.TestCase):
    def test_horizontal_equatorial_round_trip(self):
        latitude = 39.9042
        lst = 343.22
        altitude = 42.5
        azimuth = 231.7
        ra, dec = equatorial_from_horizontal(altitude, azimuth, latitude, lst)
        actual_altitude, actual_azimuth = horizontal_from_equatorial(
            ra,
            dec,
            latitude,
            lst,
        )
        self.assertAlmostEqual(actual_altitude, altitude, places=9)
        self.assertAlmostEqual(actual_azimuth, azimuth, places=9)

    def test_visibility_threshold_increases_with_magnitude(self):
        self.assertLess(
            visibility_threshold_deg(1.0),
            visibility_threshold_deg(4.0),
        )
        self.assertEqual(visibility_threshold_deg(100.0), 80.0)


class ScenarioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = generate_scenario(20261130)
        cls.result = simulate(cls.config)
        cls.observation_steps = {
            step["target_id"]: step
            for step in cls.result["steps"]
            if step["operation"] == "observe"
        }

    def test_generation_is_deterministic(self):
        first = generate_scenario(20261130)
        second = generate_scenario(20261130)
        self.assertEqual(first, second)
        other = generate_scenario(7)
        self.assertNotEqual(
            first["catalog"][0]["ra_deg"],
            other["catalog"][0]["ra_deg"],
        )

    def test_step_trajectory_and_schedule_deltas(self):
        steps = {step["step_id"]: step for step in self.result["steps"]}
        self.assertEqual(steps[3]["state_after"]["time_text"], "19:10")
        self.assertEqual(steps[4]["schedule"]["observed_time"], "19:10")
        self.assertEqual(steps[5]["walk"]["arrival_minute"], 19 * 60 + 35)
        self.assertAlmostEqual(steps[5]["walk"]["wait_minutes"], 55.0)
        self.assertAlmostEqual(steps[5]["walk"]["wait_excess_minutes"], 10.0)
        self.assertEqual(steps[5]["status"], "time_conflict")
        self.assertEqual(steps[8]["walk"]["arrival_minute"], 21 * 60 + 45)
        self.assertAlmostEqual(steps[8]["walk"]["late_by_minutes"], 15.0)
        self.assertEqual(steps[10]["state_after"]["time_text"], "22:00")
        self.assertEqual(steps[11]["state_after"]["time_text"], "22:00")

    def test_three_failure_categories_and_hits(self):
        expected = {
            "T01": "hit",
            "T02": "invisible",
            "T03": "field_miss",
            "T04": "time_conflict",
            "T05": "hit",
        }
        self.assertEqual(
            {
                target_id: step["status"]
                for target_id, step in self.observation_steps.items()
            },
            expected,
        )
        self.assertEqual(
            {
                step["attribution"]["category"]
                for step in self.observation_steps.values()
                if step["attribution"]
            },
            {"invisible", "field_miss", "time_conflict"},
        )

    def test_invisible_basis_and_altitude_threshold(self):
        invisible = self.observation_steps["T02"]
        target = invisible["target"]
        self.assertFalse(target["visible"])
        self.assertLess(
            target["altitude_deg"],
            target["visibility_threshold_deg"],
        )
        self.assertIsNotNone(target["altitude_basis"])
        self.assertIn("地平高度", target["altitude_basis"]["statement"])

    def test_fov_component_checks(self):
        hit = self.observation_steps["T01"]
        self.assertTrue(hit["checks"]["in_fov"])
        self.assertLessEqual(
            abs(hit["pointing"]["azimuth_delta_deg"]),
            hit["pointing"]["fov_half_angle_deg"],
        )
        miss = self.observation_steps["T03"]
        self.assertFalse(miss["checks"]["in_fov"])
        self.assertEqual(
            miss["pointing"]["overshoot_components"],
            ["azimuth", "altitude"],
        )

    def test_attribution_is_deduplicated_with_priority(self):
        composite = self.observation_steps["T04"]["attribution"]
        self.assertEqual(composite["category"], "time_conflict")
        self.assertEqual(
            composite["candidate_categories"],
            ["time_conflict", "invisible", "field_miss"],
        )
        self.assertEqual(len(composite["candidate_categories"]), 3)
        self.assertEqual(
            len(set(composite["candidate_categories"])),
            len(composite["candidate_categories"]),
        )
        self.assertTrue(composite["composite"])
        for failure in self.result["failures"]:
            categories = failure["candidate_categories"]
            self.assertEqual(len(categories), len(set(categories)))

    def test_station_and_overall_blockers(self):
        overall = self.result["overall"]
        self.assertFalse(overall["complete"])
        self.assertEqual(
            overall["blocked_stations"],
            ["PLAZA-B", "RIDGE-C", "GARDEN-D"],
        )
        self.assertEqual(overall["single_blocking_stations"], ["PLAZA-B"])
        self.assertEqual(
            overall["composite_blocking_stations"],
            ["RIDGE-C", "GARDEN-D"],
        )
        garden = self.result["station_results"]["GARDEN-D"]
        self.assertEqual(
            garden["composite_cause"],
            "same_step_attribution_conflict",
        )
        self.assertEqual(garden["composite_failure_steps"], [9])

    def test_fatal_step_does_not_advance(self):
        config = deep_copy(self.config)
        config["actions"].append(
            {
                "step_id": 12,
                "type": "turn",
                "station_id": "DOME-A",
                "azimuth_delta_deg": 3.0,
            }
        )
        result = simulate(config)
        last = result["steps"][-1]
        self.assertEqual(last["status"], "error")
        self.assertFalse(last["advanced"])
        self.assertEqual(last["error"]["code"], "not_at_station")
        self.assertEqual(last["state_before"], last["state_after"])

    def test_undefined_target_is_recorded(self):
        config = deep_copy(self.config)
        config["actions"].append(
            {
                "step_id": 12,
                "type": "observe",
                "station_id": "TERRACE-E",
                "target_id": "NO-SUCH-TARGET",
            }
        )
        result = simulate(config)
        last = result["steps"][-1]
        self.assertEqual(last["error"]["code"], "undefined_target")
        self.assertFalse(last["advanced"])
        self.assertEqual(result["errors"][-1]["step_id"], 12)


class IncrementalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = generate_scenario(20261130)
        cls.baseline = simulate(cls.config)
        cls.modified = apply_modification(cls.config)
        cls.closure = dependency_closure(
            cls.modified,
            cls.config["modification"]["station_id"],
        )
        cls.full = simulate(cls.modified)
        cls.incremental = simulate(
            cls.modified,
            reuse_steps=cls.baseline["steps"],
            recompute_stations=cls.closure["affected_stations"],
        )
        cls.report = build_incremental_report(
            cls.modified,
            cls.baseline,
            cls.full,
            cls.incremental,
            cls.closure,
        )

    def test_dependency_closure(self):
        self.assertEqual(
            self.closure["affected_stations"],
            ["RIDGE-C"],
        )
        self.assertEqual(
            self.closure["unaffected_stations"],
            ["DOME-A", "PLAZA-B", "GARDEN-D", "TERRACE-E"],
        )
        self.assertEqual(
            self.closure["dependency_edges_used"],
            [],
        )
        self.assertEqual(self.closure["strategy"], "orientation_local_only")

    def test_only_affected_steps_are_recomputed(self):
        execution = self.incremental["execution"]
        self.assertEqual(execution["reused_steps"], [1, 2, 3, 4, 8, 9, 10, 11])
        self.assertEqual(
            execution["recomputed_steps"],
            [5, 6, 7],
        )
        self.assertTrue(
            self.report["incremental_execution"][
                "only_affected_stations_recomputed"
            ]
        )

    def test_incremental_matches_full_field_by_field(self):
        self.assertTrue(self.report["incremental_matches_full"])
        comparison = self.report["comparison"]
        self.assertTrue(comparison["consistent"])
        self.assertIsNone(comparison["first_inconsistent_station"])
        self.assertIsNone(comparison["first_inconsistency"])
        self.assertEqual(comparison["compared_station_count"], 5)
        self.assertGreater(comparison["compared_field_count"], 5)

    def test_mismatch_locator_reports_first_station(self):
        tampered = deep_copy(self.incremental)
        tampered["station_results"]["PLAZA-B"]["hit_count"] = 99
        tampered["station_results"]["GARDEN-D"]["block_types"] = ["field_miss"]
        comparison = compare_station_results(self.modified, self.full, tampered)
        self.assertFalse(comparison["consistent"])
        self.assertEqual(comparison["first_inconsistent_station"], "PLAZA-B")
        self.assertEqual(
            comparison["first_inconsistency"]["field"],
            "hit_count",
        )

    def test_schedule_modification_uses_same_closure_and_audit(self):
        config = deep_copy(self.config)
        config["modification"] = {
            "kind": "schedule",
            "station_id": "RIDGE-C",
            "field": "open_minute",
            "delta_minutes": 5,
            "reason": "test schedule change",
        }
        modified = apply_modification(config)
        closure = dependency_closure(modified, "RIDGE-C")
        full = simulate(modified)
        incremental = simulate(
            modified,
            reuse_steps=self.baseline["steps"],
            recompute_stations=closure["affected_stations"],
        )
        comparison = compare_station_results(modified, full, incremental)
        self.assertTrue(comparison["consistent"])
        self.assertEqual(
            closure["affected_stations"],
            ["RIDGE-C", "GARDEN-D", "TERRACE-E"],
        )
        self.assertEqual(closure["strategy"], "time_dependency_closure")
        ridge_schedule = modified["timetable"]["RIDGE-C"]
        self.assertEqual(ridge_schedule["open_minute"], 20 * 60 + 35)


class CliTests(unittest.TestCase):
    def test_cli_writes_reviewable_artifacts(self):
        with tempfile.TemporaryDirectory() as output_dir:
            exit_code = run(
                [
                    "--seed",
                    "20261130",
                    "--out",
                    output_dir,
                    "--quiet",
                ]
            )
            self.assertEqual(exit_code, 0)
            expected = [
                "input.json",
                "catalog.json",
                "stations.json",
                "timetable.json",
                "operations.json",
                "trajectory.json",
                "summary.json",
                "attribution.json",
                "incremental_report.json",
                "result.json",
                "report.txt",
            ]
            for filename in expected:
                path = os.path.join(output_dir, filename)
                self.assertTrue(os.path.exists(path), filename)
                if filename.endswith(".json"):
                    with open(path, "r", encoding="utf-8") as handle:
                        json.load(handle)
            with open(
                os.path.join(output_dir, "report.txt"),
                "r",
                encoding="utf-8",
            ) as handle:
                report = handle.read()
            self.assertIn("增量与全量一致: 是", report)
            self.assertIn("首个不一致站点: 无", report)

    def test_cli_schedule_override_uses_time_closure(self):
        with tempfile.TemporaryDirectory() as output_dir:
            exit_code = run(
                [
                    "--seed",
                    "20261130",
                    "--out",
                    output_dir,
                    "--modify-station",
                    "RIDGE-C",
                    "--modify-field",
                    "open_minute",
                    "--modify-delta",
                    "5",
                    "--quiet",
                ]
            )
            self.assertEqual(exit_code, 0)
            with open(
                os.path.join(output_dir, "incremental_report.json"),
                "r",
                encoding="utf-8",
            ) as handle:
                report = json.load(handle)
            self.assertEqual(
                report["dependency_closure"]["strategy"],
                "time_dependency_closure",
            )
            self.assertEqual(
                report["dependency_closure"]["affected_stations"],
                ["RIDGE-C", "GARDEN-D", "TERRACE-E"],
            )


if __name__ == "__main__":
    unittest.main()
