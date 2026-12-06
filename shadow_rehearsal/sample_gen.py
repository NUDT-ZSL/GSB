"""固定种子确定性样本生成。

样本覆盖任务要求的全部输入：
- 皮影角色关节层级（编号、父编号、输入角、限位上下界、骨骼偏移/层深素材、
  笔画宽度与关节半径）；
- 灯幕平面参数（原点、法向、栅格分辨率、每像素单位、区域划分）；
- 观众圈层关系图（节点、圈间影响权重、初始声誉/信任/口碑波动）；
- 传播参数（轮数、衰减系数、信任更新率与尺度）；
- 交涉档位阈值配置与交涉指令序列（含对圈层的冲击值）；
- 增量复核使用的固定修改动作。

拓扑与姿态脚本为人工设计的确定性结构（保证抱拳举环姿态与越限手指场景），
所有随机数值（越限超出量、权重微调、圈层数值抖动）均来自
``numpy.random.default_rng(seed)``；同一种子重复生成逐字段一致。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np

from .config import DEFAULT_SEED, SAMPLES_DIR

SCHEMA_VERSION = "1.0"


def _f(value: Any) -> float:
    """把 numpy 标量转成可被 json 序列化的 Python float。"""
    return float(value)


def _joint(
    joint_id: str,
    name: str,
    parent: str | None,
    angle: float,
    lo: float,
    hi: float,
    *,
    offset: list[float] | None = None,
    position: list[float] | None = None,
    radius: float = 4.0,
    bone_width: float = 6.0,
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "id": joint_id,
        "name": name,
        "parent": parent,
        "angle_deg": _f(angle),
        "limit_min_deg": _f(lo),
        "limit_max_deg": _f(hi),
        "radius": _f(radius),
        "bone_width": _f(bone_width),
    }
    if position is not None:
        record["position"] = [_f(position[0]), _f(position[1])]
    if offset is not None:
        record["offset"] = [_f(offset[0]), _f(offset[1])]
    return record


def generate_sample(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    """生成固定种子样本字典（纯函数，无副作用）。"""
    rng = np.random.default_rng(seed)

    # ---- 越限关节的超出量由种子决定，但方向与关节身份由脚本固定 ----
    # 右食指中节：超出上界
    f2r_excess = _f(rng.uniform(10.0, 18.0))
    # 右食指尖：跌破下界
    f3r_excess = _f(rng.uniform(6.0, 12.0))
    # 右踝枢：超出上界
    ankr_excess = _f(rng.uniform(6.0, 14.0))

    joints: list[dict[str, Any]] = [
        # 根关节：髋部主杆枢，位于 puppet 坐标 (0,-36)
        _joint(
            "J_PELVIS", "髋部主杆枢", None, 0.0, -25.0, 25.0,
            position=[0.0, -36.0], radius=7.0, bone_width=10.0,
        ),
        _joint("J_TORSO", "腰枢", "J_PELVIS", 6.0, -20.0, 20.0,
               offset=[0.0, 34.0], radius=7.5, bone_width=11.0),
        _joint("J_CHEST", "胸枢", "J_TORSO", -4.0, -22.0, 22.0,
               offset=[0.0, 30.0], radius=8.5, bone_width=12.0),
        _joint("J_HEAD", "头颈枢", "J_CHEST", 5.0, -18.0, 18.0,
               offset=[0.0, 21.0], radius=9.5, bone_width=9.0),
        # 左臂链：肩-肘-腕-掌-食指四节（钳制后双手在头顶相握成环）
        _joint("J_SHL_L", "左肩枢", "J_CHEST", -58.0, -80.0, 80.0,
               offset=[-12.0, 26.0], radius=5.0, bone_width=8.0),
        _joint("J_ELB_L", "左肘枢", "J_SHL_L", 40.0, -95.0, 95.0,
               offset=[0.0, 30.0], radius=4.5, bone_width=7.0),
        _joint("J_WRI_L", "左腕枢", "J_ELB_L", -34.0, -90.0, 90.0,
               offset=[0.0, 28.0], radius=4.0, bone_width=6.0),
        _joint("J_HND_L", "左手掌枢", "J_WRI_L", 22.0, -70.0, 70.0,
               offset=[0.0, 10.0], radius=5.0, bone_width=7.0),
        _joint("J_F1_L", "左食指根枢", "J_HND_L", 18.0, -65.0, 65.0,
               offset=[2.0, 8.0], radius=3.2, bone_width=4.6),
        _joint("J_F2_L", "左食指中节枢", "J_F1_L", 14.0, -60.0, 60.0,
               offset=[0.0, 15.0], radius=2.8, bone_width=4.0),
        _joint("J_F3_L", "左食指远节枢", "J_F2_L", 10.0, -55.0, 55.0,
               offset=[0.0, 14.0], radius=2.5, bone_width=3.6),
        _joint("J_F4_L", "左食指尖", "J_F3_L", 0.0, -50.0, 50.0,
               offset=[0.0, 12.0], radius=2.2, bone_width=3.2),
        # 右臂链（与左臂镜像，钳制后手掌与左手重合）
        _joint("J_SHL_R", "右肩枢", "J_CHEST", 58.0, -80.0, 80.0,
               offset=[12.0, 26.0], radius=5.0, bone_width=8.0),
        _joint("J_ELB_R", "右肘枢", "J_SHL_R", -40.0, -95.0, 95.0,
               offset=[0.0, 30.0], radius=4.5, bone_width=7.0),
        _joint("J_WRI_R", "右腕枢", "J_ELB_R", 34.0, -90.0, 90.0,
               offset=[0.0, 28.0], radius=4.0, bone_width=6.0),
        _joint("J_HND_R", "右手掌枢", "J_WRI_R", -22.0, -70.0, 70.0,
               offset=[0.0, 10.0], radius=5.0, bone_width=7.0),
        _joint("J_F1_R", "右食指根枢", "J_HND_R", -12.0, -65.0, 65.0,
               offset=[-2.0, 8.0], radius=3.2, bone_width=4.6),
        # 越限：右食指中节输入角 = 上界 + 种子超出量
        _joint("J_F2_R", "右食指中节枢", "J_F1_R",
               60.0 + f2r_excess, -60.0, 60.0,
               offset=[0.0, 15.0], radius=2.8, bone_width=4.0),
        # 越限：右食指远节输入角 = 下界 - 种子超出量（其旋转驱动最末节）
        _joint("J_F3_R", "右食指远节枢", "J_F2_R",
               -60.0 - f3r_excess, -60.0, 60.0,
               offset=[0.0, 14.0], radius=2.5, bone_width=3.6),
        _joint("J_F4_R", "右食指尖", "J_F3_R", 0.0, -50.0, 50.0,
               offset=[0.0, 12.0], radius=2.2, bone_width=3.2),
        # 左腿链
        _joint("J_KNEE_L", "左膝枢", "J_PELVIS", 12.0, -100.0, 100.0,
               offset=[-9.0, -30.0], radius=5.0, bone_width=9.0),
        _joint("J_ANK_L", "左踝枢", "J_KNEE_L", -8.0, -90.0, 90.0,
               offset=[0.0, -34.0], radius=4.0, bone_width=7.0),
        _joint("J_FOOT_L", "左脚尖", "J_ANK_L", 0.0, -45.0, 45.0,
               offset=[0.0, -12.0], radius=4.0, bone_width=6.0),
        # 右腿链；右踝越上界
        _joint("J_KNEE_R", "右膝枢", "J_PELVIS", -14.0, -100.0, 100.0,
               offset=[9.0, -30.0], radius=5.0, bone_width=9.0),
        _joint("J_ANK_R", "右踝枢", "J_KNEE_R",
               90.0 + ankr_excess, -90.0, 90.0,
               offset=[0.0, -34.0], radius=4.0, bone_width=7.0),
        _joint("J_FOOT_R", "右脚尖", "J_ANK_R", 0.0, -45.0, 45.0,
               offset=[0.0, -12.0], radius=4.0, bone_width=6.0),
    ]

    # ---- 灯幕平面：法向轻微倾斜（非零），栅格覆盖整个人偶 ----
    screen = {
        "origin": [0.0, 15.0, 0.0],
        "normal": [0.12, 0.08, 1.0],
        "grid": {
            "width_px": 240,
            "height_px": 200,
            "units_per_pixel": 1.5,
            "center_s": 0.0,
            "center_t": 5.0,
        },
        "regions": {"cols": 4, "rows": 3, "id_prefix": "REGION"},
    }

    # ---- 观众圈层节点：C0 的声誉/信任恰好锚定档位边界 80.0/0.80 ----
    circles = [
        {"id": "C0", "name": "核心票友圈",
         "initial_reputation": 80.0, "initial_trust": 0.80,
         "initial_delta": _f(rng.uniform(4.0, 6.0))},
        {"id": "C1", "name": "老观众圈",
         "initial_reputation": 76.0, "initial_trust": 0.82,
         "initial_delta": _f(rng.uniform(-5.0, -2.0))},
        {"id": "C2", "name": "社区邻里圈",
         "initial_reputation": 64.0, "initial_trust": 0.68,
         "initial_delta": _f(rng.uniform(-11.0, -8.0))},
        {"id": "C3", "name": "线上弹幕圈",
         "initial_reputation": 70.0, "initial_trust": 0.62,
         "initial_delta": _f(rng.uniform(9.0, 13.0))},
        {"id": "C4", "name": "外地巡演圈",
         "initial_reputation": 58.0, "initial_trust": 0.55,
         "initial_delta": _f(rng.uniform(-7.0, -4.0))},
        {"id": "C5", "name": "媒体评论圈",
         "initial_reputation": 86.0, "initial_trust": 0.78,
         "initial_delta": _f(rng.uniform(2.0, 4.0))},
    ]

    # ---- 圈间影响权重边（方向 = 口碑影响传播方向） ----
    edge_specs = [
        ("E1", "C0", "C1", 0.90),
        ("E2", "C0", "C3", 0.70),
        ("E3", "C1", "C2", 0.80),
        ("E4", "C1", "C4", 0.45),
        ("E5", "C3", "C2", 0.55),
        ("E6", "C3", "C5", 0.40),
        ("E7", "C2", "C4", 0.70),
        ("E8", "C5", "C4", 0.50),
        ("E9", "C2", "C3", 0.30),
    ]
    edges = [
        {"id": eid, "source": src, "target": tgt,
         "weight": round(_f(w * rng.uniform(0.95, 1.05)), 4)}
        for eid, src, tgt, w in edge_specs
    ]

    propagation = {
        "rounds": 4,
        "decay": 0.60,
        "trust_update_rate": 0.05,
        "trust_scale": 10.0,
        "trust_clip": [0.0, 1.0],
        "model": (
            "wave[k+1][v]=sum_{u->v} decay*weight*trust[u][k]*wave[u][k]; "
            "rep[k+1][v]=rep[k][v]+wave[k+1][v]; "
            "trust[k+1][v]=clip(trust[k][v]+rate*wave[k+1][v]/scale)"
        ),
    }

    negotiation_tiers = {
        "score_weights": {"reputation": 0.8, "trust": 0.2},
        "trust_scale": 100.0,
        "score_round_digits": 6,
        "boundaries": [60.0, 70.0, 80.0],
        "boundary_rule": "lower_inclusive_take_upper",
        "boundary_rule_desc": (
            "决策分值恰好等于边界 b 时，归入以 b 为下界的更高一档；"
            "即档位区间为 [b_k, b_{k+1})，最高档 [b_last, +∞)。"
        ),
        "tiers": [
            {"code": "T0", "label": "暂缓交涉", "min": 0.0, "max": 60.0},
            {"code": "T1", "label": "观察交涉", "min": 60.0, "max": 70.0},
            {"code": "T2", "label": "常规交涉", "min": 70.0, "max": 80.0},
            {"code": "T3", "label": "强化交涉", "min": 80.0, "max": None},
        ],
    }

    instructions = [
        {"id": "NEG-001", "title": "核心票友圈周末加场交涉",
         "circle_refs": ["C0"], "impact": 2.0},
        {"id": "NEG-002", "title": "社区邻里场票价与场次交涉",
         "circle_refs": ["C2"], "impact": -3.0},
        {"id": "NEG-003", "title": "线上弹幕平台联动交涉",
         "circle_refs": ["C3"], "impact": 4.0},
        {"id": "NEG-004", "title": "媒体评论圈采访档期交涉",
         "circle_refs": ["C5"], "impact": 0.0},
        {"id": "NEG-005", "title": "外地巡演圈跨城合作交涉",
         "circle_refs": ["C4"], "impact": -2.0},
    ]

    incremental_demo = {
        "instruction_id": "NEG-002",
        "field": "impact",
        "old_value": -3.0,
        "new_value": 12.0,
        "description": "调度员把社区场交涉指令的圈层冲击由 -3.0 调整为 +12.0",
    }

    return {
        "schema_version": SCHEMA_VERSION,
        "seed": int(seed),
        "generator": "shadow_rehearsal.sample_gen.generate_sample",
        "description": "皮影剧团数字彩排固定种子样本（关节/灯幕/圈层/指令）",
        "screen": screen,
        "joints": joints,
        "circles": circles,
        "edges": edges,
        "propagation": propagation,
        "negotiation_tiers": negotiation_tiers,
        "instructions": instructions,
        "incremental_demo": incremental_demo,
    }


def canonical_json(sample: dict[str, Any]) -> str:
    """逐字段稳定的 JSON 文本（用于种子复现比对）。"""
    return json.dumps(sample, ensure_ascii=False, indent=2, sort_keys=True)


def sample_sha256(sample: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json(sample).encode("utf-8")).hexdigest()


def default_sample_path(seed: int = DEFAULT_SEED) -> Path:
    return SAMPLES_DIR / f"shadow_sample_seed_{seed}.json"


def write_sample(sample: dict[str, Any], path: str | Path | None = None) -> Path:
    target = Path(path) if path is not None else default_sample_path(sample["seed"])
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(sample, ensure_ascii=False, indent=2, sort_keys=False) + "\n"
    target.write_text(payload, encoding="utf-8")
    return target


def load_sample(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))
