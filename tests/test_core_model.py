"""核心模型的小规模手工算例、校验、生成器确定性与检查点续算测试。"""

import copy
import filecmp
import json
import os
import shutil
import tempfile
import unittest
from dataclasses import replace as dc_replace

from prosthetic_train.config import load_config_dir, parse_config
from prosthetic_train.engine import Simulation, SimulatedCrash
from prosthetic_train.generator import generate_sample
from prosthetic_train.store import read_checkpoint, save_checkpoint
from prosthetic_train.truth_ref import compare_record_to_truth, reference_run

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def make_config(actions, horizon=6, mutex_rules=None, protection=None, joints=None):
    joints_doc = {
        "fixed_point_scale": 1000,
        "joints": joints or [
            {"id": "root", "name": "根关节", "parent": None, "torque_limit_fp": 100000,
             "safety_torque_fp": 80000, "angle_min_fp": -10000, "angle_max_fp": 100000,
             "angle_init_fp": 0, "fatigue_coeff_fp": 1000, "recovery_rate_fp": 10},
            {"id": "knee", "name": "膝", "parent": "root", "torque_limit_fp": 50000,
             "safety_torque_fp": 40000, "angle_min_fp": 0, "angle_max_fp": 100000,
             "angle_init_fp": 0, "fatigue_coeff_fp": 10000, "recovery_rate_fp": 100},
            {"id": "ankle", "name": "踝", "parent": "knee", "torque_limit_fp": 30000,
             "safety_torque_fp": 20000, "angle_min_fp": -50000, "angle_max_fp": 50000,
             "angle_init_fp": 0, "fatigue_coeff_fp": 10000, "recovery_rate_fp": 100},
        ],
    }
    actions_doc = {"actions": actions}
    rules_doc = {
        "fixed_point_scale": 1000, "horizon": horizon,
        "fatigue_model": {"max_fatigue_fp": 1000, "attribution_fatigue_share_bp": 3000},
        "mutex_rules": mutex_rules or [],
        "protection_policies": protection or {
            "0": {"code": "STOP", "label": "急停", "cap_mode": "zero", "ratio_fp": 0, "cooldown_ticks": 0},
            "1": {"code": "LOCK", "label": "锁膝", "cap_mode": "hard_limit", "ratio_fp": 1000, "cooldown_ticks": 1},
            "2": {"code": "CLAMP", "label": "夹踝", "cap_mode": "safety_limit", "ratio_fp": 1000, "cooldown_ticks": 1},
        },
    }
    config = parse_config(joints_doc, actions_doc, rules_doc)
    assert config.report.valid, config.report.errors
    return config


def action(aid, joint, torque, priority, start=0, duration=1, *, delta=0, gain=0, sign=1):
    return {"id": aid, "name": aid, "joint": joint, "torque_fp": torque, "torque_sign": sign,
            "angle_delta_fp": delta, "start": start, "duration": duration,
            "priority": priority, "fatigue_gain_fp": gain}


class CoreAccountingTests(unittest.TestCase):
    def test_single_action_exact_integer_account(self):
        cfg = make_config([action("a1", "knee", 10000, 1, delta=5000)], horizon=2)
        sim = Simulation(cfg).run_all()
        row0 = sim.ticks[0]["joints"]["knee"]
        self.assertEqual(row0["demand_fp"], 10000)
        self.assertEqual(row0["applied_fp"], 10000)
        self.assertEqual(row0["angle_fp"], 5000)
        self.assertEqual(row0["fatigue_fp"], 0)
        self.assertEqual(sim.ticks[0]["execution_sequence"][0]["action_id"], "a1")

    def test_two_actions_stack_in_priority_order(self):
        cfg = make_config([
            action("low", "knee", 20000, 20, delta=1000),
            action("high", "knee", 10000, 10, delta=2000),
        ])
        sim = Simulation(cfg).run_all()
        row = sim.ticks[0]["joints"]["knee"]
        self.assertEqual(row["action_torque_fp"], 30000)
        self.assertEqual(row["angle_fp"], 3000)
        self.assertEqual([i["action_id"] for i in sim.ticks[0]["execution_sequence"]], ["high", "low"])

    def test_fatigue_floor_accumulate_recover(self):
        # coeff=1001：f=333 时附加 = 333*1001//1000 = 333（验证整除取整）
        cfg = make_config([action("a1", "knee", 1000, 1, gain=333)], horizon=3)
        cfg.joints = [dc_replace(j, fatigue_coeff_fp=1001, recovery_rate_fp=100)
                      if j.id == "knee" else j for j in cfg.joints]
        sim = Simulation(cfg).run_all()
        self.assertEqual(sim.ticks[0]["joints"]["knee"]["fatigue_fp"], 333)
        row1 = sim.ticks[1]["joints"]["knee"]
        self.assertEqual(row1["fatigue_start_fp"], 333)
        self.assertEqual(row1["fatigue_contrib_fp"], 333)
        self.assertEqual(row1["demand_fp"], 333)
        self.assertEqual(row1["fatigue_fp"], 233)  # 333 - 100 恢复
        row2 = sim.ticks[2]["joints"]["knee"]
        self.assertEqual(row2["fatigue_contrib_fp"], 233 * 1001 // 1000)
        self.assertEqual(row2["fatigue_fp"], 133)

    def test_mutex_suppress_by_priority(self):
        rules = [{"id": "R1", "name": "互斥", "actions": ["big", "small"],
                  "on_conflict": "suppress", "max_defer": 0}]
        cfg = make_config([
            action("big", "knee", 30000, 10, start=0, duration=3),
            action("small", "knee", 20000, 20, start=0, duration=1),
        ], horizon=4, mutex_rules=rules)
        sim = Simulation(cfg).run_all()
        decisions = {(d["t"], d["action_id"]): d for d in sim.decisions}
        self.assertEqual(decisions[(0, "small")]["outcome"], "suppressed")
        self.assertEqual(decisions[(0, "small")]["basis_rule_id"], "R1")
        self.assertIn("优先级 10 < 20", decisions[(0, "small")]["reason"])
        # 被压制动作不产生力矩/疲劳
        self.assertEqual(sim.ticks[0]["joints"]["knee"]["action_torque_fp"], 30000)
        self.assertEqual(sim.ticks[0]["joints"]["knee"]["fatigue_fp"], 0)
        # t=1 起 small 窗口已结束，big 单独执行
        self.assertEqual([i["action_id"] for i in sim.ticks[1]["execution_sequence"]], ["big"])

    def test_defer_chain_then_execute_and_budget_exhaust(self):
        rules = [{"id": "RD", "name": "顺延", "actions": ["c", "d"],
                  "on_conflict": "defer", "max_defer": 2}]
        cfg = make_config([
            action("c", "knee", 20000, 30, start=1, duration=2),
            action("d", "knee", 15000, 40, start=1, duration=1),
        ], horizon=4, mutex_rules=rules)
        sim = Simulation(cfg).run_all()
        deferred = [(d["t"], d["action_id"]) for d in sim.decisions if d["outcome"] == "deferred"]
        self.assertIn((1, "d"), deferred)
        self.assertIn((2, "d"), deferred)
        seq3 = sim.ticks[3]["execution_sequence"]
        self.assertEqual(len(seq3), 1)
        self.assertEqual(seq3[0]["action_id"], "d")
        self.assertEqual(seq3[0]["provenance"], "deferred")
        self.assertEqual(seq3[0]["deferred_from"], 1)

        # max_defer=1 时第二次冲突预算耗尽 -> 压制
        rules_budget = [{"id": "RB", "name": "预算", "actions": ["c", "d"],
                         "on_conflict": "defer", "max_defer": 1}]
        cfg2 = make_config([
            action("c", "knee", 20000, 30, start=1, duration=3),
            action("d", "knee", 15000, 40, start=1, duration=1),
        ], horizon=5, mutex_rules=rules_budget)
        sim2 = Simulation(cfg2).run_all()
        outcomes = {(d["t"], d["action_id"]): d["outcome"] for d in sim2.decisions}
        self.assertEqual(outcomes[(1, "d")], "deferred")
        self.assertEqual(outcomes[(2, "d")], "suppressed")
        self.assertIn("预算", next(d["reason"] for d in sim2.decisions
                                  if d["t"] == 2 and d["action_id"] == "d"))

    def test_protection_actions_by_hierarchy_level(self):
        cfg = make_config([
            action("h", "root", 90000, 1),
            action("k", "knee", 45000, 2),
            action("a", "ankle", 25000, 3),
        ], horizon=1)
        sim = Simulation(cfg).run_all()
        by_joint = {e["joint"]: e for e in sim.events}
        self.assertEqual(by_joint["root"]["protection_code"], "STOP")
        self.assertEqual(sim.ticks[0]["joints"]["root"]["applied_fp"], 0)
        self.assertEqual(by_joint["knee"]["protection_code"], "LOCK")
        self.assertEqual(sim.ticks[0]["joints"]["knee"]["applied_fp"], 45000)
        self.assertEqual(by_joint["ankle"]["protection_code"], "CLAMP")
        self.assertEqual(sim.ticks[0]["joints"]["ankle"]["applied_fp"], 20000)

    def test_validation_fixture_reports_all_defect_classes(self):
        report = load_config_dir(os.path.join(ROOT, "tests", "fixtures", "invalid_config")).report
        codes = {e["code"] for e in report.errors}
        expected = {
            "joint_id_duplicate", "joint_parent_missing", "joint_hierarchy_cycle",
            "value_not_positive", "angle_range_invalid", "angle_init_out_of_range",
            "action_joint_missing", "priority_duplicate", "action_out_of_horizon",
            "field_not_integer", "mutex_action_missing", "mutex_policy_invalid",
            "mutex_max_defer_invalid",
        }
        missing = expected - codes
        self.assertFalse(missing, f"未检出的非法类型: {missing}")
        self.assertFalse(report.valid)


class GeneratorTests(unittest.TestCase):
    def test_seed_deterministic_byte_identical_and_truth_matches(self):
        tmp = tempfile.mkdtemp(prefix="pgtest_")
        try:
            d1 = os.path.join(tmp, "a")
            d2 = os.path.join(tmp, "b")
            m1 = generate_sample(20261206, d1)
            m2 = generate_sample(20261206, d2)
            for name in ("joints.json", "actions.json", "rules.json", "truth.json", "manifest.json"):
                self.assertTrue(filecmp.cmp(os.path.join(d1, name), os.path.join(d2, name),
                                            shallow=False), f"{name} 两次生成不一致")
            self.assertTrue(m1["contract_passed"])
            config = load_config_dir(d1)
            sim = Simulation(config).run_all()
            record = {"ticks": sim.ticks, "events": sim.events, "decisions": sim.decisions}
            with open(os.path.join(d1, "truth.json"), encoding="utf-8") as handle:
                truth = json.load(handle)
            result = compare_record_to_truth(record, truth)
            self.assertTrue(result["consistent"], result["first_mismatch"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_multiple_seeds_contract_and_truth(self):
        tmp = tempfile.mkdtemp(prefix="pgseed_")
        try:
            for seed in (1, 42, 777, 20261206):
                out = os.path.join(tmp, f"s{seed}")
                manifest = generate_sample(seed, out)
                self.assertTrue(manifest["contract_passed"],
                                [c for c in manifest["contract"] if not c["passed"]])
                config = load_config_dir(out)
                truth = reference_run(config)
                sim = Simulation(config).run_all()
                result = compare_record_to_truth(
                    {"ticks": sim.ticks, "events": sim.events, "decisions": sim.decisions}, truth)
                self.assertTrue(result["consistent"], (seed, result["first_mismatch"]))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class CheckpointResumeTests(unittest.TestCase):
    def test_crash_resume_matches_full_replay(self):
        config = load_config_dir(os.path.join(ROOT, "params"))
        tmp = tempfile.mkdtemp(prefix="presume_")
        record_path = os.path.join(tmp, "record.json")
        try:
            sim = Simulation(config)
            with self.assertRaises(SimulatedCrash):
                sim.run_all(crash_after=9,
                            on_tick=lambda s, t: save_checkpoint(record_path, s.export_checkpoint(t)))
            checkpoint = read_checkpoint(record_path)
            self.assertEqual(checkpoint["last_complete_tick"], 9)

            resumed = Simulation(config)
            next_tick = resumed.restore_checkpoint(checkpoint)
            self.assertEqual(next_tick, 10)
            resumed._on_tick = lambda s, t: save_checkpoint(record_path, s.export_checkpoint(t))
            resumed.run_range(next_tick, config.horizon)

            full = Simulation(config).run_all()
            self.assertEqual(len(resumed.ticks), config.horizon)
            for t in range(config.horizon):
                self.assertEqual(resumed.ticks[t]["joints"], full.ticks[t]["joints"],
                                 f"t={t} 关节账目续算不一致")
            self.assertEqual(resumed.events, full.events)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
