"""固定种子样本生成器。

生成 ``data/sample/`` 输入样本：

- ``catalog.json``：事件类型清册（基础权重/优先级/插队标记）、已知机位、航班放行时刻；
- ``config.json``：逻辑时钟、窗口长度、推演窗口数、回执期限、紧急度参数；
- ``teams.json``：班组与每窗口容量、回执期限；
- ``subscriptions.jsonl``：初始订阅规则（含机位/事件类型/优先级下界）；
- ``events.jsonl``：锚点事件（刻意覆盖拒绝/匹配/插队/容量/延后）+ 固定种子随机填充事件；
- ``subscription_changes.jsonl``：逻辑时刻到达的订阅变更；
- ``receipts.jsonl``：依据首次空回执推演得到的真实投递时刻表，按显式回执计划
  生成准时/迟到/缺失回执，保证回执时刻与投递窗口期限自洽。

重复运行（同一 seed）产出字节一致的文件。
"""

from __future__ import annotations

import os
import random
from typing import Any

from .io_utils import write_json, write_jsonl
from .loader import load_scenario
from .engine import run_pipeline

SAMPLE_SEED = 20261206

CATALOG: dict[str, Any] = {
    "schema": "gsb-catalog/v1",
    "time_unit": "minute",
    "event_types": {
        "DEICE": {"name": "除冰保障", "base_weight": 100.0, "priority": 4, "preempt": True},
        "STAND_CLOSE": {"name": "机位关闭", "base_weight": 92.0, "priority": 4, "preempt": True},
        "DEICE_DONE": {"name": "除冰完成", "base_weight": 58.0, "priority": 3, "preempt": False},
        "PUSHBACK": {"name": "推出滑行", "base_weight": 52.0, "priority": 3, "preempt": False},
        "BOARDING": {"name": "登机开始", "base_weight": 38.0, "priority": 2, "preempt": False},
        "BAGGAGE": {"name": "行李装卸", "base_weight": 30.0, "priority": 2, "preempt": False},
        "GATE_STATUS": {"name": "机位状态更新", "base_weight": 18.0, "priority": 1, "preempt": False},
        "NORMAL_STATUS": {"name": "普通状态", "base_weight": 8.0, "priority": 1, "preempt": False},
    },
    "stands": ["A1", "A2", "B1", "B2", "C1", "C2", "D1"],
    "flights": {
        "CA1001": {"flight_no": "CA1001", "release_time": 400},
        "CA1002": {"flight_no": "CA1002", "release_time": 430},
        "CA1003": {"flight_no": "CA1003", "release_time": 455},
        "CA1004": {"flight_no": "CA1004", "release_time": 480},
        "CA1005": {"flight_no": "CA1005", "release_time": 510},
        "CA1006": {"flight_no": "CA1006", "release_time": 545},
        "CA1007": {"flight_no": "CA1007", "release_time": 570},
        "MU2001": {"flight_no": "MU2001", "release_time": 420},
        "MU2002": {"flight_no": "MU2002", "release_time": 470},
        "CZ3001": {"flight_no": "CZ3001", "release_time": 500},
        "CZ3002": {"flight_no": "CZ3002", "release_time": 560},
    },
}

CONFIG: dict[str, Any] = {
    "schema": "gsb-config/v1",
    "seed": SAMPLE_SEED,
    "time_unit": "minute",
    "window_origin": 360,
    "cadence_minutes": 15,
    "horizon_time": 540,
    "ack_timeout_minutes": 20,
    "resend_max": 1,
    "urgency": {"approach_window_minutes": 120, "urgency_boost": 2.0},
}

TEAMS: list[dict[str, Any]] = [
    {"team_id": "T_DEICE", "name": "除冰保障一班", "capacity": 3, "ack_timeout_minutes": 20},
    {"team_id": "T_GATE", "name": "机位管制班组", "capacity": 2, "ack_timeout_minutes": 15},
    {"team_id": "T_RAMP", "name": "地面勤务班组", "capacity": 2, "ack_timeout_minutes": 25},
    {"team_id": "T_COORD", "name": "运行协调班组", "capacity": 8, "ack_timeout_minutes": 30},
]

SUBSCRIPTIONS: list[dict[str, Any]] = [
    {
        "rule_id": "R_DC1",
        "team_id": "T_DEICE",
        "stands": ["A1", "A2", "B1"],
        "event_types": ["DEICE", "DEICE_DONE"],
        "min_priority": 3,
    },
    {
        "rule_id": "R_DC2",
        "team_id": "T_DEICE",
        "stands": ["*"],
        "event_types": ["DEICE"],
        "min_priority": 4,
    },
    {
        "rule_id": "R_GT1",
        "team_id": "T_GATE",
        "stands": ["A1", "A2", "B1", "B2"],
        "event_types": ["STAND_CLOSE", "GATE_STATUS", "NORMAL_STATUS"],
        "min_priority": 1,
    },
    {
        "rule_id": "R_GT2",
        "team_id": "T_GATE",
        "stands": ["A1"],
        "event_types": ["STAND_CLOSE"],
        "min_priority": 4,
    },
    {
        "rule_id": "R_RP1",
        "team_id": "T_RAMP",
        "stands": ["B1", "B2", "C1", "C2"],
        "event_types": ["BOARDING", "BAGGAGE", "PUSHBACK", "DEICE_DONE"],
        "min_priority": 2,
    },
    {
        "rule_id": "R_RP2",
        "team_id": "T_RAMP",
        "stands": ["C1", "C2"],
        "event_types": ["BOARDING", "BAGGAGE"],
        "min_priority": 2,
    },
    {
        "rule_id": "R_CO1",
        "team_id": "T_COORD",
        "stands": ["*"],
        "event_types": ["*"],
        "min_priority": 1,
    },
]

CHANGES: list[dict[str, Any]] = [
    {
        "change_id": "CH-002",
        "change_time": 420,
        "team_id": "T_RAMP",
        "action": "ADD_RULE",
        "note": "早高峰增开 D1 远机位推出关注",
        "rule": {
            "rule_id": "R_RP3",
            "team_id": "T_RAMP",
            "stands": ["D1"],
            "event_types": ["PUSHBACK"],
            "min_priority": 2,
        },
    },
    {
        "change_id": "CH-001",
        "change_time": 470,
        "team_id": "T_COORD",
        "action": "ADD_RULE",
        "note": "协调班组新增 D1 客货保障关注，与原全量规则形成重叠覆盖",
        "rule": {
            "rule_id": "R_CO2",
            "team_id": "T_COORD",
            "stands": ["D1"],
            "event_types": ["BOARDING", "BAGGAGE"],
            "min_priority": 2,
        },
    },
    {
        "change_id": "CH-003",
        "change_time": 500,
        "team_id": "T_COORD",
        "action": "DISABLE_RULE",
        "rule_id": "R_CO1",
        "note": "全量广播规则停用，协调班组仅保留 D1 客货规则；已排队通知不受影响",
    },
]


def _event(event_id: str, occur_time: int, stand: str, event_type: str, flight_id: str, report_team: str) -> dict[str, Any]:
    return {
        "event_id": event_id,
        "flight_id": flight_id,
        "stand": stand,
        "event_type": event_type,
        "occur_time": occur_time,
        "report_team": report_team,
    }


ANCHOR_EVENTS: list[dict[str, Any]] = [
    # ---- 业务拒绝：未知机位 / 未知类型 / 未知航班（携带行号记账）----
    _event("EV-REJ-01", 388, "Z9", "NORMAL_STATUS", "CA1004", "T_RAMP"),
    _event("EV-REJ-02", 391, "A1", "SNOW_PLOW", "CA1003", "T_DEICE"),
    _event("EV-REJ-03", 394, "B1", "GATE_STATUS", "ZZ9999", "T_GATE"),
    # ---- 除冰班组：重叠覆盖、最高优先级插队、容量满窗、延后 ----
    _event("EV-DC-01", 366, "A1", "DEICE", "CA1001", "T_DEICE"),
    _event("EV-DC-02", 370, "A2", "DEICE_DONE", "CA1001", "T_DEICE"),
    _event("EV-DC-03", 396, "B1", "DEICE", "CA1002", "T_DEICE"),
    _event("EV-DC-04", 398, "B1", "DEICE_DONE", "CA1002", "T_DEICE"),
    _event("EV-DC-05", 402, "A2", "DEICE", "CA1003", "T_DEICE"),
    _event("EV-DC-06", 440, "A1", "DEICE", "CA1003", "T_DEICE"),
    _event("EV-DC-07", 442, "C1", "DEICE", "CA1005", "T_DEICE"),
    _event("EV-DC-08", 446, "A2", "DEICE_DONE", "CA1003", "T_DEICE"),
    _event("EV-DC-09", 496, "A1", "DEICE", "CA1006", "T_DEICE"),
    _event("EV-DC-10", 498, "A2", "DEICE_DONE", "CA1006", "T_DEICE"),
    _event("EV-DC-11", 501, "B1", "DEICE", "CA1007", "T_DEICE"),
    _event("EV-DC-12", 504, "B1", "DEICE_DONE", "CA1007", "T_DEICE"),
    # ---- 机位管制：380 机位关闭插队把 EV-GL2 挤出 W2；486 二次插队 ----
    _event("EV-GL1", 376, "A1", "GATE_STATUS", "CA1004", "T_GATE"),
    _event("EV-GL2", 377, "B1", "NORMAL_STATUS", "CA1004", "T_GATE"),
    _event("EV-GC1", 380, "A1", "STAND_CLOSE", "CA1002", "T_GATE"),
    _event("EV-GC2", 396, "A2", "STAND_CLOSE", "CA1004", "T_GATE"),
    _event("EV-GS1", 448, "B2", "GATE_STATUS", "CA1005", "T_GATE"),
    _event("EV-GS2", 449, "B1", "NORMAL_STATUS", "CA1005", "T_GATE"),
    _event("EV-GC3", 486, "A1", "STAND_CLOSE", "CA1006", "T_GATE"),
    _event("EV-GS3", 488, "A1", "GATE_STATUS", "CA1006", "T_GATE"),
    _event("EV-GS4", 490, "A2", "GATE_STATUS", "CA1006", "T_GATE"),
    _event("EV-GLATE", 536, "B2", "NORMAL_STATUS", "CA1007", "T_GATE"),
    # ---- 勤务班组：C 区规则重叠、420 新增 D1 规则、W12 容量溢出遗留 ----
    _event("EV-RP-01", 368, "C1", "BOARDING", "CA1001", "T_RAMP"),
    _event("EV-RP-02", 371, "C2", "BAGGAGE", "CA1001", "T_RAMP"),
    _event("EV-RP-03", 392, "B1", "PUSHBACK", "CA1002", "T_RAMP"),
    _event("EV-RP-04", 394, "C1", "BOARDING", "CA1002", "T_RAMP"),
    _event("EV-RP-05", 425, "D1", "PUSHBACK", "CA1004", "T_RAMP"),
    _event("EV-RP-06", 428, "D1", "BOARDING", "CA1004", "T_RAMP"),
    _event("EV-RP-07", 432, "C2", "BAGGAGE", "CA1004", "T_RAMP"),
    _event("EV-RP-08", 412, "B2", "DEICE_DONE", "CA1003", "T_RAMP"),
    _event("EV-RP-09", 416, "C1", "BOARDING", "CA1003", "T_RAMP"),
    _event("EV-RP-10", 532, "C1", "BOARDING", "CA1007", "T_RAMP"),
    _event("EV-RP-11", 534, "C2", "BAGGAGE", "CA1007", "T_RAMP"),
    _event("EV-RP-12", 537, "B1", "PUSHBACK", "CA1007", "T_RAMP"),
    # ---- 协调班组：全量广播 + 变更迁移；CO-15/CO-18 验证旧排队规则保留 ----
    _event("EV-CO-01", 362, "D1", "NORMAL_STATUS", "CA1001", "T_COORD"),
    _event("EV-CO-02", 364, "D1", "GATE_STATUS", "CA1001", "T_COORD"),
    _event("EV-CO-03", 369, "A2", "NORMAL_STATUS", "CA1001", "T_COORD"),
    _event("EV-CO-04", 378, "C2", "BAGGAGE", "CA1002", "T_COORD"),
    _event("EV-CO-05", 383, "D1", "NORMAL_STATUS", "CA1002", "T_COORD"),
    _event("EV-CO-06", 386, "B2", "GATE_STATUS", "CA1002", "T_COORD"),
    _event("EV-CO-07", 397, "A1", "NORMAL_STATUS", "CA1003", "T_COORD"),
    _event("EV-CO-08", 401, "D1", "BOARDING", "CA1003", "T_COORD"),
    _event("EV-CO-09", 408, "B1", "NORMAL_STATUS", "CA1003", "T_COORD"),
    _event("EV-CO-10", 438, "C1", "NORMAL_STATUS", "CA1004", "T_COORD"),
    _event("EV-CO-11", 444, "D1", "GATE_STATUS", "CA1004", "T_COORD"),
    _event("EV-CO-12", 452, "A2", "NORMAL_STATUS", "CA1005", "T_COORD"),
    _event("EV-CO-13", 458, "D1", "BAGGAGE", "CA1005", "T_COORD"),
    _event("EV-CO-14", 462, "C2", "NORMAL_STATUS", "CA1005", "T_COORD"),
    _event("EV-CO-15", 466, "A1", "GATE_STATUS", "CA1005", "T_COORD"),
    _event("EV-CO-16", 468, "B1", "NORMAL_STATUS", "CA1005", "T_COORD"),
    _event("EV-CO-17", 478, "D1", "BOARDING", "CA1006", "T_COORD"),
    _event("EV-CO-18", 497, "A1", "NORMAL_STATUS", "CA1006", "T_COORD"),
    _event("EV-CO-19", 503, "C2", "GATE_STATUS", "CA1006", "T_COORD"),
    _event("EV-CO-20", 506, "D1", "BAGGAGE", "CA1007", "T_COORD"),
    _event("EV-CO-21", 515, "D1", "BOARDING", "CA1007", "T_COORD"),
    _event("EV-CO-22", 528, "D1", "BAGGAGE", "CA1007", "T_COORD"),
]

# 显式回执计划：未列出的已投递 (班组,事件) 默认准时回执。
# none   -> 已投未确认缺口 + 超时重发来源
# late   -> 迟到回执（仍进确认缺口，且触发过超时重发）
RECEIPT_PLAN: dict[tuple[str, str], str] = {
    ("T_DEICE", "EV-DC-02"): "none",
    ("T_DEICE", "EV-DC-04"): "none",
    ("T_DEICE", "EV-DC-05"): "none",
    ("T_DEICE", "EV-DC-07"): "late",
    ("T_DEICE", "EV-DC-08"): "none",
    ("T_DEICE", "EV-DC-10"): "none",
    ("T_GATE", "EV-GC2"): "none",
    ("T_GATE", "EV-GS2"): "none",
    ("T_GATE", "EV-GS4"): "none",
    ("T_GATE", "EV-GLATE"): "none",
    ("T_RAMP", "EV-RP-02"): "none",
    ("T_RAMP", "EV-RP-04"): "none",
    ("T_RAMP", "EV-RP-07"): "none",
    ("T_RAMP", "EV-RP-09"): "none",
    ("T_RAMP", "EV-RP-10"): "none",
    ("T_COORD", "EV-CO-03"): "none",
    ("T_COORD", "EV-CO-05"): "late",
    ("T_COORD", "EV-CO-06"): "none",
    ("T_COORD", "EV-CO-08"): "none",
    ("T_COORD", "EV-CO-10"): "none",
    ("T_COORD", "EV-CO-13"): "none",
    ("T_COORD", "EV-CO-15"): "none",
    ("T_COORD", "EV-CO-18"): "none",
    ("T_COORD", "EV-CO-21"): "none",
}

FILLER_TYPES = ["NORMAL_STATUS", "GATE_STATUS", "BOARDING", "BAGGAGE", "PUSHBACK"]
FILLER_FLIGHTS = ["CA1001", "CA1002", "CA1003", "CA1004", "CA1005", "CA1006", "CA1007", "MU2001", "MU2002", "CZ3001", "CZ3002"]
FILLER_TEAMS = ["T_DEICE", "T_GATE", "T_RAMP", "T_COORD"]
FILLER_COUNT = 18


def build_events(seed: int) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    events = list(ANCHOR_EVENTS)
    for index in range(1, FILLER_COUNT + 1):
        events.append(
            _event(
                f"EV-FILL-{index:03d}",
                occur_time=rng.randint(361, 538),
                stand=rng.choice(CATALOG["stands"]),
                event_type=rng.choice(FILLER_TYPES),
                flight_id=rng.choice(FILLER_FLIGHTS),
                report_team=rng.choice(FILLER_TEAMS),
            )
        )
    events.sort(key=lambda e: (e["occur_time"], e["event_id"]))
    return events


def build_receipts_from_schedule(plan_accounts: dict[str, Any]) -> list[dict[str, Any]]:
    """根据空回执推演得到的投递时刻表生成回执记录。"""
    receipts: list[dict[str, Any]] = []
    seq = 0
    for delivery in plan_accounts["delivery_batches"]["deliveries"]:
        team_id = delivery["team_id"]
        event_id = delivery["event_id"]
        outcome = RECEIPT_PLAN.get((team_id, event_id), "on_time")
        if outcome == "none":
            continue
        dispatch = delivery["dispatch_time"]
        deadline = delivery["ack_deadline"] or (dispatch + 20)
        if outcome == "late":
            ack_time = deadline + 4
        else:
            offset = min(5, max(1, deadline - dispatch - 1))
            ack_time = dispatch + offset
        seq += 1
        receipts.append(
            {
                "receipt_id": f"RC-{seq:03d}",
                "team_id": team_id,
                "event_id": event_id,
                "ack_time": ack_time,
            }
        )
    receipts.sort(key=lambda r: (r["ack_time"], r["receipt_id"]))
    return receipts


def generate_sample(out_dir: str, seed: int = SAMPLE_SEED) -> dict[str, Any]:
    os.makedirs(out_dir, exist_ok=True)
    events = build_events(seed)

    write_json(os.path.join(out_dir, "catalog.json"), CATALOG)
    write_json(os.path.join(out_dir, "config.json"), {**CONFIG, "seed": seed})
    write_json(os.path.join(out_dir, "teams.json"), {"schema": "gsb-teams/v1", "teams": TEAMS})
    write_jsonl(os.path.join(out_dir, "subscriptions.jsonl"), SUBSCRIPTIONS)
    write_jsonl(os.path.join(out_dir, "events.jsonl"), events)
    write_jsonl(os.path.join(out_dir, "subscription_changes.jsonl"), CHANGES)

    # 第一遍推演（无回执）确定投递时刻表；回执不影响排班，只影响收尾账目。
    scenario = load_scenario(input_dir=out_dir)
    plan_accounts = run_pipeline(scenario)
    receipts = build_receipts_from_schedule(plan_accounts)
    write_jsonl(os.path.join(out_dir, "receipts.jsonl"), receipts)

    return {
        "out_dir": os.path.abspath(out_dir),
        "seed": seed,
        "events": len(events),
        "receipts": len(receipts),
        "rules": len(SUBSCRIPTIONS),
        "changes": len(CHANGES),
        "teams": len(TEAMS),
    }
