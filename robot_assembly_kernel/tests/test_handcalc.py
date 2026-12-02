"""手算边界样本：端点包含、边界差值、残差数值、E_REPLAY、空洞策略。

所有期望值均按规格手工推导（步长 10°/tick，窗口 0..4），不依赖内核输出。
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from robot_kernel.engine import run_kernel  # noqa: E402
from scenario_builder import cmd, hand_level, loss_event, snap, write_scenario  # noqa: E402


def build_hand_scenario(directory: Path) -> dict:
    level = hand_level()
    commands = [
        cmd("hand_res", 1, 0, {"j1": 100.0}),
        cmd("hand_wait", 1, 0, {"j1": 100.0}),
        cmd("hand_down", 1, 0, {"j1": 100.0}),
    ]
    network = [
        loss_event("hand_wait", 1, 2, "loss-hand_wait-1"),
        loss_event("hand_down", 1, 3, "loss-hand_down-1"),
    ]
    snapshots = [
        snap("hand_res", 1, {"j1": 15.0, "j2": 0.0}),
        snap("hand_res", 3, {"j1": 35.0, "j2": 0.0}),
        snap("hand_edge", 4, {"j1": 98.0, "j2": 1.0}),
        snap("hand_fail", 4, {"j1": 102.5, "j2": -1.5}),
        snap("hand_wait", 0, {"j1": 10.0, "j2": 0.0}),
        snap("hand_wait", 4, {"j1": 50.0, "j2": 0.0}),
        snap("hand_down", 0, {"j1": 10.0, "j2": 0.0}),
        snap("hand_down", 4, {"j1": 20.0, "j2": 0.0}),
    ]
    write_scenario(directory, level=level, commands=commands,
                   network=network, snapshots=snapshots)
    return run_kernel(directory)


class HandCalculationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory()
        cls.directory = Path(cls.temp.name) / "hand"
        cls.result = build_hand_scenario(cls.directory)
        cls.students = {s["student_id"]: s for s in cls.result["students"]}

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp.cleanup()

    def test_no_rejections_in_clean_fixture(self) -> None:
        self.assertEqual(self.result["rejections"], [])

    def test_closed_interval_endpoints_are_included(self) -> None:
        edge = self.students["hand_edge"]["completion"]
        self.assertTrue(edge["completed"])
        self.assertIsNone(edge["first_failing_joint"])
        self.assertEqual(edge["basis"]["snapshot_id"], "snap-hand_edge-4")
        evidence = {item["joint_id"]: item for item in edge["joint_evidence"]}
        # j1 角度 98 恰为下端点 100-2；j2 角度 1 恰为上端点 0+1。
        self.assertTrue(evidence["j1"]["inside"])
        self.assertTrue(evidence["j2"]["inside"])
        self.assertEqual(evidence["j1"]["side"], "inside")
        self.assertEqual(evidence["j2"]["side"], "inside")
        self.assertEqual(evidence["j1"]["boundary_delta_deg"], 0.0)

    def test_first_failing_joint_boundary_delta(self) -> None:
        fail = self.students["hand_fail"]["completion"]
        self.assertFalse(fail["completed"])
        first = fail["first_failing_joint"]
        self.assertIsNotNone(first)
        self.assertEqual(first["joint_id"], "j1")  # 关节固定顺序，j1 先于 j2
        self.assertEqual(first["angle_deg"], 102.5)
        self.assertEqual((first["lower_deg"], first["upper_deg"]), (98.0, 102.0))
        self.assertEqual(first["side"], "above_upper")
        self.assertEqual(first["boundary_delta_deg"], 0.5)
        self.assertEqual(first["outside_distance_deg"], 0.5)

    def test_judgment_uses_authority_not_prediction(self) -> None:
        # hand_res 预测在 tick3 为 40、tick4 为 50，但判定基准是权威 tick3=35。
        student = self.students["hand_res"]
        completion = student["completion"]
        self.assertEqual(completion["basis"]["tick"], 3)
        self.assertEqual(completion["basis"]["angles"]["j1"], 35.0)
        self.assertFalse(completion["completed"])
        first = completion["first_failing_joint"]
        self.assertEqual(first["joint_id"], "j1")
        self.assertEqual(first["boundary_delta_deg"], 35.0 - 98.0)
        self.assertEqual(first["outside_distance_deg"], 63.0)

    def test_residual_series_hand_values(self) -> None:
        residuals = self.students["hand_res"]["residuals"]
        by_tick = {entry["tick"]: entry for entry in residuals["series"]}
        self.assertEqual(set(by_tick), {1, 3})  # 只统计有权威对照的时刻
        # 预测 P: tick1=20, tick3=40；权威 A: 15, 35；残差恒为 +5。
        self.assertEqual(by_tick[1]["residuals"]["j1"], 5.0)
        self.assertEqual(by_tick[3]["residuals"]["j1"], 5.0)
        self.assertEqual(by_tick[1]["max_abs_residual_deg"], 5.0)
        self.assertEqual(residuals["max_residual"],
                         {"tick": 1, "joint": "j1", "value_deg": 5.0})
        periods = residuals["exceed_periods"]
        self.assertEqual(len(periods), 1)
        period = periods[0]
        self.assertEqual(
            (period["start_tick"], period["end_tick"], period["confirmation_ticks"]),
            (1, 3, [1, 3]),
        )
        self.assertEqual(period["peak_tick"], 1)  # 并列时取首个对照时刻
        self.assertEqual(period["peak_joint"], "j1")
        self.assertEqual(period["peak_value_deg"], 5.0)

    def test_consistency_and_ereplay_hand_case(self) -> None:
        consistency = self.students["hand_res"]["consistency"]
        self.assertFalse(consistency["all_consistent"])
        first = consistency["first_inconsistency"]
        self.assertEqual(first["tick"], 1)
        self.assertEqual(first["field"], "angles.j1")
        self.assertEqual(first["replay_angle_deg"], 20.0)
        self.assertEqual(first["authoritative_angle_deg"], 15.0)
        self.assertEqual(first["abs_delta_deg"], 5.0)
        self.assertEqual(consistency["worst"], {"tick": 1, "joint": "j1", "delta_deg": 5.0})
        errors = self.students["hand_res"]["replay_errors"]
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0]["code"], "E_REPLAY")
        self.assertEqual(errors[0]["worst"]["delta_deg"], 5.0)

    def test_short_hole_waits_and_marks(self) -> None:
        student = self.students["hand_wait"]
        angles = [snap["angles"]["j1"] for snap in student["prediction_trajectory"]]
        # P: t0=10；洞 [1,2] 长度 2 <= 阈值 2 -> 冻结；t3=20；t4=30。
        self.assertEqual(angles, [10.0, 10.0, 10.0, 20.0, 30.0])
        modes = [snap["mode"] for snap in student["prediction_trajectory"]]
        self.assertEqual(modes,
                         ["normal", "gap_wait", "gap_wait", "normal", "normal"])
        hole = student["holes"][0]
        self.assertEqual((hole["start_tick"], hole["end_tick"], hole["length_ticks"]),
                         (1, 2, 2))
        self.assertEqual(hole["disposition"], "waiting")
        self.assertIsNone(hole["fill_source"])
        self.assertFalse(hole["adjacent_gate"]["checked"])
        # 残差必须来自预测轨迹（t4 P=30 vs 权威 50，残差 -20），而非重演 R4=50。
        by_tick = {entry["tick"]: entry for entry in student["residuals"]["series"]}
        self.assertEqual(by_tick[4]["residuals"]["j1"], -20.0)
        self.assertEqual(student["residuals"]["exceed_periods"][0]["peak_value_deg"], 20.0)

    def test_long_hole_fill_gate_downgrades_to_wait(self) -> None:
        student = self.students["hand_down"]
        angles = [snap["angles"]["j1"] for snap in student["prediction_trajectory"]]
        # 候选补齐每 tick 步进 10，但残差上限 4 -> 整段降级冻结在 t0 状态 10。
        self.assertEqual(angles, [10.0, 10.0, 10.0, 10.0, 20.0])
        modes = [snap["mode"] for snap in student["prediction_trajectory"]]
        self.assertEqual(modes,
                         ["normal", "gap_downgraded_wait", "gap_downgraded_wait",
                          "gap_downgraded_wait", "normal"])
        hole = student["holes"][0]
        self.assertEqual(hole["disposition"], "downgraded_wait")
        gate = hole["adjacent_gate"]
        self.assertTrue(gate["checked"])
        self.assertFalse(gate["passed"])
        self.assertEqual(gate["max_adjacent_delta_deg"], 10.0)
        self.assertEqual(gate["limit_deg"], 4.0)

    def test_replay_uses_all_legal_inputs_ignoring_hole_policy(self) -> None:
        # hand_wait 的重演轨迹不受等待策略影响：全量指令固定步长推进。
        replay = {snap["tick"]: snap["angles"]["j1"]
                  for snap in self.students["hand_wait"]["replay_trajectory"]}
        self.assertEqual([replay[t] for t in range(5)],
                         [10.0, 20.0, 30.0, 40.0, 50.0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
