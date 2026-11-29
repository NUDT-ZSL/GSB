from __future__ import annotations

import unittest

from camp_teaching.evaluation import evaluate_project
from camp_teaching.sample import generate_project
from camp_teaching.timeline import build_timeline
from camp_teaching.validation import validate_project


class TimelineTests(unittest.TestCase):
    def test_seeded_project_frames_and_budget(self) -> None:
        project = generate_project()
        validate_project(project)
        timeline = build_timeline(project)
        expected = [
            (1, 0, 72, 72, "over_budget", 12, 0),
            (2, 72, 156, 84, "surplus", 0, 6),
            (3, 156, 216, 60, "on_budget", 0, 0),
            (4, 216, 312, 96, "over_budget", 6, 0),
            (5, 312, 366, 54, "surplus", 0, 12),
        ]
        actual = [
            (
                item["step_id"],
                item["start_frame"],
                item["end_frame"],
                item["frame_count"],
                item["budget_status"],
                item["over_budget_frames"],
                item["surplus_frames"],
            )
            for item in timeline["steps"]
        ]
        self.assertEqual(actual, expected)
        self.assertEqual(timeline["steps"][-1]["end_frame"], 366)

    def test_duration_weights_are_supported(self) -> None:
        project = generate_project()
        for step, weight in zip(project["steps"], [1, 2, 1, 2, 1]):
            step.pop("duration_seconds", None)
            step["duration_weight"] = weight
        project["action_range"]["end_seconds"] = 12.0
        validate_project(project)
        timeline = build_timeline(project)
        self.assertEqual(
            [step["frame_count"] for step in timeline["steps"]],
            [51, 103, 52, 103, 51],
        )

    def test_evaluation_exposes_timeline(self) -> None:
        result = evaluate_project(generate_project())
        self.assertEqual(len(result["timeline"]["steps"]), 5)
        self.assertEqual(result["summary"]["pair_count"], 15)


if __name__ == "__main__":
    unittest.main()
