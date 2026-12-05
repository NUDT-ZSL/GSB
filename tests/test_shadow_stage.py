from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from shadow_stage.demo import DemoSession
from shadow_stage.engine import StageEngine
from shadow_stage.generator import canonical_json, generate_sample
from shadow_stage.level import parse_level
from shadow_stage.model import Mission, PathPoint
from shadow_stage.obstacles import ObstacleTimeline
from shadow_stage.runner import run_sample
from shadow_stage.smoothing import segment_collisions, smooth_path


def tiny_open_level(events=None, walls=None):
    width, height = 7, 4
    data = {
        "name": "tiny",
        "seed": 1,
        "width": width,
        "height": height,
        "walkable": ["." * width for _ in range(height)],
        "regions": ["0" * width for _ in range(height)],
        "walls": walls or [],
        "mechanisms": events or [],
        "tasks": [],
        "timeline_end": 20,
    }
    return parse_level(data)


class StageKernelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sample = generate_sample(20261206, "test_sample")
        cls.level = parse_level(cls.sample)
        cls.timeline = ObstacleTimeline.from_level(cls.level)

    def mission(self, task_id: str) -> Mission:
        return next(item for item in self.level.missions if item.task_id == task_id)

    def test_generator_is_byte_deterministic(self):
        left = canonical_json(generate_sample(20261206, "test_sample"))
        right = canonical_json(generate_sample(20261206, "test_sample"))
        self.assertEqual(left, right)
        decoded = json.loads(left)
        self.assertEqual(decoded["format"], "shadow-stage/v1")
        self.assertEqual(decoded["width"], 30)

    def test_two_level_index_has_static_flags_region_ids_and_neighbors(self):
        index = self.level.index
        border = index.fine_nodes[(0, 0)]
        interior = index.fine_nodes[(2, 7)]
        self.assertFalse(border.passable)
        self.assertIsInstance(border.region_id, int)
        self.assertTrue(interior.passable)
        self.assertEqual(interior.region_id, 0)
        self.assertGreaterEqual(len(interior.neighbors), 2)
        for region_id, node in index.region_nodes.items():
            self.assertEqual(node.region_id, region_id)
            self.assertTrue(node.passable)
            self.assertEqual(node.neighbors, tuple(sorted(node.neighbors)))

    def test_cross_region_mechanism_keeps_one_source_id(self):
        pieces = [
            piece
            for piece in self.timeline.pieces
            if piece.source_id == "M_GATE"
        ]
        self.assertEqual(len(pieces), 2)
        self.assertEqual({piece.region_id for piece in pieces}, {1, 2})
        self.assertEqual({piece.source_id for piece in pieces}, {"M_GATE"})
        gate_start, gate_end = self.sample["generator"]["gate_interval"]
        for piece in pieces:
            self.assertEqual(piece.interval.start, gate_start)
            self.assertEqual(piece.interval.end, gate_end)

    def test_dynamic_interval_queries_are_inclusive(self):
        actor_piece = next(
            piece for piece in self.timeline.pieces if piece.source_id == "A_STATION"
        )
        actor_start, actor_end = actor_piece.start, actor_piece.end
        cell = sorted(actor_piece.cells)[0]
        self.assertTrue(self.timeline.is_blocked(cell, actor_start))
        self.assertTrue(self.timeline.is_blocked(cell, actor_end))
        self.assertFalse(self.timeline.is_blocked(cell, actor_end + 1))

    def test_planned_path_avoids_time_active_obstacles(self):
        engine = StageEngine(self.level, self.timeline)
        result = engine.plan_mission(self.mission("T_GATE_DETOUR"))
        self.assertTrue(result.reachable)
        self.assertEqual(result.classification, "local_detour")
        self.assertNotEqual(result.region_sequence, (0, 1, 2, 3))
        for start, end in zip(result.points, result.points[1:]):
            self.assertEqual(
                segment_collisions(self.level, self.timeline, start, end),
                (),
            )
        attribution_sources = {item.source_id for item in result.attributions}
        self.assertIn("M_GATE", attribution_sources)

    def test_coarse_failure_skips_fine_search(self):
        data = {
            "name": "split",
            "seed": 2,
            "width": 6,
            "height": 3,
            "walkable": ["..##..", "..##..", "..##.."],
            "regions": ["001111", "001111", "001111"],
            "walls": [{"id": "W_SPLIT", "bbox": [2, 0, 3, 2]}],
            "tasks": [
                {
                    "id": "DISCONNECTED",
                    "start": [0, 1],
                    "goal": [5, 1],
                    "start_time": 0,
                }
            ],
        }
        level = parse_level(data)
        timeline = ObstacleTimeline.from_level(level)
        result = StageEngine(level, timeline).plan(
            (0, 1), (5, 1), 0, "DISCONNECTED"
        )
        self.assertEqual(result.status, "unreachable")
        self.assertEqual(result.classification, "path_fully_truncated")
        self.assertTrue(result.stats.coarse_failed)
        self.assertEqual(result.stats.fine_expansions, 0)
        self.assertEqual(result.attributions[0].source_id, "W_SPLIT")

    def test_target_wall_is_classified_and_attributed(self):
        result = StageEngine(self.level, self.timeline).plan_mission(
            self.mission("T_TARGET_WALL")
        )
        self.assertEqual(result.status, "unreachable")
        self.assertEqual(result.classification, "target_unwalkable")
        self.assertEqual(result.attributions[0].source_id, "W_TARGET_BLOCK")
        self.assertEqual(result.stats.fine_expansions, 0)

    def test_full_truncation_names_cross_region_pieces(self):
        result = StageEngine(self.level, self.timeline).plan_mission(
            self.mission("T_DOOR_CUTOFF")
        )
        self.assertEqual(result.status, "unreachable")
        self.assertEqual(result.classification, "path_fully_truncated")
        sources = {item.source_id for item in result.attributions}
        self.assertEqual(sources, {"M_DOOR"})
        self.assertGreaterEqual(
            len({item.region_id for item in result.attributions}), 2
        )

    def test_smoothing_respects_activation_time(self):
        blocked_early = tiny_open_level(
            events=[
                {
                    "id": "EARLY",
                    "bbox": [3, 0, 3, 0],
                    "blocked_intervals": [[1, 3]],
                }
            ]
        )
        timeline = ObstacleTimeline.from_level(blocked_early)
        path = (
            PathPoint(1, 0, 0, 0),
            PathPoint(1, 1, 1, 0),
            PathPoint(5, 1, 5, 0),
        )
        smoothed, _ = smooth_path(blocked_early, timeline, path)
        self.assertEqual(len(smoothed), 3)

        blocked_late = tiny_open_level(
            events=[
                {
                    "id": "LATE",
                    "bbox": [3, 0, 3, 0],
                    "blocked_intervals": [[4, 10]],
                }
            ]
        )
        late_timeline = ObstacleTimeline.from_level(blocked_late)
        smoothed_late, _ = smooth_path(blocked_late, late_timeline, path)
        self.assertEqual(len(smoothed_late), 2)
        self.assertEqual(smoothed_late[0].cell, (1, 0))
        self.assertEqual(smoothed_late[-1].cell, (5, 1))

    def test_gate_replan_only_replaces_affected_window(self):
        mission = self.mission("T_GATE_DETOUR")
        baseline_timeline = self.timeline.without_sources(mission.withhold_sources)
        engine = StageEngine(self.level, baseline_timeline)
        baseline = engine.plan_mission(mission)
        inserted = self.timeline.pieces_for_sources(mission.withhold_sources)
        replan = engine.replan(baseline, inserted)
        self.assertEqual(replan.status, "repaired")
        self.assertEqual(replan.classification, "local_detour")
        self.assertEqual(replan.diff.trigger_source_ids, ("M_GATE",))

        prefix = replan.diff.prefix_unchanged
        suffix = replan.diff.suffix_unchanged
        self.assertEqual(
            replan.path.points[:prefix],
            baseline.points[:prefix],
        )
        if suffix:
            self.assertEqual(
                tuple(point.cell for point in replan.path.points[-suffix:]),
                tuple(point.cell for point in baseline.points[-suffix:]),
            )
        self.assertEqual(
            replan.diff.removed_points,
            tuple(
                (point.x, point.y, point.time)
                for point in baseline.points[
                    replan.diff.affected_start : replan.diff.affected_end + 1
                ]
            ),
        )
        for start, end in zip(replan.path.points, replan.path.points[1:]):
            self.assertEqual(
                segment_collisions(self.level, self.timeline, start, end),
                (),
            )

    def test_actor_replan_uses_actor_source(self):
        mission = self.mission("T_ACTOR_DETOUR")
        baseline_timeline = self.timeline.without_sources(mission.withhold_sources)
        engine = StageEngine(self.level, baseline_timeline)
        baseline = engine.plan_mission(mission)
        inserted = self.timeline.pieces_for_sources(mission.withhold_sources)
        replan = engine.replan(baseline, inserted)
        self.assertEqual(replan.status, "repaired")
        self.assertEqual(replan.diff.trigger_source_ids, ("A_STATION",))
        self.assertIn("A_STATION", {item.source_id for item in replan.attributions})

    def test_replan_failure_is_attributed_to_trigger(self):
        mission = self.mission("T_DOOR_CUTOFF")
        baseline_timeline = self.timeline.without_sources(("M_DOOR",))
        engine = StageEngine(self.level, baseline_timeline)
        baseline = engine.plan_mission(mission)
        inserted = self.timeline.pieces_for_sources(("M_DOOR",))
        replan = engine.replan(baseline, inserted)
        self.assertEqual(replan.status, "failed")
        self.assertEqual(replan.classification, "path_fully_truncated")
        self.assertEqual(replan.diff.trigger_source_ids, ("M_DOOR",))
        self.assertEqual({item.source_id for item in replan.attributions}, {"M_DOOR"})

    def test_record_bytes_are_identical_for_repeated_runs(self):
        quick = dict(generate_sample(20261206, "quick_record"))
        quick["tasks"] = [
            task
            for task in quick["tasks"]
            if task["id"] in ("T_ACTOR_CLEAR", "T_TARGET_WALL")
        ]
        with tempfile.TemporaryDirectory() as directory:
            first = Path(directory) / "first.json"
            second = Path(directory) / "second.json"
            record_first = run_sample(quick, output_path=first)
            record_second = run_sample(quick, output_path=second)
            self.assertEqual(first.read_bytes(), second.read_bytes())
            self.assertEqual(canonical_json(record_first), canonical_json(record_second))

    def test_demo_time_advance_does_not_mutate_level(self):
        session = DemoSession(self.sample)
        old_level = session.level
        original_time = session.current_time
        session.advance_to(7)
        session.plan("T_GATE_DETOUR")
        self.assertIs(session.level, old_level)
        self.assertEqual(original_time, 0)
        other = generate_sample(20261207, "other")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "other.json"
            path.write_text(canonical_json(other), encoding="utf-8")
            session.load(path)
        self.assertNotEqual(session.level.name, old_level.name)
        self.assertEqual(session.current_time, 0)

    def test_per_region_split_preserves_piece_bbox_and_cells(self):
        gate_pieces = [
            piece
            for piece in self.timeline.pieces
            if piece.source_id == "M_GATE"
        ]
        self.assertEqual(
            {piece.region_id for piece in gate_pieces},
            {self.level.region_map[cell] for piece in gate_pieces for cell in piece.cells},
        )
        for piece in gate_pieces:
            self.assertTrue(all(cell in piece.bbox.cells() for cell in piece.cells))
            self.assertTrue(all(self.level.region_map[cell] == piece.region_id for cell in piece.cells))


if __name__ == "__main__":
    unittest.main()

