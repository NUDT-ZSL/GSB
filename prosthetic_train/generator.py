"""固定整数种子的确定性假肢样本生成器。

种子驱动一个纯整数 LCG（不依赖 ``random`` 的版本相关序列），按固定配方生成关节/动作/规则
参数；场景模板保证包含验收所需的四类情形：

- 蹲起与踏步在相邻/重叠时刻同关节叠加，单动作均不越限而叠加越安全阈值；
- 连续踏步疲劳积累后，单动作 + 疲劳增量把踝关节推过安全阈值（疲劳临界）；
- 互斥规则下低优先级动作被压制、被顺延并最终重试生效；
- 髋关节高力矩动作触发层级 0 急停保护；踝关节角度触碰上限被钳位。

生成目录包含三个参数文件、独立真值 ``truth.json`` 与 ``manifest.json``；同一种子重复生成
产物逐字节一致（manifest 只含哈希与种子，不含时间戳/绝对路径）。
"""

from __future__ import annotations

import os
from typing import Any

from .fp import dump_json, sha256_file
from .config import parse_config, structure_summary
from .truth_ref import reference_run

RECIPE_VERSION = "prosthetic-sample-recipe/v1"
DEFAULT_SEED = 20261206

MASK64 = (1 << 64) - 1
LCG_MULTIPLIER = 6364136223846793005
LCG_INCREMENT = 1442695040880769753


class SeededLCG:
    def __init__(self, seed: int):
        if not isinstance(seed, int) or isinstance(seed, bool):
            raise ValueError("种子必须是整数")
        self.state = seed & MASK64
        self.draws = 0

    def next_u32(self) -> int:
        self.state = (self.state * LCG_MULTIPLIER + LCG_INCREMENT) & MASK64
        self.draws += 1
        return self.state >> 32

    def rand_int(self, lo: int, hi: int) -> int:
        """闭区间 [lo, hi] 内的确定性整数。"""
        if hi < lo:
            raise ValueError(f"空区间 [{lo}, {hi}]")
        return lo + self.next_u32() % (hi - lo + 1)


def build_sample_docs(seed: int) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    rng = SeededLCG(seed)

    # ---- 关节（定点 Q=1000），种子抖动限制在保证场景结论的安全带宽内 ----
    hip_limit = rng.rand_int(88000, 92000)
    hip_safety = hip_limit - rng.rand_int(18000, 22000)
    hip_coeff = rng.rand_int(11000, 13000)
    hip_recovery = rng.rand_int(90, 110)

    knee_limit = rng.rand_int(58000, 62000)
    knee_safety = knee_limit - rng.rand_int(13000, 16000)
    knee_coeff = rng.rand_int(17000, 19000)
    knee_recovery = rng.rand_int(140, 160)

    ankle_limit = rng.rand_int(30000, 34000)
    ankle_safety = ankle_limit - rng.rand_int(7000, 9000)
    ankle_coeff = rng.rand_int(11000, 13000)
    ankle_recovery = rng.rand_int(110, 130)

    joints_doc = {
        "format": "prosthetic-joints/v1",
        "seed": seed,
        "fixed_point_scale": 1000,
        "joints": [
            {"id": "hip", "name": "髋关节", "parent": None,
             "torque_limit_fp": hip_limit, "safety_torque_fp": hip_safety,
             "angle_min_fp": -10000, "angle_max_fp": 30000, "angle_init_fp": 0,
             "fatigue_coeff_fp": hip_coeff, "recovery_rate_fp": hip_recovery},
            {"id": "knee", "name": "膝关节", "parent": "hip",
             "torque_limit_fp": knee_limit, "safety_torque_fp": knee_safety,
             "angle_min_fp": 0, "angle_max_fp": 120000, "angle_init_fp": 0,
             "fatigue_coeff_fp": knee_coeff, "recovery_rate_fp": knee_recovery},
            {"id": "ankle", "name": "踝关节", "parent": "knee",
             "torque_limit_fp": ankle_limit, "safety_torque_fp": ankle_safety,
             "angle_min_fp": -25000, "angle_max_fp": 45000, "angle_init_fp": 0,
             "fatigue_coeff_fp": ankle_coeff, "recovery_rate_fp": ankle_recovery},
        ],
    }

    # ---- 动作序列：固定时刻骨架 + 种子驱动的力矩/疲劳抖动 ----
    squat_down_t = rng.rand_int(29000, 31000)
    squat_down_gain = rng.rand_int(120, 140)
    squat_up_t = rng.rand_int(25000, 27000)
    squat_up_gain = rng.rand_int(110, 130)
    step_t = rng.rand_int(23000, 25000)
    step_gain = rng.rand_int(100, 120)
    march_t = rng.rand_int(14000, 16000)
    march_gain = rng.rand_int(140, 160)
    push_t = ankle_safety - rng.rand_int(4000, 6000)
    push_gain = rng.rand_int(150, 170)
    brace_t = rng.rand_int(19000, 21000)
    brace_gain = rng.rand_int(90, 110)
    swing_t = rng.rand_int(17000, 19000)
    swing_gain = rng.rand_int(90, 110)
    posture_t = rng.rand_int(14000, 16000)
    posture_gain = rng.rand_int(80, 100)
    emergency_t = hip_safety + rng.rand_int(24000, 28000)
    emergency_gain = rng.rand_int(180, 220)

    actions_doc = {
        "format": "prosthetic-actions/v1",
        "seed": seed,
        "actions": [
            {"id": "a_step_knee", "name": "踏步-膝驱动", "joint": "knee",
             "torque_fp": step_t, "torque_sign": 1, "angle_delta_fp": 10000,
             "start": 4, "duration": 4, "priority": 10, "fatigue_gain_fp": step_gain},
            {"id": "a_hip_emergency", "name": "极限冲击-髋保护验证", "joint": "hip",
             "torque_fp": emergency_t, "torque_sign": 1, "angle_delta_fp": 0,
             "start": 19, "duration": 1, "priority": 5, "fatigue_gain_fp": emergency_gain},
            {"id": "a_squat_down", "name": "蹲起-下蹲", "joint": "knee",
             "torque_fp": squat_down_t, "torque_sign": 1, "angle_delta_fp": 16000,
             "start": 2, "duration": 3, "priority": 20, "fatigue_gain_fp": squat_down_gain},
            {"id": "a_squat_up", "name": "蹲起-起身", "joint": "knee",
             "torque_fp": squat_up_t, "torque_sign": -1, "angle_delta_fp": -16000,
             "start": 5, "duration": 3, "priority": 21, "fatigue_gain_fp": squat_up_gain},
            {"id": "a_ankle_march", "name": "踏步-踝背屈", "joint": "ankle",
             "torque_fp": march_t, "torque_sign": 1, "angle_delta_fp": 6000,
             "start": 9, "duration": 5, "priority": 30, "fatigue_gain_fp": march_gain},
            {"id": "a_ankle_push", "name": "蹬地-踝发力", "joint": "ankle",
             "torque_fp": push_t, "torque_sign": 1, "angle_delta_fp": 8000,
             "start": 14, "duration": 2, "priority": 31, "fatigue_gain_fp": push_gain},
            {"id": "a_hip_brace", "name": "髋部支撑", "joint": "hip",
             "torque_fp": brace_t, "torque_sign": 1, "angle_delta_fp": 4000,
             "start": 16, "duration": 3, "priority": 40, "fatigue_gain_fp": brace_gain},
            {"id": "a_hip_swing", "name": "髋部摆动", "joint": "hip",
             "torque_fp": swing_t, "torque_sign": -1, "angle_delta_fp": -3000,
             "start": 16, "duration": 2, "priority": 41, "fatigue_gain_fp": swing_gain},
            {"id": "a_hip_posture", "name": "姿态调整", "joint": "hip",
             "torque_fp": posture_t, "torque_sign": 1, "angle_delta_fp": 2000,
             "start": 17, "duration": 1, "priority": 42, "fatigue_gain_fp": posture_gain},
        ],
    }

    rules_doc = {
        "format": "prosthetic-rules/v1",
        "seed": seed,
        "fixed_point_scale": 1000,
        "horizon": 20,
        "tick_seconds_fp": 1000,
        "fatigue_model": {"max_fatigue_fp": 1000, "attribution_fatigue_share_bp": 3000},
        "mutex_rules": [
            {"id": "M_HIP_SUPPRESS", "name": "髋支撑/摆动互斥-低优先级压制",
             "actions": ["a_hip_brace", "a_hip_swing"], "on_conflict": "suppress", "max_defer": 0},
            {"id": "M_HIP_DEFER", "name": "髋支撑/姿态冲突-顺延重试",
             "actions": ["a_hip_brace", "a_hip_posture"], "on_conflict": "defer", "max_defer": 2},
        ],
        "protection_policies": {
            "0": {"code": "EMERGENCY_STOP", "label": "髋层级(0)急停：切断输出并结束训练时段",
                  "cap_mode": "zero", "ratio_fp": 0, "cooldown_ticks": 0},
            "1": {"code": "LOCK_JOINT", "label": "膝层级(1)锁定关节并按力矩上限限矩",
                  "cap_mode": "hard_limit", "ratio_fp": 1000, "cooldown_ticks": 2},
            "2": {"code": "CLAMP_JOINT", "label": "踝层级(2)安全限幅并短时保护",
                  "cap_mode": "safety_limit", "ratio_fp": 1000, "cooldown_ticks": 1},
        },
    }

    meta = {
        "seed": seed,
        "rng": "SeededLCG(MMIX constants, state>>32)",
        "rng_draws": rng.draws,
        "recipe_version": RECIPE_VERSION,
        "generated_values": {
            "hip_limit_fp": hip_limit, "hip_safety_fp": hip_safety,
            "knee_limit_fp": knee_limit, "knee_safety_fp": knee_safety,
            "ankle_limit_fp": ankle_limit, "ankle_safety_fp": ankle_safety,
            "a_squat_down_torque_fp": squat_down_t,
            "a_squat_up_torque_fp": squat_up_t,
            "a_step_knee_torque_fp": step_t,
            "a_ankle_march_torque_fp": march_t,
            "a_ankle_push_torque_fp": push_t,
            "a_hip_emergency_torque_fp": emergency_t,
        },
    }
    return joints_doc, actions_doc, rules_doc, meta


def scenario_contract(truth: dict[str, Any]) -> list[dict[str, Any]]:
    """核对生成样本必须包含的验收情形，返回逐项检查结果。"""
    events = truth["events"]
    decisions = truth["decisions"]
    checks: list[dict[str, Any]] = []

    knee_overlay = [e for e in events if e["joint"] == "knee"
                    and len(e["source_action_ids"]) >= 2
                    and e["verdict"] == "multi_action_overlay"]
    checks.append({"id": "knee_overlay_over_threshold",
                   "passed": bool(knee_overlay),
                   "detail": f"膝关节叠加越限事件 {[e['event_id'] for e in knee_overlay]}"})

    ankle_fatigue = [e for e in events if e["joint"] == "ankle"
                     and e["verdict"] == "fatigue_assisted"]
    checks.append({"id": "ankle_fatigue_critical",
                   "passed": bool(ankle_fatigue),
                   "detail": f"踝关节疲劳临界事件 {[e['event_id'] for e in ankle_fatigue]}"})

    hip_stop = [e for e in events if e["joint"] == "hip"
                and e["protection_code"] == "EMERGENCY_STOP"]
    checks.append({"id": "hip_level0_emergency",
                   "passed": bool(hip_stop),
                   "detail": f"髋层级急停事件 {[e['event_id'] for e in hip_stop]}"})

    suppressed = [d for d in decisions if d["outcome"] == "suppressed" and d["action_id"] == "a_hip_swing"]
    checks.append({"id": "mutex_suppress",
                   "passed": len(suppressed) >= 1,
                   "detail": f"a_hip_swing 被压制 {len(suppressed)} 次"})

    deferred = [d for d in decisions if d["outcome"] == "deferred" and d["action_id"] == "a_hip_posture"]
    checks.append({"id": "mutex_defer_retry",
                   "passed": len(deferred) >= 1,
                   "detail": f"a_hip_posture 被顺延 {len(deferred)} 次"})

    ankle_t15 = next(tk for tk in truth["ticks"] if tk["t"] == 15)["joints"]["ankle"]
    checks.append({"id": "ankle_angle_limit_clamp",
                   "passed": ankle_t15["angle_fp"] == 45000,
                   "detail": f"t=15 踝关节角度钳位值={ankle_t15['angle_fp']}（上限 45000）"})

    checks.append({"id": "truth_event_count_min",
                   "passed": len(events) >= 7,
                   "detail": f"真值事件总数={len(events)}"})
    return checks


def generate_sample(seed: int, out_dir: str) -> dict[str, Any]:
    os.makedirs(out_dir, exist_ok=True)
    joints_doc, actions_doc, rules_doc, meta = build_sample_docs(seed)

    joints_path = os.path.join(out_dir, "joints.json")
    actions_path = os.path.join(out_dir, "actions.json")
    rules_path = os.path.join(out_dir, "rules.json")
    dump_json(joints_path, joints_doc)
    dump_json(actions_path, actions_doc)
    dump_json(rules_path, rules_doc)

    # 用与引擎同一份配置解析器构造 Config，再由独立参考实现产出真值
    config = parse_config(joints_doc, actions_doc, rules_doc, config_dir=os.path.abspath(out_dir))
    if not config.report.valid:
        raise RuntimeError("生成的样本参数未通过校验: "
                           + "; ".join(e["message"] for e in config.report.errors))
    truth = reference_run(config)
    contract = scenario_contract(truth)
    truth_payload = dict(truth)
    truth_payload["seed"] = seed
    truth_summary = structure_summary(config)
    truth_summary["config_dir"] = f"<generated-sample seed={seed}>"
    truth_payload["structure_summary"] = truth_summary
    dump_json(os.path.join(out_dir, "truth.json"), truth_payload)

    manifest = {
        "format": "prosthetic-sample-manifest/v1",
        "seed": seed,
        "recipe_version": RECIPE_VERSION,
        "files": {
            "joints.json": sha256_file(joints_path),
            "actions.json": sha256_file(actions_path),
            "rules.json": sha256_file(rules_path),
            "truth.json": sha256_file(os.path.join(out_dir, "truth.json")),
        },
        "contract": contract,
        "contract_passed": all(c["passed"] for c in contract),
        "meta": meta,
    }
    dump_json(os.path.join(out_dir, "manifest.json"), manifest)
    return manifest
