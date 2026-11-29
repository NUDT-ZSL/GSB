from __future__ import annotations

import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from signguide.analysis import analyze_project
from signguide.incremental import (
    apply_local_edit,
    compare_runs,
    dependency_closure,
    incremental_update,
)
from signguide.quaternion import normalize, slerp
from signguide.reference import compare_with_production
from signguide.sample import generate_project
from signguide.skeleton import evaluate_pose
from signguide.storage import ProjectStore, StaleSnapshotError
from signguide.timeline import build_timeline


class SignGuideTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.project = generate_project(version=1)
        cls.timeline = build_timeline(cls.project)
        cls.result = analyze_project(cls.project)

    def test_timeline_is_contiguous_and_transitions_are_owned(self) -> None:
        timeline = self.timeline
        self.assertTrue(timeline["integrity"]["contiguous"])
        self.assertEqual(timeline["integrity"]["uncovered_frames"], [])
        self.assertEqual(timeline["integrity"]["overlap_frames"], [])
        cursor = 0
        for index, sentence in enumerate(timeline["sentences"]):
            self.assertEqual(sentence["body_range"][0], cursor)
            cursor = sentence["body_range"][1] + 1
            if sentence["transition_range"] is not None:
                self.assertEqual(sentence["transition_range"][0], cursor)
                self.assertEqual(sentence["transition_owner"], sentence["sentence_id"])
                cursor = sentence["transition_range"][1] + 1
            elif index != len(timeline["sentences"]) - 1:
                self.fail("non-final sentence must own a transition or declare zero frames")
        self.assertEqual(cursor, timeline["frame_count"])
        self.assertTrue(all(segment["kind"] != "unassigned" for segment in timeline["frame_segments"]))

    def test_sentence_budget_uses_translation_and_rhythm_weight(self) -> None:
        for sentence in self.timeline["sentences"]:
            self.assertGreater(sentence["duration_frames"], 0)
            self.assertGreater(sentence["char_count"], 0)
            self.assertGreater(sentence["time_budget_seconds"], 0)
            self.assertAlmostEqual(
                sentence["time_budget_seconds"],
                sentence["char_count"] / self.project["timing"]["chars_per_second"]
                * sentence["rhythm_weight"],
                places=8,
            )

    def test_subtitle_and_hotspot_ranges_stay_inside_anchors(self) -> None:
        sentence_map = {
            sentence["sentence_id"]: sentence for sentence in self.timeline["sentences"]
        }
        for event in self.timeline["subtitle_events"] + self.timeline["hotspot_events"]:
            sentence = sentence_map[event["sentence_id"]]
            body_start, body_end = sentence["body_range"]
            for start, end in event["ranges"]:
                self.assertGreaterEqual(start, body_start)
                self.assertLessEqual(end, body_end)
                self.assertLessEqual(start, end)

    def test_declared_hotspot_priority_wins_each_contested_frame(self) -> None:
        self.assertEqual(self.project["race_policy"]["winner"], "hotspot")
        subtitle_frames = {
            frame
            for event in self.timeline["subtitle_events"]
            for start, end in event["ranges"]
            for frame in range(start, end + 1)
        }
        hotspot_frames = {
            frame
            for event in self.timeline["hotspot_events"]
            for start, end in event["ranges"]
            for frame in range(start, end + 1)
        }
        self.assertFalse(subtitle_frames & hotspot_frames)
        self.assertGreaterEqual(len(self.timeline["race_decisions"]), 1)
        for decision in self.timeline["race_decisions"]:
            self.assertEqual(decision["winner"], "hotspot")
            self.assertTrue(decision["contested_frames"])

    def test_quaternion_slerp_is_shortest_arc_and_unit_length(self) -> None:
        quarter = normalize(slerp([1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0], 0.5))
        self.assertAlmostEqual(float(quarter[0]), 2 ** -0.5, places=12)
        self.assertAlmostEqual(float(quarter[1]), 2 ** -0.5, places=12)
        long_way = normalize(slerp(
            [1.0, 0.0, 0.0, 0.0],
            [-(2 ** -0.5), 0.0, 2 ** -0.5, 0.0],
            0.5,
        ))
        self.assertGreaterEqual(float(long_way[0]), 0.0)
        self.assertAlmostEqual(float((long_way ** 2).sum()), 1.0, places=12)

    def test_forward_kinematics_matches_independent_reference(self) -> None:
        comparison = compare_with_production(self.project, self.result["frames"])
        self.assertTrue(comparison["match"], comparison["first_mismatch"])
        self.assertLess(comparison["max_rotation_error"], 1e-10)
        self.assertLess(comparison["max_world_rotation_error"], 1e-10)
        self.assertLess(comparison["max_hand_position_error"], 1e-10)
        for frame in self.result["frames"]:
            self.assertLess(frame["max_rotation_norm_error"], 1e-12)

    def test_reach_report_distinguishes_root_and_single_joint_causes(self) -> None:
        violations = [
            record for frame in self.result["frames"] for record in frame["reach_violations"]
        ]
        causes = {record["cause"] for record in violations}
        self.assertEqual(causes, {"root_displacement", "single_joint"})
        for record in violations:
            self.assertGreater(record["excess"], 0)
            if record["cause"] == "single_joint":
                self.assertIn(record["joint"], record["affected_joints"])
            else:
                self.assertEqual(record["joint"], self.project["skeleton"]["root"])
                self.assertEqual(len(record["affected_joints"]), 2)

    def test_collisions_are_ranked_and_primary_is_deepest(self) -> None:
        multi_collision_frames = 0
        for frame in self.result["frames"]:
            records = frame["collisions"]
            depths = [record["depth"] for record in records]
            self.assertEqual(depths, sorted(depths, reverse=True))
            if records:
                self.assertEqual(records[0]["rank"], 1)
                self.assertTrue(records[0]["primary"])
                self.assertEqual(records[0]["depth"], max(depths))
            if len(records) > 1:
                multi_collision_frames += 1
        self.assertGreater(multi_collision_frames, 0)

    def test_sentence_incremental_update_reuses_unaffected_frames(self) -> None:
        edit = {
            "target": "sentence",
            "id": "S3",
            "changes": {
                "translation": "展板标明无障碍设施分布图。",
                "subtitle_text": "展板标明无障碍设施分布图。",
            },
        }
        edited_project = apply_local_edit(self.project, edit)
        closure = dependency_closure(self.project, edited_project, edit)
        reusable = lambda frame: frame not in closure["affected_frames"]
        with patch("signguide.analysis.evaluate_pose", wraps=evaluate_pose) as fk:
            incremental = analyze_project(edited_project, self.result["frames"], reusable)
        self.assertEqual(fk.call_count, closure["affected_frame_count"])
        self.assertEqual(
            fk.call_count,
            incremental["summary"]["recomputed_frame_count"],
        )
        update = incremental_update(self.project, self.result, edit)
        self.assertTrue(update["comparison"]["match"])
        self.assertIsNone(update["comparison"]["first_divergence_frame"])
        summary = update["incremental"]["summary"]
        self.assertGreater(summary["reused_frame_count"], 0)
        self.assertLess(summary["recomputed_frame_count"], summary["frame_count"])
        self.assertEqual(update["closure"]["changed_sentences"], ["S3"])

    def test_hotspot_incremental_update_recomputes_only_dependency_closure(self) -> None:
        edit = {
            "target": "hotspot",
            "id": "H2",
            "changes": {"anchor": [0.62, 0.92]},
        }
        update = incremental_update(self.project, self.result, edit)
        self.assertTrue(update["comparison"]["match"])
        self.assertEqual(update["closure"]["affected_hotspots"], ["H2"])
        body = next(
            sentence["body_range"]
            for sentence in self.timeline["sentences"]
            if sentence["sentence_id"] == "S2"
        )
        self.assertEqual(update["closure"]["affected_frame_intervals"], [body])

    def test_duration_edit_expands_closure_to_renumbered_suffix(self) -> None:
        edit = {
            "target": "sentence",
            "id": "S3",
            "changes": {"rhythm_weight": 1.35},
        }
        update = incremental_update(self.project, self.result, edit)
        affected = update["closure"]["affected_frame_intervals"][0]
        old_body_start = next(
            sentence["body_range"][0]
            for sentence in self.timeline["sentences"]
            if sentence["sentence_id"] == "S3"
        )
        self.assertEqual(affected[0], old_body_start)
        self.assertEqual(affected[1], update["incremental"]["timeline"]["frame_count"] - 1)
        self.assertTrue(update["comparison"]["match"])

    def test_comparison_reports_first_divergence_frame_and_fields(self) -> None:
        left = copy.deepcopy(self.result)
        right = copy.deepcopy(self.result)
        right["frames"][10]["hands"]["left"][0] += 0.25
        right["frames"][10]["subtitle"] = {
            "event_id": None,
            "active": False,
        }
        comparison = compare_runs(left, right)
        self.assertFalse(comparison["match"])
        self.assertEqual(comparison["first_divergence_frame"], 10)
        self.assertIn("hands.left", comparison["first_divergence_fields"])
        self.assertIn("subtitle", comparison["first_divergence_fields"])

    def test_comparison_detects_timeline_range_divergence(self) -> None:
        left = copy.deepcopy(self.result)
        right = copy.deepcopy(self.result)
        right["timeline"]["subtitle_events"][0]["ranges"] = [[1, 2]]
        comparison = compare_runs(left, right)
        self.assertFalse(comparison["match"])
        self.assertEqual(comparison["first_divergence_frame"], 1)
        self.assertEqual(
            comparison["first_divergence_fields"],
            ["subtitle_ranges.SUB-S1"],
        )

    def test_sqlite_versions_and_stale_snapshot_guard(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            database = Path(temporary) / "guide.sqlite3"
            store = ProjectStore(database)
            store.commit_project(self.project, expected_base_version=None)
            store.commit_snapshot(self.project, self.result["frames"])
            self.assertEqual(store.current_version(), 1)
            self.assertEqual(len(store.load_snapshot(1)), len(self.result["frames"]))

            project_v2 = apply_local_edit(
                self.project,
                {
                    "target": "hotspot",
                    "id": "H2",
                    "changes": {"anchor": [0.63, 0.92]},
                },
            )
            result_v2 = analyze_project(project_v2)
            store.commit_project(project_v2, expected_base_version=1)
            store.commit_snapshot(project_v2, result_v2["frames"], expected_base_version=1)
            self.assertEqual(store.load_project()["version"], 2)
            self.assertEqual(len(store.load_snapshot(2)), len(result_v2["frames"]))
            with self.assertRaises(StaleSnapshotError):
                store.load_snapshot(1)


if __name__ == "__main__":
    unittest.main()

