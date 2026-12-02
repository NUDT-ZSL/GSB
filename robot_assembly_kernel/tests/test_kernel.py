"""内核端到端、确定性、装载校验与快照缓存测试。"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import verify_reference  # noqa: E402
from robot_kernel.cli import run as cli_run  # noqa: E402
from robot_kernel.engine import run_kernel  # noqa: E402
from robot_kernel.generator import generate_scenario  # noqa: E402
from robot_kernel.gaps import build_holes  # noqa: E402
from robot_kernel.io_utils import canonical_json_text  # noqa: E402
from robot_kernel.loader import load_scenario, validate_commands  # noqa: E402
from robot_kernel.predictor import predict_student  # noqa: E402
from robot_kernel.rollback import build_rollback_ledger  # noqa: E402
from scenario_builder import cmd, snap, write_scenario  # noqa: E402

SAMPLE_SEED = 20261203


class SampleEndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory()
        cls.input_dir = Path(cls.temp.name) / "sample"
        generate_scenario(seed=SAMPLE_SEED, out_dir=cls.input_dir)
        cls.result = run_kernel(cls.input_dir)
        cls.students = {s["student_id"]: s for s in cls.result["students"]}

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp.cleanup()

    def test_independent_reference_matches_every_tick(self) -> None:
        errors = verify_reference.verify(self.input_dir, self.result)
        self.assertEqual(errors, [], msg="\n".join(errors))

    def test_four_rejection_codes_present_and_grouped(self) -> None:
        counts = self.result["summary"]["rejection_counts"]
        self.assertEqual(
            counts,
            {"E_DUP": 1, "E_ORDER": 1, "E_TICK": 1, "E_ANGLE": 1},
        )
        by_code = self.result["rejected_commands_by_code"]
        self.assertEqual(list(by_code), ["E_DUP", "E_ORDER", "E_TICK", "E_ANGLE"])
        for code, entries in by_code.items():
            self.assertEqual(len(entries), 1, msg=code)
            self.assertEqual(entries[0]["student_id"], "stu_f")
            self.assertTrue(entries[0]["first_conflict_command"]["student_id"])

    def test_rejected_commands_do_not_reach_prediction(self) -> None:
        accepted = self.students["stu_f"]["accepted_commands"]
        ticks_seqs = {(c["tick"], c["seq"]) for c in accepted}
        # E_DUP: 重复的 seq=2 @ tick11；E_ORDER: seq=4 @ tick31；
        # E_TICK: tick999；E_ANGLE: base=200。
        self.assertNotIn((11, 2), ticks_seqs)
        self.assertNotIn((31, 4), ticks_seqs)
        self.assertTrue(all(c["tick"] != 999 for c in accepted))
        self.assertTrue(all(c["targets"].get("base", 0.0) <= 180.0 for c in accepted))
        self.assertEqual([c["seq"] for c in accepted], [1, 2, 3, 5, 6])

    def test_completion_outcomes_and_boundary_evidence(self) -> None:
        self.assertTrue(self.students["stu_a"]["completion"]["completed"])
        self.assertTrue(self.students["stu_b"]["completion"]["completed"])
        self.assertTrue(self.students["stu_c"]["completion"]["completed"])
        self.assertTrue(self.students["stu_d"]["completion"]["completed"])
        self.assertTrue(self.students["stu_f"]["completion"]["completed"])

        eve = self.students["stu_e"]["completion"]
        self.assertFalse(eve["completed"])
        first = eve["first_failing_joint"]
        self.assertEqual(first["joint_id"], "base")
        self.assertEqual(first["angle_deg"], 100.0)
        self.assertEqual(first["boundary_delta_deg"], -16.0)
        self.assertEqual(first["outside_distance_deg"], 16.0)

        # stu_a 权威末态正好踩在三个容忍端点上，闭区间包含 -> 仍完成。
        stu_a = self.students["stu_a"]["completion"]
        evidence = {item["joint_id"]: item for item in stu_a["joint_evidence"]}
        self.assertEqual(evidence["base"]["angle_deg"], 116.0)   # 下端点
        self.assertTrue(evidence["base"]["inside"])
        self.assertEqual(evidence["elbow"]["angle_deg"], 102.5)  # 上端点
        self.assertTrue(evidence["elbow"]["inside"])
        self.assertEqual(evidence["wrist"]["angle_deg"], 42.0)   # 上端点
        self.assertTrue(evidence["wrist"]["inside"])

    def test_stu_b_ereplay_divergence_captured(self) -> None:
        stu_b = self.students["stu_b"]
        consistency = stu_b["consistency"]
        self.assertFalse(consistency["all_consistent"])
        first = consistency["first_inconsistency"]
        self.assertEqual((first["tick"], first["field"], first["abs_delta_deg"]),
                         (16, "angles.base", 40.0))
        self.assertEqual(consistency["worst"],
                         {"tick": 16, "joint": "base", "delta_deg": 40.0})
        self.assertEqual(self.result["summary"]["replay_error_student_count"], 1)
        self.assertEqual(self.result["replay_errors"][0]["code"], "E_REPLAY")
        # 高延迟快照 arr-stu_b-1（c=8, arrival=17）的回滚段覆盖 tick16 对照点。
        failed_ledger = [entry for entry in stu_b["rollback_ledger"] if entry["e_replay"]]
        self.assertTrue(any(
            entry["event_id"] == "arr-stu_b-1"
            and entry["segment_max_delta_deg"] == 40.0
            and entry["segment_max_joint"] == "base"
            and entry["earlier_snapshots_preserved"] is True
            for entry in failed_ledger
        ))

    def test_residual_exceed_periods(self) -> None:
        for sid in ("stu_a", "stu_d"):
            periods = self.students[sid]["residuals"]["exceed_periods"]
            self.assertEqual(len(periods), 1)
            self.assertEqual(periods[0]["start_tick"], 8)
            self.assertEqual(periods[0]["peak_value_deg"], 24.0)
        self.assertEqual(self.result["summary"]["residual_exceed_student_count"], 2)

    def test_engine_result_byte_deterministic(self) -> None:
        again = run_kernel(self.input_dir)
        self.assertEqual(
            canonical_json_text(self.result), canonical_json_text(again)
        )

    def test_cli_runs_are_byte_identical(self) -> None:
        out1 = Path(self.temp.name) / "cli_result_1.json"
        out2 = Path(self.temp.name) / "cli_result_2.json"
        rc1 = cli_run(["--input", str(self.input_dir), "--output", str(out1),
                       "--no-report"])
        rc2 = cli_run(["--input", str(self.input_dir), "--output", str(out2),
                       "--no-report"])
        self.assertEqual((rc1, rc2), (0, 0))
        self.assertEqual(out1.read_bytes(), out2.read_bytes())

    def test_generator_same_seed_bytes_identical_other_seed_differs(self) -> None:
        dir_a = Path(self.temp.name) / "gen_a"
        dir_b = Path(self.temp.name) / "gen_b"
        dir_c = Path(self.temp.name) / "gen_c"
        generate_scenario(seed=123, out_dir=dir_a)
        generate_scenario(seed=123, out_dir=dir_b)
        generate_scenario(seed=124, out_dir=dir_c)
        for name in ("level.json", "commands.json", "network.json", "snapshots.json"):
            self.assertEqual((dir_a / name).read_bytes(), (dir_b / name).read_bytes())
        self.assertNotEqual((dir_a / "commands.json").read_bytes(),
                            (dir_c / "commands.json").read_bytes())


class LoaderValidationTests(unittest.TestCase):
    def test_each_code_rejection_sorting_and_first_conflict(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        directory = Path(temp.name) / "load"
        level = {
            "schema": "robot-arm-level/v1",
            "level_id": "LOAD",
            "name": "装载校验",
            "time_window": {"start_tick": 0, "end_tick": 100},
            "step_deg": 8.0,
            "replay_tol_deg": 3.0,
            "residual_limit_deg": 12.0,
            "gap_policy": {"short_hole_max_length": 3,
                           "long_hole_fill": "hold_last_target"},
            "students": [],
            "joints": [
                {"id": "j1", "name": "关节一", "init_deg": 0.0,
                 "min_deg": -180.0, "max_deg": 180.0,
                 "target_deg": 100.0, "tol_deg": 2.0},
            ],
        }
        commands = [
            cmd("x", 1, 0, {"j1": 0.0}),
            cmd("x", 1, 1, {"j1": 10.0}),    # E_DUP
            cmd("x", 0, 2, {"j1": 10.0}),    # E_ORDER
            cmd("x", 3, 199, {"j1": 10.0}),   # E_TICK（窗 [0,100]）
            cmd("x", 4, 3, {"j1": 999.0}),   # E_ANGLE
            cmd("x", 5, 3, {"j1": 50.0}),
            cmd("x", 6, 3, {"j1": 60.0}),    # 同 tick 同序键，稳定排序按 seq
        ]
        write_scenario(directory, level=level, commands=commands,
                       network=[], snapshots=[snap("x", 0, {"j1": 0.0})])
        scenario = load_scenario(directory)
        validation = validate_commands(scenario["level"], scenario["raw_commands"])
        codes = sorted(entry["code"] for entry in validation["rejections"])
        self.assertEqual(codes, ["E_ANGLE", "E_DUP", "E_ORDER", "E_TICK"])
        self.assertEqual(validation["rejected_indexes"], [1, 2, 3, 4])
        for entry in validation["rejections"]:
            self.assertEqual(entry["student_id"], "x")
            self.assertGreaterEqual(entry["first_conflict_command"]["command_index"], 0)
            self.assertIn("seq", entry["first_conflict_command"])
        accepted = validation["accepted_by_student"]["x"]
        self.assertEqual(
            [(c["tick"], c["seq"]) for c in accepted],
            [(0, 1), (3, 5), (3, 6)],
        )


class SnapshotCacheTests(unittest.TestCase):
    def test_cache_direct_index_and_rollback_does_not_pollute_cache(self) -> None:
        level = {
            "schema": "robot-arm-level/v1",
            "level_id": "CACHE",
            "name": "缓存",
            "time_window": {"start_tick": 0, "end_tick": 4},
            "step_deg": 10.0,
            "replay_tol_deg": 1.0,
            "residual_limit_deg": 4.0,
            "gap_policy": {"short_hole_max_length": 2,
                           "long_hole_fill": "hold_last_target"},
            "students": [],
            "joints": [
                {"id": "j1", "name": "关节一", "init_deg": 0.0,
                 "min_deg": -180.0, "max_deg": 180.0,
                 "target_deg": 100.0, "tol_deg": 2.0},
            ],
        }
        commands = [cmd("c", 1, 0, {"j1": 100.0})]
        holes = build_holes({"events": []}, "c", 0, 4, 2)
        prediction = predict_student(level, "c", commands, holes)
        self.assertEqual(set(prediction["cache"]), {0, 1, 2, 3, 4})
        self.assertIs(prediction["cache"][2], prediction["trajectory"][2])
        before = {t: dict(snapshot["angles"])
                  for t, snapshot in prediction["cache"].items()}

        network = {
            "events": [
                {"type": "snapshot_arrival", "id": "arr-c-0", "student_id": "c",
                 "snapshot_id": "snap-c-0", "confirm_tick": 0,
                 "arrival_tick": 2, "delay_ticks": 2},
            ]
        }
        auth = [snap("c", 0, {"j1": 10.0})]
        ledger = build_rollback_ledger(level, "c", network, auth, commands)
        self.assertEqual(len(ledger), 1)
        self.assertTrue(ledger[0]["rollback_required"])
        self.assertEqual(ledger[0]["rollback_to_tick"], 0)
        self.assertTrue(ledger[0]["earlier_snapshots_preserved"])

        after = {t: dict(snapshot["angles"])
                 for t, snapshot in prediction["cache"].items()}
        self.assertEqual(before, after)  # 回滚台账在独立段结构中计算，不污染预测缓存


if __name__ == "__main__":
    unittest.main(verbosity=2)
