"""固定种子样本生成器。

生成内容：
- 舱室实体（cabin）与登船口实体（gate）清单；
- 每个实体挂载的表现组件声明（含启用代价、依赖、潮位/授权条件、互斥组与优先级）；
- 互斥规则；
- 潮位 + 登船口授权 + 调度切换的逐事件时间线；
- 生成时注入的四类验收分支真值（injections）。

所有随机量都来自 ``random.Random(seed)``，相同种子必然得到相同样本。
"""

import random

from .model import DEFAULT_SEED, SCHEMA_SAMPLE


def _component(cid, entity_id, kind, name, cost_base, depends_on=None, *,
                tide_in=None, auth_required=False, auth_gate=None,
                mutex_group=None, priority=0, switch_required=True,
                presentation=False, rng=None):
    cost = max(1, int(cost_base) + (rng.randint(-1, 1) if rng is not None else 0))
    comp = {
        "cid": cid,
        "entity_id": entity_id,
        "kind": kind,
        "name": name,
        "cost": cost,
        "depends_on": list(depends_on or []),
        "switch_required": bool(switch_required),
        "presentation": bool(presentation),
    }
    if tide_in is not None:
        comp["tide_in"] = list(tide_in)
    if auth_required:
        comp["auth_required"] = True
    if auth_gate:
        comp["auth_gate"] = auth_gate
    if mutex_group:
        comp["mutex_group"] = mutex_group
    if priority:
        comp["priority"] = int(priority)
    return comp


def _tide_change(level):
    return {"type": "tide", "level": level}


def _auth_change(gate, authorized):
    return {"type": "auth", "gate": gate, "authorized": bool(authorized)}


def _switch_change(entity, on):
    return {"type": "switch", "entity": entity, "on": bool(on)}


def generate_sample(seed=DEFAULT_SEED):
    """返回可 JSON 序列化的样本字典。"""
    rng = random.Random(seed)

    tide_cm = {
        "low": rng.randint(25, 70),
        "mid": rng.randint(95, 135),
        "high": rng.randint(170, 225),
    }
    tide_levels = {"initial": "mid", "cm": tide_cm}

    entities = [
        {"id": "C01", "type": "cabin", "name": "1号客舱·阳光舱", "serves_gate": "G01"},
        {"id": "C02", "type": "cabin", "name": "2号客舱·海景舱", "serves_gate": "G02"},
        {"id": "C03", "type": "cabin", "name": "3号客舱·标准舱", "serves_gate": "G02"},
        {"id": "C04", "type": "cabin", "name": "4号客舱·VIP贵宾舱", "serves_gate": "G03"},
        {"id": "G01", "type": "gate", "name": "1号登船口·主栈桥口"},
        {"id": "G02", "type": "gate", "name": "2号登船口·侧舷口"},
        {"id": "G03", "type": "gate", "name": "3号登船口·VIP专用口"},
    ]
    entity_ids = [e["id"] for e in entities]

    components = []

    def add(cid, entity_id, kind, name, cost_base, depends_on=None, **kwargs):
        components.append(
            _component(cid, entity_id, kind, name, cost_base, depends_on,
                       rng=rng, **kwargs)
        )

    # ---- C01：健康舱室链路（控制板 -> 电磁锁 -> 舱门 -> 门位灯）----
    add("C01.panel", "C01", "control_panel", "舱门控制板", 3)
    add("C01.lock", "C01", "door_lock", "舱门电磁锁", 2, ["C01.panel"])
    add("C01.door", "C01", "cabin_door", "客舱舱门", 4, ["C01.lock"], presentation=True)
    add("C01.indicator", "C01", "status_indicator", "舱门状态指示灯", 1, ["C01.door"])

    # ---- C02：注入循环依赖（舱门 <-> 电磁锁 互为前置）----
    add("C02.panel", "C02", "control_panel", "舱门控制板", 3)
    add("C02.lock", "C02", "door_lock", "舱门电磁锁", 2, ["C02.door"])
    add("C02.door", "C02", "cabin_door", "客舱舱门", 4, ["C02.lock"], presentation=True)
    add("C02.indicator", "C02", "status_indicator", "舱门状态指示灯", 1, ["C02.door"])

    # ---- C03：注入缺失前置（依赖未挂载的 C03.seal_sensor 密封传感器）----
    add("C03.panel", "C03", "control_panel", "舱门控制板", 3)
    add("C03.lock", "C03", "door_lock", "舱门电磁锁", 2, ["C03.panel"])
    add("C03.door", "C03", "cabin_door", "客舱舱门", 4,
        ["C03.lock", "C03.seal_sensor"], presentation=True)
    add("C03.indicator", "C03", "status_indicator", "舱门状态指示灯", 1, ["C03.door"])

    # ---- C04：健康 VIP 舱室链路（服务 G03）----
    add("C04.panel", "C04", "control_panel", "舱门控制板", 3)
    add("C04.lock", "C04", "door_lock", "舱门电磁锁", 2, ["C04.panel"])
    add("C04.door", "C04", "cabin_door", "VIP 客舱舱门", 5, ["C04.lock"], presentation=True)
    add("C04.indicator", "C04", "status_indicator", "舱门状态指示灯", 1, ["C04.door"])

    # ---- G01：健康登船口；同一互斥组内含优先级裁决分支 ----
    add("G01.reader", "G01", "auth_reader", "授权核验终端", 2)
    add("G01.barrier", "G01", "gate_barrier", "登船口挡杆", 4, ["G01.reader"],
        auth_required=True, presentation=True)
    add("G01.signal", "G01", "signal_light", "放行信号灯", 1, ["G01.barrier"])
    add("G01.gangway", "G01", "gangway", "固定旅客跳板", 6,
        ["C01.door", "G01.barrier"], tide_in=["high", "mid"],
        mutex_group="G01.bridge", priority=10, presentation=True)
    add("G01.ramp", "G01", "shore_ramp", "岸侧舷梯", 4,
        ["C01.door", "G01.barrier"], tide_in=["low"],
        mutex_group="G01.bridge", priority=8, presentation=True)
    add("G01.temp_bridge", "G01", "temp_gangway", "应急临时跳板", 2,
        ["C01.door", "G01.barrier"], tide_in=["low", "mid", "high"],
        mutex_group="G01.bridge", priority=3, presentation=True)
    add("G01.tide_sensor", "G01", "tide_sensor", "潮位仪", 1,
        switch_required=False)

    # ---- G02：两条接桥分支分别挂到 C02（循环）与 C03（缺失）----
    add("G02.reader", "G02", "auth_reader", "授权核验终端", 2)
    add("G02.barrier", "G02", "gate_barrier", "登船口挡杆", 4, ["G02.reader"],
        auth_required=True, presentation=True)
    add("G02.signal", "G02", "signal_light", "放行信号灯", 1, ["G02.barrier"])
    add("G02.ramp", "G02", "shore_ramp", "侧舷口舷梯", 4,
        ["C02.door", "G02.barrier"], tide_in=["low"],
        mutex_group="G02.bridge", priority=6, presentation=True)
    add("G02.gangway", "G02", "gangway", "侧舷口跳板", 6,
        ["C03.door", "G02.barrier"], tide_in=["high", "mid"],
        mutex_group="G02.bridge", priority=7, presentation=True)
    add("G02.tide_sensor", "G02", "tide_sensor", "潮位仪", 1,
        switch_required=False)

    # ---- G03：注入同优先级互斥冲突（E_CONFLICT）----
    add("G03.reader", "G03", "auth_reader", "授权核验终端", 2)
    add("G03.barrier", "G03", "gate_barrier", "VIP 口挡杆", 4, ["G03.reader"],
        auth_required=True, presentation=True)
    add("G03.signal", "G03", "signal_light", "放行信号灯", 1, ["G03.barrier"])
    add("G03.vip_gangway", "G03", "gangway", "VIP 专用跳板", 5,
        ["C04.door", "G03.barrier"], tide_in=["low", "mid", "high"],
        mutex_group="G03.vip_bridge", priority=7, presentation=True)
    add("G03.vip_ramp", "G03", "shore_ramp", "VIP 专用舷梯", 4,
        ["C04.door", "G03.barrier"], tide_in=["low", "mid", "high"],
        mutex_group="G03.vip_bridge", priority=7, presentation=True)

    # ---- 各种子驱动的常驻辅助组件（不参与故障分支）----
    for entity_id in entity_ids:
        add(f"{entity_id}.camera", entity_id, "camera", "监控摄像头",
            rng.randint(1, 3), switch_required=False)

    mutex_rules = [
        {
            "group_id": "G01.bridge",
            "entity_id": "G01",
            "name": "G01 接桥方式互斥组（固定跳板 / 舷梯 / 应急临时跳板）",
            "rule": "priority",
            "tie_policy": "E_CONFLICT",
            "components": ["G01.gangway", "G01.ramp", "G01.temp_bridge"],
        },
        {
            "group_id": "G02.bridge",
            "entity_id": "G02",
            "name": "G02 接桥方式互斥组（舷梯 / 跳板，按潮位择一）",
            "rule": "priority",
            "tie_policy": "E_CONFLICT",
            "components": ["G02.ramp", "G02.gangway"],
        },
        {
            "group_id": "G03.vip_bridge",
            "entity_id": "G03",
            "name": "G03 VIP 接桥互斥组（VIP 跳板 / VIP 舷梯）",
            "rule": "priority",
            "tie_policy": "E_CONFLICT",
            "components": ["G03.vip_gangway", "G03.vip_ramp"],
        },
    ]

    raw_events = [
        {
            "title": "首班靠泊：高潮位，G01 授权并切换 C01/G01",
            "changes": [
                _tide_change("high"),
                _auth_change("G01", True),
                _switch_change("C01", True),
                _switch_change("G01", True),
            ],
        },
        {
            "title": "同刻多实体切换：低潮下 G02/G03 与 C02/C03/C04 同时切换并授权",
            "changes": [
                _tide_change("low"),
                _auth_change("G02", True),
                _auth_change("G03", True),
                _switch_change("C02", True),
                _switch_change("C03", True),
                _switch_change("C04", True),
                _switch_change("G02", True),
                _switch_change("G03", True),
            ],
        },
        {
            "title": "授权撤销：G01、G03 登船口授权同时收回",
            "changes": [
                _auth_change("G01", False),
                _auth_change("G03", False),
            ],
        },
        {
            "title": "潮位转高：G02 跳板分支激活，缺失前置断裂暴露",
            "changes": [
                _tide_change("high"),
            ],
        },
        {
            "title": "同刻多实体复位：转中潮，恢复 G01/G03 授权并关停 G02/G03、C02/C04",
            "changes": [
                _tide_change("mid"),
                _auth_change("G01", True),
                _auth_change("G03", True),
                _switch_change("C02", False),
                _switch_change("C04", False),
                _switch_change("G02", False),
                _switch_change("G03", False),
            ],
        },
        {
            "title": "收班：转低潮，关停 C01/G01 并撤销 G01 授权",
            "changes": [
                _tide_change("low"),
                _auth_change("G01", False),
                _switch_change("C01", False),
                _switch_change("G01", False),
            ],
        },
        {
            "title": "复查复算：低潮下重新切换 C02/G02，循环依赖阻挡舷梯",
            "changes": [
                _switch_change("C02", True),
                _switch_change("G02", True),
                _auth_change("G02", True),
            ],
        },
        {
            "title": "全部复位：中潮，所有切换关闭、授权收回",
            "changes": [
                _tide_change("mid"),
                _auth_change("G02", False),
                _auth_change("G03", False),
                _switch_change("C02", False),
                _switch_change("C03", False),
                _switch_change("C04", False),
                _switch_change("G02", False),
                _switch_change("G03", False),
            ],
        },
    ]
    events = []
    for seq, event in enumerate(raw_events):
        events.append({"event_seq": seq, **event})

    injections = [
        {
            "id": "INJ-MISSING-01",
            "type": "missing_prerequisite",
            "expected_code": "MISSING_PREREQUISITE",
            "target_component": "C03.door",
            "missing_prerequisite": "C03.seal_sensor",
            "broken_edge": {"src": "C03.seal_sensor", "dst": "C03.door"},
            "involved_entities": ["C03", "G02"],
            "blocking_gates": ["G02"],
            "exercised_at_event_seq": 3,
        },
        {
            "id": "INJ-CYCLE-01",
            "type": "cycle",
            "expected_code": "CYCLE_DEPENDENCY",
            "nodes": ["C02.door", "C02.lock"],
            "cycle_edges": [
                {"src": "C02.door", "dst": "C02.lock"},
                {"src": "C02.lock", "dst": "C02.door"},
            ],
            "involved_entities": ["C02", "G02"],
            "blocking_gates": ["G02"],
            "exercised_at_event_seq": [1, 6],
        },
        {
            "id": "INJ-MUTEX-PRIO-01",
            "type": "mutex_priority",
            "expected_code": "RESOLVED_PRIORITY",
            "group_id": "G01.bridge",
            "at_event_seq": 0,
            "expected_winner": "G01.gangway",
            "note": "高潮位时固定跳板(priority=10)与应急临时跳板(priority=3)同时候选",
        },
        {
            "id": "INJ-MUTEX-CONFLICT-01",
            "type": "mutex_tie",
            "expected_code": "E_CONFLICT",
            "group_id": "G03.vip_bridge",
            "at_event_seq": 1,
            "conflicting_components": ["G03.vip_gangway", "G03.vip_ramp"],
        },
    ]

    return {
        "schema": SCHEMA_SAMPLE,
        "seed": seed,
        "generator": "ferrydiag.generate.generate_sample",
        "description": "渡轮靠泊舱室/登船口组件依赖、互斥与潮位事件固定种子样本",
        "tide_levels": tide_levels,
        "entities": entities,
        "components": components,
        "mutex_rules": mutex_rules,
        "events": events,
        "injections": injections,
    }
