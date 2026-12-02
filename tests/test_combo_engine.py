from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from combo_engine import (  # noqa: E402
    CAUSE_EARLY,
    CAUSE_LATE,
    CAUSE_UNCANCELABLE,
    Scenario,
    adjudicate,
)
from generate_sample import generate  # noqa: E402
from incremental_engine import incremental_recompute  # noqa: E402


def rules(buffer_frames: int = 2) -> dict:
    return {
        "buffer_frames": buffer_frames,
        "moves": [
            {
                "id": "A",
                "startup_frames": 4,
                "hit_window": {"start": 5, "end": 7},
                "cancel_window": {"start": 6, "end": 10},
                "recovery_frames": 8,
                "transitions": ["B"],
                "buffer_frames": buffer_frames,
            },
            {
                "id": "B",
                "startup_frames": 4,
                "hit_window": {"start": 5, "end": 7},
                "cancel_window": {"start": 6, "end": 10},
                "recovery_frames": 8,
                "transitions": [],
                "buffer_frames": buffer_frames,
            },
        ],
    }


def scenario(inputs, *, buffer_frames=2, order=("A",), student="S"):
    payload = {
        "seed": 7,
        "players": [
            {"student_id": student, "start_frame": 1, "move_order": list(order)}
        ],
        "inputs": [
            {
                "input_index": index,
                "student_id": student,
                "frame": frame,
                "move_key": key,
                **({"expected": expected} if expected else {}),
            }
            for index, (frame, key, expected) in enumerate(inputs)
        ],
    }
    return Scenario.from_dict(rules(buffer_frames), payload)


class WindowTests(unittest.TestCase):
    def test_direct_hit_is_closed_interval_and_duplicate_is_inert(self):
        s = scenario(
            [
                (5, "A", {"result": "hit"}),
                (5, "A", {"result": "duplicate"}),
                (9, "A", {"result": "hit_via_buffer"}),
            ]
        )
        result = adjudicate(s)
        self.assertEqual([item["result"] for item in result["input_results"]], [
            "hit",
            "duplicate",
            "hit_via_buffer",
        ])
        self.assertEqual(result["summary"]["direct_hit_count"], 1)
        self.assertEqual(result["summary"]["duplicate_count"], 1)
        self.assertTrue(result["summary"]["truth_match"])
        frame5 = next(
            row
            for row in result["state_transition_table"]
            if row["frame"] == 5
        )
        self.assertTrue(frame5["in_hit_window"])
        self.assertEqual(frame5["state"], "active")

    def test_early_input_releases_at_hit_start_or_expires(self):
        s = scenario(
            [
                (2, "A", {"result": "expired", "cause": CAUSE_EARLY}),
                (3, "A", {"result": "hit_via_buffer", "release_frame": 5}),
                (5, "A", {"result": "hit"}),
            ]
        )
        result = adjudicate(s)
        by_index = {item["input_index"]: item for item in result["input_results"]}
        self.assertEqual(by_index[0]["result"], "expired")
        self.assertEqual(by_index[0]["cause"], CAUSE_EARLY)
        self.assertEqual(by_index[0]["expired_frame"], 4)
        self.assertEqual(by_index[1]["result"], "hit_via_buffer")
        self.assertEqual(by_index[1]["release_frame"], 5)
        events = [
            event
            for event in result["buffer_events"]
            if event["input_index"] == 0
        ]
        self.assertEqual([event["event"] for event in events], ["enqueue", "expire"])
        self.assertEqual(events[0]["queue_length"], 1)
        self.assertEqual(events[1]["queue_length"], 1)

    def test_late_at_buffer_edge_is_released_but_beyond_is_expired(self):
        s = scenario(
            [
                (9, "A", {"result": "hit_via_buffer", "release_frame": 9}),
                (10, "A", {"result": "expired", "cause": CAUSE_LATE}),
            ]
        )
        result = adjudicate(s)
        by_index = {item["input_index"]: item for item in result["input_results"]}
        self.assertEqual(by_index[0]["result"], "hit_via_buffer")
        self.assertEqual(by_index[0]["release_frame"], 9)
        self.assertEqual(by_index[1]["result"], "expired")
        self.assertEqual(by_index[1]["cause"], CAUSE_LATE)
        late = next(
            item for item in result["attributions"] if item["input_index"] == 1
        )
        self.assertEqual(late["boundary_frame"], 7)
        self.assertEqual(late["offset_frames"], 3)
        self.assertEqual(late["direction"], "提前")


class TransitionTests(unittest.TestCase):
    def test_cancel_transition_truncates_old_recovery_without_backfill(self):
        s = scenario(
            [
                (5, "A", {"result": "hit"}),
                (4, "B", {"result": "uncancelable", "cause": CAUSE_UNCANCELABLE}),
                (9, "B", {"result": "transition"}),
                (9, "B", {"result": "duplicate"}),
            ],
            order=("A", "B"),
        )
        result = adjudicate(s)
        by_index = {item["input_index"]: item for item in result["input_results"]}
        self.assertEqual(by_index[1]["result"], "uncancelable")
        self.assertEqual(by_index[2]["result"], "transition")
        self.assertEqual(by_index[3]["result"], "duplicate")
        transition = result["transitions"][0]
        self.assertEqual(transition["frame"], 9)
        self.assertEqual(transition["old_recovery_settled_frames"], 1)
        self.assertEqual(transition["old_recovery_remaining_frames"], 7)
        self.assertFalse(transition["old_recovery_backfilled"])
        run_a = next(item for item in result["run_plan"] if item["move_id"] == "A")
        self.assertEqual(run_a["end_kind"], "transition")
        self.assertEqual(run_a["end_frame"], 8)
        self.assertFalse(
            any(
                row["move_id"] == "A" and row["frame"] > 8
                for row in result["state_transition_table"]
            )
        )
        run_b = next(item for item in result["run_plan"] if item["move_id"] == "B")
        self.assertEqual(run_b["start_frame"], 9)
        self.assertEqual(run_b["recovery_settled_frames"], 8)

    def test_attribution_hints_use_true_window_boundaries(self):
        s = scenario(
            [
                (4, "B", {"result": "uncancelable", "cause": CAUSE_UNCANCELABLE}),
                (11, "B", {"result": "uncancelable", "cause": CAUSE_UNCANCELABLE}),
            ],
            order=("A", "B"),
        )
        result = adjudicate(s)
        hints = result["correction_hints"]
        self.assertEqual(len(hints), 1)
        hint = hints[0]
        self.assertEqual(hint["occurrence_count"], 2)
        before, after = hint["cases"]
        self.assertEqual(before["boundary_frame"], 6)
        self.assertEqual(before["offset_frames"], 2)
        self.assertEqual(before["direction"], "延后")
        self.assertEqual(after["boundary_frame"], 10)
        self.assertEqual(after["offset_frames"], 1)
        self.assertEqual(after["direction"], "提前")


class DeterminismAndIncrementalTests(unittest.TestCase):
    def test_generator_and_engine_replay_are_identical(self):
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            paths_a = generate(42, first)
            paths_b = generate(42, second)
            for key in ("moves", "inputs", "joint_angles"):
                self.assertEqual(paths_a[key].read_bytes(), paths_b[key].read_bytes())
            first_result = adjudicate(
                Scenario.from_files(paths_a["moves"], paths_a["inputs"])
            )
            second_result = adjudicate(
                Scenario.from_files(paths_b["moves"], paths_b["inputs"])
            )
            self.assertEqual(
                json.dumps(first_result, ensure_ascii=False, sort_keys=True),
                json.dumps(second_result, ensure_ascii=False, sort_keys=True),
            )
            self.assertTrue(first_result["summary"]["truth_match"])

    def test_buffer_change_recomputes_only_affected_move_and_matches_full(self):
        s = scenario(
            [
                (3, "A", None),
                (5, "A", None),
                (9, "B", None),
            ],
            buffer_frames=3,
            order=("A", "B"),
        )
        baseline = adjudicate(s)
        out = incremental_recompute(s, "A", {"buffer_frames": 1}, baseline)
        report = out["report"]
        self.assertTrue(report["matches_full"])
        self.assertEqual(report["affected_move_ids"], ["A"])
        self.assertTrue(report["scope_limited"])
        self.assertLess(report["recomputed_state_rows"], report["full_state_rows"])
        self.assertEqual(
            out["incremental"]["state_transition_table"],
            out["full_mutated"]["state_transition_table"],
        )

    def test_hit_window_end_change_includes_downstream_dependency(self):
        s = scenario(
            [
                (5, "A", None),
                (9, "B", None),
            ],
            order=("A", "B"),
        )
        baseline = adjudicate(s)
        out = incremental_recompute(
            s, "A", {"hit_window": {"start": 5, "end": 8}}, baseline
        )
        report = out["report"]
        self.assertTrue(report["matches_full"])
        self.assertIn("B", report["affected_move_ids"])


if __name__ == "__main__":
    unittest.main()

