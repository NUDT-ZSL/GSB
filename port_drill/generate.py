"""Deterministic built-in sample generator.

The generator is the single source of the exercise scenario.  A fixed seed
drives the pseudo-random details (cable tension readings); the scenario
skeleton is scripted so that the sample deterministically covers:

* two cable-incident waves with interval merging,
* a second source fault on the vessel-track service,
* same-moment ``state_switch`` + ``recovery`` ordering,
* unrecognisable berth/state references (identifiability diagnostics),
* window start/end boundary samples,
* raw candidate conflicts of all four classified types.

Running ``python3 -m port_drill generate`` rewrites the three input files
byte-for-byte identically for a fixed ``plan.json`` seed.
"""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

from .config import Plan, write_json

DEFAULT_SEED = 20261203

REGIONS = [
    {"id": "berth", "name": "泊位作业区"},
    {"id": "mooring", "name": "缆绳系泊区"},
    {"id": "track", "name": "船舶航迹区"},
    {"id": "cargo", "name": "装卸作业区"},
    {"id": "utility", "name": "岸电保障区"},
]

BERTHS = [
    {
        "id": "B01",
        "name": "东港一号泊位",
        "geometry": {
            "length_m": 320.0,
            "berth_depth_m": 16.5,
            "beam_limit_m": 48.0,
            "coordinate_x": 120.0,
            "coordinate_y": 40.0,
        },
    },
    {
        "id": "B02",
        "name": "东港二号泊位",
        "geometry": {
            "length_m": 280.0,
            "berth_depth_m": 14.0,
            "beam_limit_m": 42.0,
            "coordinate_x": 120.0,
            "coordinate_y": 0.0,
        },
    },
    {
        "id": "B03",
        "name": "西港危险品泊位",
        "geometry": {
            "length_m": 240.0,
            "berth_depth_m": 12.5,
            "beam_limit_m": 36.0,
            "coordinate_x": -80.0,
            "coordinate_y": 20.0,
        },
    },
]

OPERATION_STATES = [
    {"id": "S_BERTHING", "name": "靠泊作业"},
    {"id": "S_MOORED_NIGHT", "name": "夜间系泊值守"},
    {"id": "S_LOADING", "name": "装船作业"},
    {"id": "S_UNLOADING", "name": "卸船作业"},
    {"id": "S_EMERGENCY_HOLD", "name": "应急暂停"},
    {"id": "S_DEPARTURE", "name": "离泊作业"},
]

SERVICES = [
    {
        "id": "cable_monitor",
        "name": "缆绳张力监测",
        "region": "mooring",
        "grade": 1,
        "criticality": "P1",
        "drill_phases": ["inject", "verify", "restore"],
        "owner_team": "缆绳监测班组",
    },
    {
        "id": "berth_plan",
        "name": "泊位计划",
        "region": "berth",
        "grade": 1,
        "criticality": "P1",
        "drill_phases": ["inject", "verify", "restore"],
        "owner_team": "泊位调度班组",
    },
    {
        "id": "vessel_track",
        "name": "船舶轨迹汇总",
        "region": "track",
        "grade": 2,
        "criticality": "P2",
        "drill_phases": ["inject", "verify", "restore"],
        "owner_team": "航迹值守班组",
    },
    {
        "id": "loading_instruction",
        "name": "装卸指令",
        "region": "cargo",
        "grade": 1,
        "criticality": "P1",
        "drill_phases": ["inject", "verify", "restore"],
        "owner_team": "装卸指挥班组",
    },
    {
        "id": "crane_dispatch",
        "name": "岸桥调度",
        "region": "cargo",
        "grade": 2,
        "criticality": "P2",
        "drill_phases": ["inject", "verify", "restore"],
        "owner_team": "岸桥调度班组",
    },
    {
        "id": "shore_power",
        "name": "岸电协同",
        "region": "utility",
        "grade": 3,
        "criticality": "P3",
        "drill_phases": ["inject", "verify", "restore"],
        "owner_team": "岸电保障班组",
    },
]

EDGES = [
    {
        "id": "E_CM_BP",
        "upstream": "cable_monitor",
        "downstream": "berth_plan",
        "weight": 1.0,
        "trigger": {
            "type": "upstream_outage_threshold",
            "threshold_ticks": 2,
        },
        "note": "缆绳监测失能持续 2 个逻辑时刻后，泊位计划失去可信系泊输入",
    },
    {
        "id": "E_VT_BP",
        "upstream": "vessel_track",
        "downstream": "berth_plan",
        "weight": 1.0,
        "trigger": {
            "type": "upstream_outage_threshold",
            "threshold_ticks": 2,
        },
        "note": "轨迹汇总失能持续 2 个逻辑时刻后，泊位计划无法校准船位",
    },
    {
        "id": "E_CM_LI",
        "upstream": "cable_monitor",
        "downstream": "loading_instruction",
        "weight": 1.0,
        "trigger": {
            "type": "upstream_outage_threshold",
            "threshold_ticks": 3,
        },
        "note": "缆绳失能持续 3 个逻辑时刻后，装卸指令暂停下发",
    },
    {
        "id": "E_BP_LI",
        "upstream": "berth_plan",
        "downstream": "loading_instruction",
        "weight": 1.0,
        "trigger": {
            "type": "upstream_outage_threshold",
            "threshold_ticks": 1,
        },
        "note": "泊位计划失能 1 个逻辑时刻后，装卸指令即失去排程依据",
    },
    {
        "id": "E_LI_CD",
        "upstream": "loading_instruction",
        "downstream": "crane_dispatch",
        "weight": 1.0,
        "trigger": {
            "type": "upstream_outage_threshold",
            "threshold_ticks": 2,
        },
        "note": "装卸指令失能持续 2 个逻辑时刻后，岸桥调度停摆",
    },
    {
        "id": "E_BP_CD",
        "upstream": "berth_plan",
        "downstream": "crane_dispatch",
        "weight": 1.0,
        "trigger": {
            "type": "upstream_outage_threshold",
            "threshold_ticks": 2,
        },
        "note": "泊位计划失能持续 2 个逻辑时刻后，岸桥作业面无法分配",
    },
    {
        "id": "E_BP_SP",
        "upstream": "berth_plan",
        "downstream": "shore_power",
        "weight": 1.0,
        "trigger": {
            "type": "upstream_outage_threshold",
            "threshold_ticks": 3,
        },
        "note": "泊位计划失能持续 3 个逻辑时刻后，岸电协同切换到应急模式",
    },
    {
        "id": "E_VT_LI",
        "upstream": "vessel_track",
        "downstream": "loading_instruction",
        "weight": 1.0,
        "trigger": {
            "type": "upstream_outage_threshold",
            "threshold_ticks": 4,
        },
        "note": "轨迹汇总失能持续 4 个逻辑时刻后，装卸指令停止引用船位",
    },
]

WINDOWS = [
    {"window_id": "W_CM", "service": "cable_monitor", "start": 8, "end": 22},
    {"window_id": "W_BP", "service": "berth_plan", "start": 10, "end": 26},
    {"window_id": "W_VT", "service": "vessel_track", "start": 6, "end": 20},
    {"window_id": "W_LI", "service": "loading_instruction", "start": 12, "end": 28},
    {"window_id": "W_CD", "service": "crane_dispatch", "start": 14, "end": 30},
    {"window_id": "W_SP", "service": "shore_power", "start": 9, "end": 21},
]

BOUNDARY_SAMPLES = [
    {
        "id": "BND-START-CM",
        "service": "cable_monitor",
        "time": 8,
        "boundary": "window_start",
        "case": "故障注入切换时刻恰好落在缆绳监测窗口开始时刻",
    },
    {
        "id": "BND-END-BP",
        "service": "berth_plan",
        "time": 26,
        "boundary": "window_end",
        "case": "故障注入切换时刻恰好落在泊位计划窗口结束时刻",
    },
    {
        "id": "BND-OUT-SP",
        "service": "shore_power",
        "time": 22,
        "boundary": "after_window_end",
        "case": "紧邻岸电协同窗口结束外侧 1 个逻辑时刻的对照样本",
    },
]


def build_registry(seed: int) -> dict[str, Any]:
    rng = random.Random(seed ^ 0x5EED)
    geometry_note = f"geometry_seed_draw={rng.randint(1000, 9999)}"
    return {
        "schema": "port-drill/dependency-registry@1",
        "seed": seed,
        "generator_note": "内置确定性生成器：泊位几何、作业状态目录、服务节点与依赖边登记",
        "geometry_seed_marker": geometry_note,
        "region_catalog": REGIONS,
        "berths": BERTHS,
        "operation_states": OPERATION_STATES,
        "services": SERVICES,
        "edges": EDGES,
    }


def _tension(rng: random.Random, low: float = 1.45, high: float = 2.45) -> float:
    return round(rng.uniform(low, high), 2)


def build_events(seed: int) -> dict[str, Any]:
    rng = random.Random(seed ^ 0x0E7E)
    events = [
        {
            "id": "EVT-ST-01",
            "time": 3,
            "kind": "state_switch",
            "berth_id": "B01",
            "state_id": "S_MOORED_NIGHT",
            "from_state_id": "S_LOADING",
            "target_service": "berth_plan",
            "effect": "none",
            "description": "东港一号泊位装船结束，船岸作业由装船切换为夜间系泊值守",
        },
        {
            "id": "EVT-ALM-01",
            "time": 4,
            "kind": "cable_alarm",
            "berth_id": "B01",
            "state_id": "S_MOORED_NIGHT",
            "cable_id": "C-B01-02",
            "tension_ratio": _tension(rng),
            "target_service": "cable_monitor",
            "effect": "disable",
            "description": "夜间缆绳张力超限报警，缆绳监测服务失能（第一波）",
        },
        {
            "id": "EVT-ST-02",
            "time": 5,
            "kind": "state_switch",
            "berth_id": "B01",
            "state_id": "S_EMERGENCY_HOLD",
            "from_state_id": "S_MOORED_NIGHT",
            "target_service": "cable_monitor",
            "effect": "none",
            "description": "张力报警触发船岸作业状态切换为应急暂停",
        },
        {
            "id": "EVT-ST-10",
            "time": 10,
            "kind": "state_switch",
            "berth_id": "B03",
            "state_id": "S_DEPARTURE",
            "from_state_id": "S_MOORED_NIGHT",
            "target_service": "vessel_track",
            "effect": "disable",
            "description": "西港危险品泊位离泊状态切换，船舶轨迹融合链路中断，轨迹汇总失能",
        },
        {
            "id": "EVT-ST-05",
            "time": 12,
            "kind": "state_switch",
            "berth_id": "B01",
            "state_id": "S_MOORED_NIGHT",
            "from_state_id": "S_EMERGENCY_HOLD",
            "target_service": "cable_monitor",
            "effect": "none",
            "description": "张力回落，应急暂停切回夜间系泊值守（同一时刻先于恢复事件处理）",
        },
        {
            "id": "EVT-RCV-01",
            "time": 12,
            "kind": "recovery",
            "berth_id": "B01",
            "state_id": "S_MOORED_NIGHT",
            "cable_id": "C-B01-02",
            "tension_ratio": _tension(rng, 0.7, 1.05),
            "target_service": "cable_monitor",
            "effect": "recover",
            "description": "缆绳张力恢复正常，缆绳监测解除失能",
        },
        {
            "id": "EVT-RCV-02",
            "time": 13,
            "kind": "recovery",
            "berth_id": "B03",
            "state_id": "S_DEPARTURE",
            "target_service": "vessel_track",
            "effect": "recover",
            "description": "轨迹融合链路恢复，船舶轨迹汇总解除失能并带动下游恢复",
        },
        {
            "id": "EVT-DIAG-01",
            "time": 15,
            "kind": "cable_alarm",
            "berth_id": "B99",
            "state_id": "S_MOORED_NIGHT",
            "cable_id": "C-B99-01",
            "tension_ratio": _tension(rng),
            "target_service": "cable_monitor",
            "effect": "disable",
            "description": "引用了依赖图中不存在的泊位 B99，应输出可识别性诊断并中止本事件",
        },
        {
            "id": "EVT-DIAG-02",
            "time": 16,
            "kind": "state_switch",
            "berth_id": "B02",
            "state_id": "S_GHOST_STATE",
            "from_state_id": "S_MOORED_NIGHT",
            "target_service": "berth_plan",
            "effect": "none",
            "description": "引用了状态目录中不存在的作业状态 S_GHOST_STATE，应诊断并中止本事件",
        },
        {
            "id": "EVT-ALM-03",
            "time": 18,
            "kind": "cable_alarm",
            "berth_id": "B01",
            "state_id": "S_EMERGENCY_HOLD",
            "cable_id": "C-B01-01",
            "tension_ratio": _tension(rng),
            "target_service": "cable_monitor",
            "effect": "disable",
            "description": "二号缆绳张力再次超限（第二波），缆绳监测再次失能",
        },
        {
            "id": "EVT-ST-20",
            "time": 20,
            "kind": "state_switch",
            "berth_id": "B01",
            "state_id": "S_EMERGENCY_HOLD",
            "from_state_id": "S_MOORED_NIGHT",
            "target_service": "berth_plan",
            "effect": "none",
            "description": "第二波报警触发应急暂停状态切换",
        },
        {
            "id": "EVT-RCV-03",
            "time": 24,
            "kind": "recovery",
            "berth_id": "B01",
            "state_id": "S_MOORED_NIGHT",
            "cable_id": "C-B01-01",
            "tension_ratio": _tension(rng, 0.7, 1.05),
            "target_service": "cable_monitor",
            "effect": "recover",
            "description": "第二波缆绳张力恢复，全链路逐级恢复",
        },
    ]
    return {
        "schema": "port-drill/cable-events@1",
        "seed": seed,
        "time_unit": "logical_tick",
        "ordering_rule": "同一时刻先 state_switch 后 recovery；同类型按事件 id 字典序",
        "events": events,
    }


def build_windows(seed: int) -> dict[str, Any]:
    return {
        "schema": "port-drill/window-constraints@1",
        "seed": seed,
        "boundary_policy": "closed_inclusive",
        "windows": WINDOWS,
        "boundary_samples": BOUNDARY_SAMPLES,
    }


def _step(
    step_no: int,
    step_id: str,
    service: str,
    phase: str,
    requested_time: int,
    duration: int,
    note: str,
) -> dict[str, Any]:
    return {
        "step_no": step_no,
        "step_id": step_id,
        "service": service,
        "phase": phase,
        "requested_time": requested_time,
        "duration_ticks": duration,
        "note": note,
    }


def build_candidate_groups(seed: int) -> list[dict[str, Any]]:
    """Construct the two seed-declared fault-injection candidate sequences.

    The construction uses a seeded RNG for incidental duration jitter on the
    non-anchored steps; the conflict-coverage anchors are fixed so the
    classification demo is stable for the declared seed.
    """
    alpha_rng = random.Random(seed + 7101)
    beta_rng = random.Random(seed + 9202)

    def dur(rng: random.Random, forced: int | None = None) -> int:
        return forced if forced is not None else rng.randint(2, 4)

    alpha_steps = [
        _step(1, "ALPHA-CM-INJ", "cable_monitor", "inject", 8, dur(alpha_rng, 3),
              "锚点：请求时刻等于缆绳监测窗口起点 8（边界样本）"),
        _step(2, "ALPHA-CM-VER", "cable_monitor", "verify", 9, dur(alpha_rng, 4),
              "与 #1 同服务动作区间重叠 2 个逻辑时刻"),
        _step(3, "ALPHA-CM-RES", "cable_monitor", "restore", 16, dur(alpha_rng),
              "缆绳监测注入后恢复相位"),
        _step(4, "ALPHA-BP-INJ", "berth_plan", "inject", 22, dur(alpha_rng, 3),
              "泊位计划注入（其时刻晚于下游 LI/SP 的请求时刻，制造依赖逆序）"),
        _step(5, "ALPHA-VT-INJ", "vessel_track", "inject", 13, dur(alpha_rng, 2),
              "轨迹汇总注入，请求时刻恰为窗口中心 13"),
        _step(6, "ALPHA-LI-INJ", "loading_instruction", "inject", 13, dur(alpha_rng, 3),
              "装卸指令请求时刻早于上游泊位计划 #4（E_BP_LI 逆序 9 步）"),
        _step(7, "ALPHA-CD-INJ", "crane_dispatch", "inject", 33, dur(alpha_rng, 4),
              "请求时刻 33 晚于岸桥调度窗口结束 30（越窗结束 3 步）"),
        _step(8, "ALPHA-SP-INJ", "shore_power", "inject", 5, dur(alpha_rng, 2),
              "请求时刻 5 早于岸电协同窗口起点 9（越窗开始 4 步），且晚于……早于上游 BP"),
    ]
    beta_steps = [
        _step(1, "BETA-BP-INJ", "berth_plan", "inject", 26, dur(beta_rng, 3),
              "锚点：请求时刻等于泊位计划窗口结束 26（边界样本）"),
        _step(2, "BETA-CM-INJ", "cable_monitor", "inject", 18, dur(beta_rng, 3),
              "缆绳监测注入"),
        _step(3, "BETA-CM-VER", "cable_monitor", "verify", 15, dur(beta_rng, 2),
              "验证相位请求时刻早于注入（同服务相位逆序 3 步）"),
        _step(4, "BETA-CM-RES", "cable_monitor", "restore", 12, dur(beta_rng, 2),
              "恢复相位请求时刻早于验证（同服务相位逆序 3 步）"),
        _step(5, "BETA-LI-INJ", "loading_instruction", "inject", 20, dur(beta_rng, 3),
              "装卸指令注入，请求时刻恰为窗口中心 20"),
        _step(6, "BETA-LI-VER", "loading_instruction", "verify", 10, dur(beta_rng, 2),
              "验证请求时刻 10 早于窗口起点 12（越窗开始 2 步）且晚于……早于注入相位"),
        _step(7, "BETA-CD-INJ", "crane_dispatch", "inject", 24, dur(beta_rng, 4),
              "岸桥调度注入，动作区间 [24,28)"),
        _step(8, "BETA-CD-VER", "crane_dispatch", "verify", 25, dur(beta_rng, 3),
              "验证动作区间 [25,28) 与 #7 重叠 3 个逻辑时刻"),
    ]
    return [
        {
            "id": "alpha",
            "label": "全链路覆盖·依赖顺推",
            "strategy": "topo_full",
            "seed_salt": 7101,
            "generation": "seeded_anchor_construction",
            "coverage_note": "覆盖全部 6 个受影响服务，按依赖图顺推组织注入",
            "steps": alpha_steps,
        },
        {
            "id": "beta",
            "label": "高等级聚焦·分级注入",
            "strategy": "grade_focused",
            "seed_salt": 9202,
            "generation": "seeded_anchor_construction",
            "coverage_note": "聚焦 P1/P2 高等级服务（4 个），按业务等级组织候选序列",
            "steps": beta_steps,
        },
    ]


def build_plan_document(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    return {
        "schema": "port-drill/plan@1",
        "title": "夜间缆绳张力报警跨区作业演练编排内核",
        "seed": seed,
        "logical_step": 1,
        "time_unit": "logical_tick",
        "generator": {
            "module": "port_drill.generate",
            "algorithm": "random.Random(seed + salt)",
            "description": "样本由内置确定性生成器按固定种子生成，不读取外部数据集或网络",
        },
        "paths": {
            "dependency_registry": "data/dependency_registry.json",
            "cable_events": "data/cable_events.json",
            "window_constraints": "data/window_constraints.json",
            "output_dir": "output",
        },
        "event_order": [
            {"kind": "state_switch", "rank": 0, "label": "船岸作业状态切换事件"},
            {"kind": "cable_alarm", "rank": 1, "label": "缆绳张力报警事件"},
            {"kind": "recovery", "rank": 2, "label": "恢复事件"},
        ],
        "window_policy": {
            "boundary": "closed_inclusive",
            "interpretation": "切换时刻 t 满足 start <= t <= end 即落在窗口内；t==start/end 不算越窗",
            "center_rule": "floor_midpoint",
            "center_formula": "(start + end) // 2",
        },
        "propagation": {
            "threshold_rule": "elapsed_ge_threshold",
            "interpretation": "上游自本次失能起点起经过的逻辑时刻数 t - since >= threshold_ticks 时沿边传播",
            "default_threshold_ticks": 2,
            "recovery_rule": "当服务的直接故障解除且全部入边触发条件均不成立时恢复",
        },
        "solver": {
            "placement": "center_anchor_then_precedence_propagate",
            "ordering": "Kahn 拓扑排序，就绪节点按候选步骤号稳定选取",
            "phase_gap": "predecessor_duration",
            "cross_edge_gap_ticks": 0,
            "target_time": "window_center",
        },
        "scoring": {
            "weights": {
                "downtime": 0.35,
                "coverage": 0.35,
                "switch_success": 0.30,
            },
            "downtime": {
                "reference_ticks": 60,
                "direction": "lower_is_better",
                "formula": "downtime_score = max(0, 1 - total_merged_span_ticks / reference_ticks)",
            },
            "coverage": {
                "service_weight": 0.6,
                "edge_weight": 0.4,
                "grade_factor": {"1": 1.5, "2": 1.0, "3": 0.7},
                "formula": "coverage_score = service_weight * affected_services/total_services "
                "+ edge_weight * weighted_reachable_edges/weighted_all_edges",
            },
            "switch_success": {
                "center_tolerance_ticks": 0,
                "formula": "success_score = center_hit_steps / total_steps",
            },
            "priority": {
                "formula": "priority = grade_factor(grade) * (1 + service_merged_span_ticks) "
                "* (1 + downstream_edge_count)",
                "tie_break": ["priority_desc", "grade_asc", "service_id_asc"],
            },
            "group_tie_break": ["total_score_desc", "success_score_desc", "group_id_asc"],
        },
        "candidate_sequences": {
            "description": "固定种子生成的两组故障注入候选序列，plan 声明其完整步骤",
            "groups": build_candidate_groups(seed),
        },
    }


def write_plan_document(root: str | Path, seed: int = DEFAULT_SEED) -> Path:
    root = Path(root)
    return write_json(root / "plan.json", build_plan_document(seed))


def generate_input_files(plan: Plan) -> dict[str, Path]:
    """(Re)write the three input files declared by ``plan.paths``."""
    seed = plan.seed
    outputs = {
        "dependency_registry": write_json(plan.resolve("dependency_registry"), build_registry(seed)),
        "cable_events": write_json(plan.resolve("cable_events"), build_events(seed)),
        "window_constraints": write_json(plan.resolve("window_constraints"), build_windows(seed)),
    }
    return outputs


def ensure_sample_inputs(plan: Plan) -> dict[str, Path]:
    """Generate any missing declared input file; return all input paths."""
    paths = {
        "dependency_registry": plan.resolve("dependency_registry"),
        "cable_events": plan.resolve("cable_events"),
        "window_constraints": plan.resolve("window_constraints"),
    }
    missing = [key for key, path in paths.items() if not path.is_file()]
    if missing:
        generated = generate_input_files(plan)
        paths.update(generated)
    return paths
