"""固定种子样本生成器。

产出（全部在仓库内、纯标准库、离线）：
- data/input/ 下 9 个输入 JSON：终端台账、通道目录、订阅关系、依赖拓扑、
  展项台账、统一逻辑时刻事件流（确认/状态/照度）、变更声明（含策略与回滚剧本）、
  历史变更记录、无变更注入独立推演的基准快照；
- data/ground_truth.json：内嵌真值（脚本化终端真相 + oracle 独立重算的
  风险 / 回滚 / 审批真值 + 预期监控清单）。

同一 seed 重复生成逐字节一致。
"""

from __future__ import annotations

import os
import random
from typing import Any

from .jsonio import write_json
from .oracle import (
    compute_approval_truth,
    compute_risk_truth,
    compute_rollback_truth,
    compute_terminal_truth,
)
from .rules import DEFAULT_POLICY

SEED = 20261205
ISSUED_AT = 3600
STATE_HORIZON = 8800
MEAS_DT = 600
MEAS_COUNT = 12
NOISE_REL = 0.005

# 通道新档相对基准档比例（变更参数）
CHANNEL_RATIO: dict[str, float] = {
    "CH_A1": 0.60,
    "CH_A2": 1.25,
    "CH_AUX-A": 1.25,  # 经 CH_A2 下游中继派生（edge level_ratio_after）
    "CH_B1": 0.55,
    "CH_B2": 0.85,
    "CH_C1": 1.10,
    "CH_C2": 0.92,
    "CH_LEGACY": 0.40,
}

CHANNELS: list[dict[str, Any]] = [
    {"channel_id": "CH-A-CTRL", "name": "A区控制通道", "zone": "ZONE_A",
     "baseline_version": "v3", "active": True},
    {"channel_id": "CH_A1", "name": "序厅主屏调光通道", "zone": "ZONE_A",
     "baseline_version": "v12", "active": True},
    {"channel_id": "CH_A2", "name": "序厅光影调光通道", "zone": "ZONE_A",
     "baseline_version": "v08", "active": True},
    {"channel_id": "CH_AUX-A", "name": "序厅辅助下游通道", "zone": "ZONE_A",
     "baseline_version": "v1", "active": True},
    {"channel_id": "CH_B1", "name": "沉浸厅主环幕调光通道", "zone": "ZONE_B",
     "baseline_version": "v20", "active": True},
    {"channel_id": "CH_B2", "name": "沉浸厅顶光调光通道", "zone": "ZONE_B",
     "baseline_version": "v11", "active": True},
    {"channel_id": "CH_C1", "name": "尾厅序章墙调光通道", "zone": "ZONE_C",
     "baseline_version": "v05", "active": True},
    {"channel_id": "CH_C2", "name": "尾厅终章穹顶调光通道", "zone": "ZONE_C",
     "baseline_version": "v03", "active": True},
    {"channel_id": "CH_LEGACY", "name": "尾厅 legacy 调光通道（已停用）", "zone": "ZONE_C",
     "baseline_version": "v02", "active": False, "retired_at_tick": 3000},
]

# terminal_id, name, zone, role, period, subscribed channels, status phase, status stop
TERMINALS: list[tuple[Any, ...]] = [
    ("LT-A-CTRL", "A区控制中继", "ZONE_A", "controller", 300, ["CH-A-CTRL"], 10, None),
    ("LT-A01", "序厅主屏灯具A01", "ZONE_A", "lamp", 600, ["CH_A1"], 137, None),
    ("LT-A02", "序厅光影灯具A02", "ZONE_A", "lamp", 600, ["CH_A2"], 211, None),
    ("LT-A03", "序厅光影灯具A03", "ZONE_A", "lamp", 900, ["CH_A2"], 307, None),
    ("LT-A04", "序厅互动地幕灯具A04", "ZONE_A", "lamp", 1800, ["CH_A2"], 300, None),
    ("LT-A05", "序厅主屏灯具A05", "ZONE_A", "lamp", 600, ["CH_A1"], 470, 4800),
    ("LT-A06", "序厅辅助通道灯具A06", "ZONE_A", "lamp", 700, ["CH_AUX-A"], 419, None),
    ("LT-B00", "沉浸厅总线中继B00", "ZONE_B", "bus_relay", 300, ["CH_B2"], 250, 4300),
    ("LT-B01", "沉浸厅主环幕灯具B01", "ZONE_B", "lamp", 600, ["CH_B1"], 91, None),
    ("LT-B02", "沉浸厅主环幕灯具B02", "ZONE_B", "lamp", 600, ["CH_B1"], 241, None),
    ("LT-B03", "沉浸厅顶光阵列灯具B03", "ZONE_B", "lamp", 900, ["CH_B2"], 523, None),
    ("LT-B04", "沉浸厅顶光阵列灯具B04", "ZONE_B", "lamp", 600, ["CH_B2"], 37, None),
    ("LT-C01", "尾厅序章墙灯具C01", "ZONE_C", "lamp", 600, ["CH_C1"], 173, None),
    ("LT-C02", "尾厅终章穹顶灯具C02", "ZONE_C", "lamp", 900, ["CH_C2"], 61, None),
    ("LT-LG01", "尾厅 legacy 灯具LG01", "ZONE_C", "legacy_lamp", 600, ["CH_LEGACY"], 200, 3000),
]

# exhibit_id, name, zone, baseline_lux, deps[(tid,cid,weight)]
EXHIBITS: list[tuple[Any, ...]] = [
    ("EX-A1", "序厅·主屏叙事展项", "ZONE_A", 700.0,
     [("LT-A01", "CH_A1", 0.45), ("LT-A05", "CH_A1", 0.40), ("LT-A02", "CH_A2", 0.15)]),
    ("EX-A2", "序厅·光影长廊", "ZONE_A", 560.0,
     [("LT-A02", "CH_A2", 0.50), ("LT-A03", "CH_A2", 0.50)]),
    ("EX-A3", "序厅·互动地幕", "ZONE_A", 420.0,
     [("LT-A04", "CH_A2", 0.40), ("LT-A06", "CH_AUX-A", 0.20), ("LT-A01", "CH_A1", 0.40)]),
    ("EX-B1", "沉浸厅·主环幕", "ZONE_B", 650.0,
     [("LT-B01", "CH_B1", 0.60), ("LT-B02", "CH_B1", 0.40)]),
    ("EX-B2", "沉浸厅·顶光阵列", "ZONE_B", 520.0,
     [("LT-B01", "CH_B1", 0.20), ("LT-B00", "CH_B2", 0.15),
      ("LT-B03", "CH_B2", 0.45), ("LT-B04", "CH_B2", 0.20)]),
    ("EX-B3", "沉浸厅·地屏通道", "ZONE_B", 480.0,
     [("LT-B04", "CH_B2", 0.60), ("LT-B02", "CH_B1", 0.40)]),
    ("EX-C1", "尾厅·序章墙", "ZONE_C", 400.0,
     [("LT-C01", "CH_C1", 1.00)]),
    ("EX-C2", "尾厅·终章穹顶", "ZONE_C", 360.0,
     [("LT-C02", "CH_C2", 0.70), ("LT-LG01", "CH_LEGACY", 0.30)]),
]

CHANNEL_DEPENDENCIES = [
    {"from_channel": "CH_A2", "to_channel": "CH_AUX-A", "relation": "downstream_relay",
     "scale": 1.0, "to_version_after": "v2", "level_ratio_after": 1.25},
]

TERMINAL_LINKS = [
    {"from_terminal": "LT-A-CTRL", "to_terminal": "LT-A01", "relation": "gateway_relay"},
    {"from_terminal": "LT-A-CTRL", "to_terminal": "LT-A02", "relation": "gateway_relay"},
    {"from_terminal": "LT-B00", "to_terminal": "LT-B03", "relation": "bus_relay"},
]

# 前向确认脚本：(time, terminal_id, channel_id|None, config_version)
FORWARD_CONFIRMS = [
    (4020, "LT-A06", "CH_AUX-A", "v2"),
    (4050, "LT-A-CTRL", None, "v8"),
    (4180, "LT-A05", "CH_A1", "v13"),
    (4250, "LT-C01", "CH_C1", "v06"),
    (4290, "LT-A01", "CH_A1", "v13"),
    (4400, "LT-B01", "CH_B1", "v21"),
    (4700, "LT-A02", "CH_A2", "v09"),
    (4780, "LT-B04", "CH_B2", "v12"),
    (5000, "LT-B02", "CH_B1", "v21"),
    (5600, "LT-C02", "CH_C2", "v04"),
]

# 回滚确认脚本：(step_id, time, terminal_id, channel_id|None, restore_version)
ROLLBACK_CONFIRMS = [
    ("RB1", 12740, "LT-A-CTRL", None, "v7"),
    ("RB2", 12860, "LT-B00", None, "v4"),
    ("RB2", 12980, "LT-B00", "CH_B2", "v11"),
    ("RB3", 13120, "LT-A01", "CH_A1", "v12"),
    ("RB4", 13240, "LT-A05", "CH_A1", "v12"),
    ("RB5", 13360, "LT-B03", "CH_B2", "v11"),
    ("RB6", 13420, "LT-B01", "CH_B1", "v20"),
    ("RB7", 13520, "LT-A06", "CH_AUX-A", "v1"),
    ("RB8", 13620, "LT-B02", "CH_B1", "v20"),
    ("RB9", 13740, "LT-B04", "CH_B2", "v11"),
    ("RB10", 13820, "LT-C01", "CH_C1", "v05"),
    ("RB11", 13940, "LT-C02", "CH_C2", "v03"),
    ("RB12", 14020, "LT-A03", "CH_A2", "v08"),
    ("RB13", 14120, "LT-A04", "CH_A2", "v08"),
    # RB14 LT-A02 无回滚确认（超时残留）；RB15 LT-LG01 通道不存在（失败）
]

ROLLBACK_STEPS = [
    {"step_no": 1, "step_id": "RB1", "at_tick": 12600, "depends_on": [],
     "title": "回滚 A 区控制中继 LT-A-CTRL 配置版本",
     "bindings": [{"terminal_id": "LT-A-CTRL", "channel_id": None,
                   "changed_version": "v8", "baseline_version": "v7", "restore_version": "v7"}]},
    {"step_no": 2, "step_id": "RB2", "at_tick": 12700, "depends_on": [],
     "title": "回滚沉浸厅总线中继 LT-B00 固件与 CH_B2 档位",
     "bindings": [
         {"terminal_id": "LT-B00", "channel_id": None,
          "changed_version": "v5", "baseline_version": "v4", "restore_version": "v4"},
         {"terminal_id": "LT-B00", "channel_id": "CH_B2",
          "changed_version": "v12", "baseline_version": "v11", "restore_version": "v11"},
     ]},
    {"step_no": 3, "step_id": "RB3", "at_tick": 12900, "depends_on": ["RB1"],
     "title": "回滚 LT-A01 / CH_A1 至 v12",
     "bindings": [{"terminal_id": "LT-A01", "channel_id": "CH_A1",
                   "changed_version": "v13", "baseline_version": "v12", "restore_version": "v12"}]},
    {"step_no": 4, "step_id": "RB4", "at_tick": 13000, "depends_on": ["RB1"],
     "title": "回滚 LT-A05 / CH_A1 至 v12",
     "bindings": [{"terminal_id": "LT-A05", "channel_id": "CH_A1",
                   "changed_version": "v13", "baseline_version": "v12", "restore_version": "v12"}]},
    {"step_no": 5, "step_id": "RB5", "at_tick": 13100, "depends_on": ["RB2"],
     "title": "经已回滚中继回滚 LT-B03 / CH_B2 至 v11",
     "bindings": [{"terminal_id": "LT-B03", "channel_id": "CH_B2",
                   "changed_version": "v12", "baseline_version": "v11", "restore_version": "v11"}]},
    {"step_no": 6, "step_id": "RB6", "at_tick": 13200, "depends_on": [],
     "title": "回滚 LT-B01 / CH_B1 至 v20",
     "bindings": [{"terminal_id": "LT-B01", "channel_id": "CH_B1",
                   "changed_version": "v21", "baseline_version": "v20", "restore_version": "v20"}]},
    {"step_no": 7, "step_id": "RB7", "at_tick": 13300, "depends_on": [],
     "title": "回滚间接下游 LT-A06 / CH_AUX-A 至 v1",
     "bindings": [{"terminal_id": "LT-A06", "channel_id": "CH_AUX-A",
                   "changed_version": "v2", "baseline_version": "v1", "restore_version": "v1"}]},
    {"step_no": 8, "step_id": "RB8", "at_tick": 13400, "depends_on": ["RB6"],
     "title": "回滚 LT-B02 / CH_B1 至 v20",
     "bindings": [{"terminal_id": "LT-B02", "channel_id": "CH_B1",
                   "changed_version": "v21", "baseline_version": "v20", "restore_version": "v20"}]},
    {"step_no": 9, "step_id": "RB9", "at_tick": 13500, "depends_on": [],
     "title": "回滚 LT-B04 / CH_B2 至 v11",
     "bindings": [{"terminal_id": "LT-B04", "channel_id": "CH_B2",
                   "changed_version": "v12", "baseline_version": "v11", "restore_version": "v11"}]},
    {"step_no": 10, "step_id": "RB10", "at_tick": 13600, "depends_on": [],
     "title": "回滚 LT-C01 / CH_C1 至 v05",
     "bindings": [{"terminal_id": "LT-C01", "channel_id": "CH_C1",
                   "changed_version": "v06", "baseline_version": "v05", "restore_version": "v05"}]},
    {"step_no": 11, "step_id": "RB11", "at_tick": 13700, "depends_on": [],
     "title": "回滚 LT-C02 / CH_C2 至 v03",
     "bindings": [{"terminal_id": "LT-C02", "channel_id": "CH_C2",
                   "changed_version": "v04", "baseline_version": "v03", "restore_version": "v03"}]},
    {"step_no": 12, "step_id": "RB12", "at_tick": 13800, "depends_on": [],
     "title": "回滚 LT-A03 / CH_A2 至 v08（前向已超时未生效）",
     "bindings": [{"terminal_id": "LT-A03", "channel_id": "CH_A2",
                   "changed_version": "v09", "baseline_version": "v08", "restore_version": "v08"}]},
    {"step_no": 13, "step_id": "RB13", "at_tick": 13900, "depends_on": [],
     "title": "回滚 LT-A04 / CH_A2 至 v08（评估时仍未确认）",
     "bindings": [{"terminal_id": "LT-A04", "channel_id": "CH_A2",
                   "changed_version": "v09", "baseline_version": "v08", "restore_version": "v08"}]},
    {"step_no": 14, "step_id": "RB14", "at_tick": 14000, "depends_on": ["RB1"],
     "title": "回滚 LT-A02 / CH_A2 至 v08（无回滚确认，预期超时残留）",
     "bindings": [{"terminal_id": "LT-A02", "channel_id": "CH_A2",
                   "changed_version": "v09", "baseline_version": "v08", "restore_version": "v08"}]},
    {"step_no": 15, "step_id": "RB15", "at_tick": 14100, "depends_on": [],
     "title": "回滚 LT-LG01 / CH_LEGACY（通道已停用，预期通道不存在失败）",
     "bindings": [{"terminal_id": "LT-LG01", "channel_id": "CH_LEGACY",
                   "changed_version": "v03", "baseline_version": "v02", "restore_version": "v02"}]},
]

HISTORY_RECORDS = [
    {"record_id": "H-01", "change_id": "CHG-HIST-A-01", "occurred_tick": 200000, "zone": "ZONE_A",
     "change_type": "dimming_reparam", "terminal_total": 12, "confirmed_count": 10,
     "nonconfirm_count": 1, "failed_count": 1, "affected_exhibit_count": 6, "deviated_exhibit_count": 1},
    {"record_id": "H-02", "change_id": "CHG-HIST-A-02", "occurred_tick": 200100, "zone": "ZONE_A",
     "change_type": "dimming_reparam", "terminal_total": 10, "confirmed_count": 9,
     "nonconfirm_count": 1, "failed_count": 0, "affected_exhibit_count": 5, "deviated_exhibit_count": 1},
    {"record_id": "H-03", "change_id": "CHG-HIST-B-01", "occurred_tick": 200200, "zone": "ZONE_B",
     "change_type": "dimming_reparam", "terminal_total": 8, "confirmed_count": 5,
     "nonconfirm_count": 2, "failed_count": 1, "affected_exhibit_count": 4, "deviated_exhibit_count": 3},
    {"record_id": "H-04", "change_id": "CHG-HIST-B-02", "occurred_tick": 200300, "zone": "ZONE_B",
     "change_type": "dimming_reparam", "terminal_total": 9, "confirmed_count": 6,
     "nonconfirm_count": 2, "failed_count": 1, "affected_exhibit_count": 5, "deviated_exhibit_count": 3},
    {"record_id": "H-05", "change_id": "CHG-HIST-C-01", "occurred_tick": 200400, "zone": "ZONE_C",
     "change_type": "dimming_reparam", "terminal_total": 6, "confirmed_count": 6,
     "nonconfirm_count": 0, "failed_count": 0, "affected_exhibit_count": 3, "deviated_exhibit_count": 0},
    {"record_id": "H-06", "change_id": "CHG-HIST-C-02", "occurred_tick": 200500, "zone": "ZONE_C",
     "change_type": "dimming_reparam", "terminal_total": 7, "confirmed_count": 6,
     "nonconfirm_count": 1, "failed_count": 0, "affected_exhibit_count": 3, "deviated_exhibit_count": 1},
    {"record_id": "H-07", "change_id": "CHG-HIST-A-03", "occurred_tick": 200600, "zone": "ZONE_A",
     "change_type": "scene_switch", "terminal_total": 8, "confirmed_count": 7,
     "nonconfirm_count": 1, "failed_count": 0, "affected_exhibit_count": 4, "deviated_exhibit_count": 1},
    {"record_id": "H-08", "change_id": "CHG-HIST-B-03", "occurred_tick": 200700, "zone": "ZONE_B",
     "change_type": "scene_switch", "terminal_total": 7, "confirmed_count": 6,
     "nonconfirm_count": 0, "failed_count": 1, "affected_exhibit_count": 4, "deviated_exhibit_count": 2},
    {"record_id": "H-09", "change_id": "CHG-HIST-C-03", "occurred_tick": 200800, "zone": "ZONE_C",
     "change_type": "scene_switch", "terminal_total": 5, "confirmed_count": 5,
     "nonconfirm_count": 0, "failed_count": 0, "affected_exhibit_count": 2, "deviated_exhibit_count": 0},
    {"record_id": "H-10", "change_id": "CHG-HIST-A-04", "occurred_tick": 200900, "zone": "ZONE_A",
     "change_type": "channel_firmware", "terminal_total": 6, "confirmed_count": 5,
     "nonconfirm_count": 1, "failed_count": 0, "affected_exhibit_count": 3, "deviated_exhibit_count": 0},
    {"record_id": "H-11", "change_id": "CHG-HIST-B-04", "occurred_tick": 201000, "zone": "ZONE_B",
     "change_type": "channel_firmware", "terminal_total": 9, "confirmed_count": 7,
     "nonconfirm_count": 1, "failed_count": 1, "affected_exhibit_count": 5, "deviated_exhibit_count": 2},
    {"record_id": "H-12", "change_id": "CHG-HIST-C-04", "occurred_tick": 201100, "zone": "ZONE_C",
     "change_type": "scene_switch", "terminal_total": 6, "confirmed_count": 6,
     "nonconfirm_count": 0, "failed_count": 0, "affected_exhibit_count": 3, "deviated_exhibit_count": 0},
]

# 脚本化终端真相（场景注入意图；生成时与 oracle 独立重算互相印证）
EXPECTED_TERMINAL_TRUTH: dict[str, dict[str, Any]] = {
    "LT-A-CTRL": {"state": "confirmed", "reason_code": "CONFIRMED_APPLIED", "decision_tick": 4050},
    "LT-A01": {"state": "confirmed", "reason_code": "CONFIRMED_APPLIED", "decision_tick": 4290},
    "LT-A02": {"state": "confirmed", "reason_code": "CONFIRMED_APPLIED", "decision_tick": 4700},
    "LT-A03": {"state": "propagation_failed", "reason_code": "FAIL_CONFIRM_TIMEOUT", "decision_tick": 6300},
    "LT-A04": {"state": "unconfirmed", "reason_code": "PENDING_CONFIRM", "decision_tick": 8800},
    "LT-A05": {"state": "stale", "reason_code": "STALE_REPORT_EXPIRED", "decision_tick": 5870},
    "LT-A06": {"state": "confirmed", "reason_code": "CONFIRMED_APPLIED", "decision_tick": 4020},
    "LT-B00": {"state": "propagation_failed", "reason_code": "FAIL_CONFIRM_TIMEOUT", "decision_tick": 4500},
    "LT-B01": {"state": "confirmed", "reason_code": "CONFIRMED_APPLIED", "decision_tick": 4400},
    "LT-B02": {"state": "confirmed", "reason_code": "CONFIRMED_APPLIED", "decision_tick": 5000},
    "LT-B03": {"state": "propagation_failed", "reason_code": "FAIL_UPSTREAM_UNCONFIRMED", "decision_tick": 6300},
    "LT-B04": {"state": "confirmed", "reason_code": "CONFIRMED_APPLIED", "decision_tick": 4780},
    "LT-C01": {"state": "confirmed", "reason_code": "CONFIRMED_APPLIED", "decision_tick": 4250},
    "LT-C02": {"state": "confirmed", "reason_code": "CONFIRMED_APPLIED", "decision_tick": 5600},
    "LT-LG01": {"state": "propagation_failed", "reason_code": "FAIL_CHANNEL_MISSING", "decision_tick": 3600},
}

EXPECTED_WATCH_ORDER = [
    "LT-LG01", "LT-B03", "LT-A03", "LT-B00", "LT-A02", "LT-A04", "LT-A05",
]


def _policy() -> dict[str, Any]:
    policy = {
        "state_horizon_tick": STATE_HORIZON,
        "confirm_timeout_periods": DEFAULT_POLICY["confirm_timeout_periods"],
        "stale_after_periods": DEFAULT_POLICY["stale_after_periods"],
        "risk": dict(DEFAULT_POLICY["risk"]),
        "approval": dict(DEFAULT_POLICY["approval"]),
        "rollback": dict(DEFAULT_POLICY["rollback"]),
    }
    policy["approval"]["watch_score_min"] = 20.0
    return policy


def _build_static() -> dict[str, Any]:
    terminals = []
    for tid, name, zone, role, period, chans, phase, stop in TERMINALS:
        terminals.append({
            "terminal_id": tid, "name": name, "zone": zone, "role": role,
            "subscribed_channels": chans, "report_period_ticks": period,
        })
    subscriptions = {"schema": "luxeval.subscriptions/v1", "seed": SEED,
                     "edges": [{"terminal_id": t["terminal_id"], "channel_id": c}
                               for t in terminals for c in t["subscribed_channels"]]}
    exhibits = []
    exhibit_deps = []
    for eid, name, zone, baseline, deps in EXHIBITS:
        design_factor = sum(w * CHANNEL_RATIO[cid] for _, cid, w in deps)
        design_lux = round(baseline * design_factor, 2)
        exhibits.append({"exhibit_id": eid, "name": name, "zone": zone,
                         "baseline_lux": baseline, "design_lux": design_lux})
        for tid, cid, w in deps:
            exhibit_deps.append({"exhibit_id": eid, "terminal_id": tid, "channel_id": cid, "weight": w})
    topology = {
        "schema": "luxeval.topology/v1",
        "channel_dependencies": CHANNEL_DEPENDENCIES,
        "terminal_links": TERMINAL_LINKS,
        "exhibit_dependencies": exhibit_deps,
    }
    targets: list[dict[str, Any]] = [
        {"kind": "terminal", "terminal_id": "LT-A-CTRL", "from_version": "v7", "to_version": "v8",
         "change_type": "controller_param"},
        {"kind": "terminal", "terminal_id": "LT-B00", "from_version": "v4", "to_version": "v5",
         "change_type": "controller_param"},
    ]
    channel_version = {c["channel_id"]: c["baseline_version"] for c in CHANNELS}
    new_versions = {"CH_A1": "v13", "CH_A2": "v09", "CH_B1": "v21", "CH_B2": "v12",
                    "CH_C1": "v06", "CH_C2": "v04", "CH_LEGACY": "v03"}
    for cid in ["CH_A1", "CH_A2", "CH_B1", "CH_B2", "CH_C1", "CH_C2", "CH_LEGACY"]:
        targets.append({"kind": "channel", "channel_id": cid,
                        "from_version": channel_version[cid], "to_version": new_versions[cid],
                        "level_ratio": CHANNEL_RATIO[cid]})
    change = {
        "schema": "luxeval.change/v1",
        "change_id": "CHG-NIGHT-20261205-01",
        "title": "新布展调光方案夜间批量下发风险排演样本",
        "change_type": "dimming_reparam",
        "seed": SEED,
        "issued_at_tick": ISSUED_AT,
        "time_unit": "logical_tick",
        "targets": targets,
        "policy": _policy(),
        "rollback_script": {
            "script_id": "RB-NIGHT-20261205-01",
            "description": "按中继依赖顺序的 15 步终端回滚剧本",
            "steps": ROLLBACK_STEPS,
        },
    }
    history = {"schema": "luxeval.history/v1", "seed": SEED, "records": HISTORY_RECORDS}
    return {
        "terminals": {"schema": "luxeval.terminals/v1", "seed": SEED, "terminals": terminals},
        "channels": {"schema": "luxeval.channels/v1", "seed": SEED, "channels": CHANNELS},
        "subscriptions": subscriptions,
        "topology": topology,
        "exhibits": {"schema": "luxeval.exhibits/v1", "seed": SEED, "exhibits": exhibits},
        "change": change,
        "history": history,
    }


def _scripted_effective_ratio_at(t: int, tid: str, cid: str,
                                 confirm_by_binding: dict[tuple[str, str], tuple[int, str]]) -> float:
    """生成照度事件时使用的物理真值：该绑定在时刻 t 的实际档位比例。"""
    hit = confirm_by_binding.get((tid, cid))
    if hit is not None and t >= hit[0]:
        return CHANNEL_RATIO[cid]
    return 1.0


def _build_events(static: dict[str, Any]) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []

    # 1) 终端周期状态回报（上报周期来自台账；可脚本化提前停止制造过期）
    for idx, (tid, _name, _zone, _role, period, _chans, phase, stop) in enumerate(TERMINALS):
        t = phase
        while t <= STATE_HORIZON:
            if stop is not None and t > stop:
                break
            events.append({"type": "terminal_status", "time": t, "terminal_id": tid, "status": "online"})
            t += period

    # 2) 前向确认事件
    confirm_by_binding: dict[tuple[str, str], tuple[int, str]] = {}
    for t, tid, cid, version in FORWARD_CONFIRMS:
        events.append({"type": "terminal_confirm", "time": t, "terminal_id": tid,
                       "channel_id": cid, "config_version": version,
                       "result": "applied", "phase": "forward"})
        if cid is not None:
            confirm_by_binding[(tid, cid)] = (t, version)

    # 3) 展项照度测量事件（固定相位错峰 + 固定种子噪声）
    exhibits = static["exhibits"]["exhibits"]
    dep_rows = static["topology"]["exhibit_dependencies"]
    for ei, ex in enumerate(exhibits):
        eid = ex["exhibit_id"]
        design_lux = float(ex["design_lux"])
        baseline_lux = float(ex["baseline_lux"])
        deps = [d for d in dep_rows if d["exhibit_id"] == eid]
        design_factor = sum(float(d["weight"]) * CHANNEL_RATIO[d["channel_id"]] for d in deps)
        rng = random.Random(f"luxeval-measure-{SEED}-{eid}")
        m0 = 4200 + ei * 53
        for k in range(MEAS_COUNT):
            t = m0 + k * MEAS_DT
            factor = sum(
                float(d["weight"]) * _scripted_effective_ratio_at(
                    t, d["terminal_id"], d["channel_id"], confirm_by_binding)
                for d in deps
            )
            raw = design_lux * factor / design_factor
            noise = rng.uniform(-1.0, 1.0) * NOISE_REL * design_lux
            lux = round(max(0.0, raw + noise), 2)
            events.append({"type": "exhibit_measurement", "time": t,
                           "exhibit_id": eid, "lux": lux,
                           "sample_index": k, "cadence_ticks": MEAS_DT})

    # 4) 回滚阶段确认事件
    for _step_id, t, tid, cid, version in ROLLBACK_CONFIRMS:
        events.append({"type": "terminal_confirm", "time": t, "terminal_id": tid,
                       "channel_id": cid, "config_version": version,
                       "result": "applied", "phase": "rollback"})

    # 统一排序并强制全局时刻严格单调（同刻碰撞时按稳定顺序逐刻 +1）
    events.sort(key=lambda e: e["time"])
    for i in range(1, len(events)):
        if events[i]["time"] <= events[i - 1]["time"]:
            events[i]["time"] = events[i - 1]["time"] + 1
    for seq, event in enumerate(events, start=1):
        event["seq"] = seq
    return events


def _build_baseline() -> dict[str, Any]:
    """同一生成器在无变更注入下的独立基准推演：全部通道处于基准档位。"""
    rng_master = random.Random(f"luxeval-baseline-{SEED}")
    exhibits_out = []
    for ei, (eid, name, zone, baseline, deps) in enumerate(EXHIBITS):
        rng = random.Random(f"luxeval-baseline-samples-{SEED}-{eid}")
        samples = []
        for k in range(6):
            t = 300 + k * 400 + ei * 17
            noise = rng.uniform(-1.0, 1.0) * NOISE_REL * baseline
            lux = round(baseline + noise, 2)
            samples.append({"time_tick": t, "lux": lux})
        mean = round(sum(s["lux"] for s in samples) / len(samples), 2)
        exhibits_out.append({
            "exhibit_id": eid, "name": name, "zone": zone,
            "baseline_lux": round(float(baseline), 2),
            "baseline_sample_mean": mean,
            "baseline_samples": samples,
        })
    return {
        "schema": "luxeval.baseline/v1",
        "snapshot_id": f"BASE-NIGHT-{SEED}",
        "seed": SEED,
        "mode": "no_change_injection",
        "derivation": "同一生成器独立推演：不注入 CHG-NIGHT-20261205-01，所有通道保持 baseline_version 基准档位",
        "generator_rng_note": f"master stream unused draws={rng_master.random():.6f}",
        "horizon_tick": 2700,
        "exhibits": exhibits_out,
    }


def assemble_data(input_dir: str) -> dict[str, Any]:
    static = _build_static()
    events = _build_events(static)
    baseline = _build_baseline()
    data = dict(static)
    data["events"] = {"schema": "luxeval.events/v1", "seed": SEED, "events": events}
    data["baseline"] = baseline
    os.makedirs(input_dir, exist_ok=True)
    write_json(os.path.join(input_dir, "terminals.json"), data["terminals"])
    write_json(os.path.join(input_dir, "channels.json"), data["channels"])
    write_json(os.path.join(input_dir, "subscriptions.json"), data["subscriptions"])
    write_json(os.path.join(input_dir, "topology.json"), data["topology"])
    write_json(os.path.join(input_dir, "exhibits.json"), data["exhibits"])
    write_json(os.path.join(input_dir, "events.json"), data["events"])
    write_json(os.path.join(input_dir, "change.json"), data["change"])
    write_json(os.path.join(input_dir, "history.json"), data["history"])
    write_json(os.path.join(input_dir, "baseline_snapshot.json"), data["baseline"])
    return data


def build_ground_truth(data: dict[str, Any]) -> dict[str, Any]:
    risk_truth = compute_risk_truth(data)
    rollback_truth = compute_rollback_truth(data)
    terminal_oracle = compute_terminal_truth(data)

    # 脚本意图与 oracle 独立重算必须在状态/原因分类上一致；
    # 判定时刻以归一化后的最终事件流为准（同刻碰撞的确定性 +1 微调）。
    for tid, expected in EXPECTED_TERMINAL_TRUTH.items():
        actual = terminal_oracle[tid]
        if actual["state"] != expected["state"] or actual["reason_code"] != expected["reason_code"]:
            raise RuntimeError(
                f"生成器脚本意图与 oracle 状态/原因不一致 {tid}: script={expected} oracle={actual}")

    pooled = _pooled_history(data)
    approval_decision = compute_approval_truth(
        data, risk_truth, rollback_truth, terminal_oracle, {"pooled": pooled})

    direct = sorted({t["terminal_id"] for t in data["change"]["targets"] if t["kind"] == "terminal"})
    seed_channels = {t["channel_id"] for t in data["change"]["targets"] if t["kind"] == "channel"}
    for edge in data["subscriptions"]["edges"]:
        if edge["channel_id"] in seed_channels:
            direct.append(edge["terminal_id"])
    direct = sorted(set(direct))
    all_terminals = [t["terminal_id"] for t in data["terminals"]["terminals"]]
    indirect = sorted(t for t in all_terminals if t not in direct)
    affected_exhibits = [e["exhibit_id"] for e in data["exhibits"]["exhibits"]]

    return {
        "schema": "luxeval.ground_truth/v1",
        "seed": SEED,
        "generated_by": "luxeval.generate (fixed seed scenario script + independent oracle)",
        "terminal_states": terminal_oracle,
        "scripted_terminal_intent": EXPECTED_TERMINAL_TRUTH,
        "terminal_oracle_recheck": terminal_oracle,
        "exhibit_risk": risk_truth,
        "rollback": rollback_truth,
        "approval": {
            "decision": approval_decision,
            "watch_list": EXPECTED_WATCH_ORDER,
        },
        "impact": {
            "direct_terminal_ids": direct,
            "indirect_terminal_ids": indirect,
            "affected_exhibit_ids": affected_exhibits,
        },
        "hand_check_anchors": {
            "EX-A2_steady_rel_deviation": -0.10,
            "EX-A2_rollback_diff_ratio": 0.125,
            "EX-A1_rollback_diff_ratio": 0.0375,
            "EX-C2_max_forward_deviation_note": "LT-LG01 通道缺失导致稳态 +0.45 量级",
        },
    }


def _pooled_history(data: dict[str, Any]) -> dict[str, float]:
    ct = cs = cn = cf = et = ed = 0
    for r in data["history"]["records"]:
        if r["change_type"] == data["change"]["change_type"]:
            ct += r["terminal_total"]
            cs += r["confirmed_count"]
            cn += r["nonconfirm_count"]
            cf += r["failed_count"]
            et += r["affected_exhibit_count"]
            ed += r["deviated_exhibit_count"]
    return {
        "unconfirmed_rate": round((cn + cf) / ct, 6) if ct else 0.0,
        "illuminance_deviation_rate": round(ed / et, 6) if et else 0.0,
    }


def generate_all(input_dir: str, truth_path: str) -> dict[str, Any]:
    data = assemble_data(input_dir)
    truth = build_ground_truth(data)
    write_json(truth_path, truth)
    return truth
