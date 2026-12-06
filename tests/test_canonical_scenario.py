"""以手工推导的定点真值核对内置 params/  canonical 场景（验收锚点）。"""

import os
import unittest

from prosthetic_train.config import load_config_dir
from prosthetic_train.engine import Simulation
from prosthetic_train.deps import build_joint_limit_closure, compare_accounts, run_full, run_local_recompute

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PARAMS = os.path.join(ROOT, "params")


class CanonicalScenarioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = load_config_dir(PARAMS)
        assert cls.config.report.valid, cls.config.report.errors
        cls.sim = Simulation(cls.config).run_all()
        cls.record = cls.sim.build_account({}, None, {"structure_summary": None})
        cls.ticks = {t["t"]: t for t in cls.sim.ticks}
        cls.events = {(e["t"], e["joint"]): e for e in cls.sim.events}

    def test_horizon_and_joints(self):
        self.assertEqual(self.config.horizon, 20)
        self.assertEqual([j.id for j in self.config.joints], ["hip", "knee", "ankle"])
        self.assertEqual([j.level for j in self.config.joints], [0, 1, 2])

    def test_knee_overlay_exact_account(self):
        # t=4：下蹲 30000 + 踏步 24000 叠加；疲劳 f_start=260 -> 260*18=4680
        row = self.ticks[4]["joints"]["knee"]
        self.assertEqual(row["angle_fp"], 58000)
        self.assertEqual(row["fatigue_start_fp"], 260)
        self.assertEqual(row["fatigue_fp"], 500)
        self.assertEqual(row["action_torque_fp"], 54000)
        self.assertEqual(row["fatigue_contrib_fp"], 4680)
        self.assertEqual(row["demand_fp"], 58680)
        self.assertEqual(row["applied_fp"], 58680)
        self.assertEqual(row["protection_code"], "LOCK_JOINT")
        event = self.events[(4, "knee")]
        self.assertEqual(event["attribution"]["verdict"], "multi_action_overlay")
        self.assertEqual(event["source_action_ids"], ["a_step_knee", "a_squat_down"])

    def test_knee_peak_hard_limit_clamp(self):
        row6 = self.ticks[6]["joints"]["knee"]
        self.assertEqual(row6["fatigue_fp"], 960)
        self.assertEqual(row6["demand_fp"], 63140)
        self.assertTrue(self.events[(6, "knee")]["hard_limit_breach"])
        self.assertEqual(row6["applied_fp"], 60000)
        row7 = self.ticks[7]["joints"]["knee"]
        self.assertEqual(row7["fatigue_fp"], 1000)
        self.assertEqual(row7["fatigue_contrib_fp"], 17280)
        self.assertEqual(row7["demand_fp"], 67280)
        self.assertEqual(row7["applied_fp"], 60000)

    def test_knee_fatigue_tail_recovery(self):
        row8 = self.ticks[8]["joints"]["knee"]
        self.assertEqual(row8["action_torque_fp"], 0)
        self.assertEqual(row8["fatigue_contrib_fp"], 18000)
        self.assertEqual(row8["fatigue_fp"], 850)  # 1000 - 150

    def test_ankle_fatigue_assisted_and_angle_clamp(self):
        row14 = self.ticks[14]["joints"]["ankle"]
        self.assertEqual(row14["angle_fp"], 38000)
        self.assertEqual(row14["fatigue_start_fp"], 750)
        self.assertEqual(row14["fatigue_contrib_fp"], 9000)
        self.assertEqual(row14["demand_fp"], 27000)
        self.assertEqual(row14["applied_fp"], 24000)  # L2 safety_limit 保护
        event14 = self.events[(14, "ankle")]
        self.assertEqual(event14["attribution"]["verdict"], "fatigue_assisted")
        self.assertFalse(event14["attribution"]["crosses_without_fatigue"])

        row15 = self.ticks[15]["joints"]["ankle"]
        self.assertTrue(row15["angle_clamped"])
        self.assertEqual(row15["angle_raw_fp"], 46000)
        self.assertEqual(row15["angle_fp"], 45000)
        self.assertEqual(row15["demand_fp"], 28920)
        self.assertEqual(row15["applied_fp"], 24000)
        self.assertEqual(self.events[(15, "ankle")]["attribution"]["verdict"], "fatigue_assisted")

    def test_hip_emergency_level0(self):
        row19 = self.ticks[19]["joints"]["hip"]
        self.assertEqual(row19["action_torque_fp"], 95000)  # 80000 + 15000
        self.assertEqual(row19["fatigue_contrib_fp"], 3600)
        self.assertEqual(row19["demand_fp"], 98600)
        self.assertEqual(row19["applied_fp"], 0)  # EMERGENCY_STOP zero cap
        event = self.events[(19, "hip")]
        self.assertEqual(event["protection_code"], "EMERGENCY_STOP")
        self.assertEqual(event["attribution"]["verdict"], "action_setting_over_limit")
        self.assertEqual(event["attribution"]["culprit_action_id"], "a_hip_emergency")

    def test_arbitration_suppress_and_defer_chain(self):
        decisions = {(d["t"], d["action_id"], d["outcome"]): d for d in self.sim.decisions}
        # a_hip_swing 在 t=16、17 被 M_HIP_SUPPRESS 压制
        self.assertEqual(decisions[(16, "a_hip_swing", "suppressed")]["basis_rule_id"], "M_HIP_SUPPRESS")
        self.assertEqual(decisions[(17, "a_hip_swing", "suppressed")]["basis_rule_id"], "M_HIP_SUPPRESS")
        # a_hip_posture t=17 首次顺延，t=18 再次顺延，t=19 以 deferred 身份执行
        self.assertEqual(decisions[(17, "a_hip_posture", "deferred")]["basis_rule_id"], "M_HIP_DEFER")
        self.assertEqual(decisions[(18, "a_hip_posture", "deferred")]["basis_rule_id"], "M_HIP_DEFER")
        seq19 = self.ticks[19]["execution_sequence"]
        posture = next(item for item in seq19 if item["action_id"] == "a_hip_posture")
        self.assertEqual(posture["provenance"], "deferred")
        self.assertEqual(posture["deferred_from"], 17)
        self.assertEqual(posture["defer_count"], 2)
        # 唯一执行序列按优先级排序：a_hip_emergency(p5) 在 posture(p42) 之前
        self.assertEqual([item["action_id"] for item in seq19], ["a_hip_emergency", "a_hip_posture"])

    def test_seven_events_with_expected_verdicts(self):
        self.assertEqual(len(self.sim.events), 7)
        verdicts = [(e["t"], e["joint"], e["attribution"]["verdict"]) for e in self.sim.events]
        self.assertEqual(verdicts, [
            (4, "knee", "multi_action_overlay"),
            (5, "knee", "multi_action_overlay"),
            (6, "knee", "multi_action_overlay"),
            (7, "knee", "multi_action_overlay"),
            (14, "ankle", "fatigue_assisted"),
            (15, "ankle", "fatigue_assisted"),
            (19, "hip", "action_setting_over_limit"),
        ])

    def test_revise_knee_limit_local_equals_full(self):
        import copy
        from prosthetic_train.config import parse_config
        docs = self.config.raw
        joints_doc = copy.deepcopy(docs["joints"])
        for joint in joints_doc["joints"]:
            if joint["id"] == "knee":
                joint["torque_limit_fp"] = 48000
        revised = parse_config(joints_doc, copy.deepcopy(docs["actions"]),
                                copy.deepcopy(docs["rules"]), config_dir=PARAMS)
        self.assertTrue(revised.report.valid)
        closure = build_joint_limit_closure(self.config, "knee")
        self.assertEqual(set(closure.affected_actions),
                         {"a_squat_down", "a_squat_up", "a_step_knee"})
        self.assertEqual(closure.first_tick, 2)
        baseline = run_full(self.config)
        baseline_record = {"ticks": self.sim.ticks, "events": self.sim.events,
                           "decisions": self.sim.decisions}
        local = run_local_recompute(revised, baseline_record, closure)
        full = run_full(revised)
        result = compare_accounts(local, full)
        self.assertTrue(result["consistent"], result["diffs"][:3])
        self.assertIsNone(result["first_divergence"])
        # 修订确实改变了 t=4..7 的实际输出（4 个单元格）
        impact = compare_accounts(baseline_record, full)
        changed = [d for d in impact["diffs"] if d["field"] == "applied_fp"]
        self.assertEqual({d["t"] for d in changed}, {4, 5, 6, 7})

    def test_comparator_explains_divergence(self):
        import copy
        baseline = run_full(self.config)
        tampered = copy.deepcopy(baseline)
        tampered["ticks"][6]["joints"]["knee"]["applied_fp"] = 12345
        result = compare_accounts(tampered, baseline)
        self.assertFalse(result["consistent"])
        first = result["first_divergence"]
        self.assertEqual((first["t"], first["joint"], first["field"]), (6, "knee", "applied_fp"))
        self.assertIn("a_squat_up", result["divergence_explanation"])
        self.assertIn("疲劳", result["divergence_explanation"])


if __name__ == "__main__":
    unittest.main()
