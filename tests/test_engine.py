from __future__ import annotations

import copy
import unittest

from parade_engine.engine import (
    build_report,
    compare_frame_results,
    compile_project,
    frame_result_sha256,
)
from parade_engine.generator import generate_project
from parade_engine.geometry import (
    convex_polygon_intersection,
    polygon_area,
    union_intersection_area,
)
from parade_engine.revision import apply_revision, evaluate_demo_revisions, evaluate_revision
from parade_engine.validation import validate_project


class GeometryTests(unittest.TestCase):
    def test_polygon_intersection_and_union_area(self) -> None:
        left = [(0.0, 0.0), (2.0, 0.0), (2.0, 2.0), (0.0, 2.0)]
        right = [(1.0, 0.0), (3.0, 0.0), (3.0, 2.0), (1.0, 2.0)]
        intersection = convex_polygon_intersection(left, right)
        self.assertAlmostEqual(polygon_area(intersection), 2.0, places=6)
        self.assertAlmostEqual(
            union_intersection_area([left, right]),
            6.0,
            places=6,
        )
        clip = [(1.5, 0.5), (2.5, 0.5), (2.5, 1.5), (1.5, 1.5)]
        self.assertAlmostEqual(
            union_intersection_area([left, right], clip),
            1.0,
            places=6,
        )


class GeneratedProjectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.project = generate_project(42)
        cls.compiled = compile_project(cls.project)
        cls.report = build_report(cls.compiled)

    def test_project_validates_cleanly(self) -> None:
        self.assertEqual(validate_project(self.project), [])
        self.assertEqual(self.report["business_errors"], [])

    def test_fixed_seed_is_byte_stable(self) -> None:
        replay = generate_project(42)
        replay_compiled = compile_project(replay)
        self.assertEqual(self.project.fingerprint, replay.fingerprint)
        self.assertEqual(
            frame_result_sha256(self.compiled.frames),
            frame_result_sha256(replay_compiled.frames),
        )
        self.assertNotEqual(generate_project(43).fingerprint, self.project.fingerprint)

    def test_segment_boundary_and_overshoot_warnings(self) -> None:
        boundary_frames = [
            frame
            for frame in self.compiled.frames
            if any(
                warning["code"] == "W_SEGMENT_BOUNDARY_OVERLAP"
                for warning in frame["warnings"]
            )
        ]
        self.assertEqual(len(boundary_frames), 1)
        self.assertEqual(boundary_frames[0]["frame"], 37)
        self.assertEqual(boundary_frames[0]["segment_id"], "seg-02")
        self.assertIn("[start_m, end_m)", self.report["route"]["boundary_rule"])
        last = self.compiled.frames[-1]
        self.assertTrue(
            any(warning["code"] == "W_ROUTE_OVERSHOOT" for warning in last["warnings"])
        )
        self.assertAlmostEqual(
            last["mileage_m"],
            self.report["route"]["total_length_m"],
            places=6,
        )

    def test_same_frame_candidates_and_priority_adjudication(self) -> None:
        frame_11 = self.compiled.frames[11]
        candidate_ids = {
            event["source_trigger_id"] for event in frame_11["candidate_events"]
        }
        self.assertEqual(
            candidate_ids,
            {"trg-01-music", "trg-02-light"},
        )
        reasons = {
            item["loser_trigger_id"]: item["basis_kind"]
            for item in self.compiled.resolution.adjudications
        }
        self.assertEqual(reasons["trg-01-music"], "conflict_declaration")
        self.assertEqual(reasons["trg-03-interaction"], "priority_compare")
        self.assertEqual(
            {
                event["source_trigger_id"]
                for event in frame_11["effective_events"]
            },
            {"trg-02-light"},
        )
        suppressed_frames = []
        effective_frames = []
        for frame in self.compiled.frames:
            if any(
                event["source_trigger_id"] == "trg-03-interaction"
                for event in frame["suppressed_events"]
            ):
                suppressed_frames.append(frame["frame"])
            if any(
                event["source_trigger_id"] == "trg-03-interaction"
                for event in frame["effective_events"]
            ):
                effective_frames.append(frame["frame"])
        self.assertEqual(suppressed_frames, list(range(24, 30)))
        self.assertEqual(effective_frames, [30, 31, 32])

    def test_empty_candidate_frame_list(self) -> None:
        expected = [
            frame["frame"]
            for frame in self.compiled.frames
            if not frame["candidate_events"]
        ]
        self.assertEqual(self.report["empty_candidate_frames"], expected)
        self.assertGreater(len(expected), 0)
        self.assertIn(0, expected)

    def test_lighting_overlap_and_fully_uncovered_markers(self) -> None:
        summary = {
            item["scene_id"]: item
            for item in self.report["lighting_coverage_summary"]
        }
        self.assertTrue(summary["ls-02-narrow"]["fully_uncovered"])
        self.assertEqual(summary["ls-02-narrow"]["overlap_area_m2"], 0.0)
        self.assertGreater(summary["ls-04-good"]["coverage_ratio"], 0.2)
        self.assertLessEqual(summary["ls-04-good"]["coverage_ratio"], 1.0)
        self.assertGreaterEqual(summary["ls-04-good"]["misalignment_m"], 0.0)

    def test_device_limit_excess_fields(self) -> None:
        over_items = [
            item
            for frame in self.compiled.frames
            for item in frame["over_limit_devices"]
        ]
        self.assertTrue(over_items)
        self.assertTrue(any(item["audio_channel_excess"] for item in over_items))
        self.assertTrue(any(item["light_fixture_excess"] for item in over_items))
        self.assertTrue(
            any(item["response_latency_excess_frames"] for item in over_items)
        )
        for item in over_items:
            self.assertTrue(
                item["audio_channel_excess"]
                or item["light_fixture_excess"]
                or item["response_latency_excess_frames"]
            )
            for latency in item["latency_basis"]:
                self.assertEqual(
                    latency["delay_frames"],
                    latency["effective_frame"] - latency["trigger_frame"],
                )
        test_frame = self.compiled.frames[11]
        light = next(
            item
            for item in test_frame["over_limit_devices"]
            if item["device_id"] == "dev-light"
        )
        self.assertEqual(light["light_fixture_excess"], 1)

    def test_interaction_causes_are_split_by_ordered_attribution(self) -> None:
        dominant = {
            item["segment_id"]: item["dominant_cause"]
            for item in self.report["interaction_segments"]
        }
        self.assertEqual(dominant["seg-01"], "priority_suppression")
        self.assertEqual(dominant["seg-02"], "lighting_coverage_gap")
        self.assertEqual(dominant["seg-03"], "response_offset")
        self.assertEqual(dominant["seg-04"], "perceived")
        for segment in self.report["interaction_segments"]:
            allocated = sum(
                component["frames"] for component in segment["components"].values()
            )
            self.assertEqual(allocated, segment["unperceived_frames"])


class RevisionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.project = generate_project(42)
        cls.compiled = compile_project(cls.project)

    def test_demo_revisions_match_full_recompute(self) -> None:
        results = evaluate_demo_revisions(self.project, self.compiled)
        applied = [item for item in results if item["status"] == "applied"]
        rejected = [item for item in results if item["status"] == "rejected"]
        self.assertEqual(len(applied), 3)
        self.assertEqual(len(rejected), 2)
        for result in applied:
            self.assertTrue(result["comparison"]["match"])
            self.assertIsNone(result["comparison"]["first_mismatch"])
        self.assertEqual(
            {error["code"] for item in rejected for error in item["business_errors"]},
            {"E041_REVISION_DEPENDENCY_MISSING", "E042_REVISION_CLIPPED"},
        )

    def test_trigger_revision_has_locality_and_reuses_cache(self) -> None:
        revision = {
            "id": "local-priority",
            "kind": "trigger_update",
            "target": "trg-04-announce",
            "changes": {"priority": 1},
        }
        result = evaluate_revision(self.project, revision, baseline=self.compiled)
        self.assertEqual(result["status"], "applied")
        self.assertEqual(
            result["recomputation"]["recomputed_trigger_ids"],
            ["trg-04-announce"],
        )
        self.assertEqual(len(result["recomputation"]["reused_trigger_ids"]), 14)
        self.assertEqual(result["affected"]["segments"], ["seg-01"])
        self.assertEqual(
            result["affected"]["triggers"],
            ["trg-03-interaction", "trg-04-announce"],
        )
        self.assertTrue(result["comparison"]["match"])

    def test_clipped_revision_is_rejected(self) -> None:
        revision = {
            "id": "clip",
            "kind": "route_update",
            "target": "seg-01",
            "changes": {
                "points": [
                    [2.0, 2.0],
                    [2.4, 2.0],
                ]
            },
        }
        outcome = apply_revision(self.project, revision)
        self.assertIsNone(outcome.project)
        self.assertEqual(outcome.errors[0].code, "E042_REVISION_CLIPPED")

    def test_missing_revision_dependency_is_rejected(self) -> None:
        revision = {
            "id": "missing",
            "kind": "trigger_update",
            "target": "trg-01-music",
            "changes": {"device_id": "does-not-exist"},
        }
        outcome = apply_revision(self.project, revision)
        self.assertIsNone(outcome.project)
        self.assertEqual(outcome.errors[0].code, "E041_REVISION_DEPENDENCY_MISSING")

    def test_compare_reports_first_frame_mismatch(self) -> None:
        first = copy.deepcopy(self.compiled.frames)
        second = copy.deepcopy(first)
        second[7]["mileage_m"] += 0.01
        comparison = compare_frame_results(first, second, ["seg-01", "seg-02"])
        self.assertFalse(comparison["match"])
        self.assertEqual(comparison["first_mismatch"]["frame"], 7)
        self.assertEqual(comparison["first_mismatch"]["segment_id"], "seg-01")


if __name__ == "__main__":
    unittest.main()
