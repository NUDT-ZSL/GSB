"""Deterministic local sample generation and structural validation.

The generated data deliberately contains a useful mixture of direct and
indirect propagation, three anomaly classes, historical incidents, and a
rollback script whose written order conflicts with the link topology.
"""

import json
import random


ERROR_SAMPLE_INVALID = "E_SAMPLE_INVALID"
ERROR_OK = "OK"


class SampleValidationError(Exception):
    """Raised when a generated or loaded sample fails validation."""

    def __init__(self, summary):
        super().__init__(summary)
        self.summary = summary


def sample_parameters(
    seed=20261204,
    device_count=6,
    chain_depth=5,
    event_horizon=120,
    detection_interval=20,
    stale_multiplier=2.0,
    duplicate_window=3,
    change_time=60,
    replay_jitter=3,
):
    if device_count < 1:
        raise ValueError("device_count must be >= 1")
    if chain_depth < 1:
        raise ValueError("chain_depth must be >= 1")
    if event_horizon < change_time:
        raise ValueError("event_horizon must be >= change_time")
    if detection_interval < 1:
        raise ValueError("detection_interval must be >= 1")
    if stale_multiplier <= 0:
        raise ValueError("stale_multiplier must be > 0")
    if duplicate_window < 0:
        raise ValueError("duplicate_window must be >= 0")
    if change_time < 0:
        raise ValueError("change_time must be >= 0")
    if replay_jitter < 0:
        raise ValueError("replay_jitter must be >= 0")
    return {
        "seed": int(seed),
        "device_count": int(device_count),
        "chain_depth": int(chain_depth),
        "event_horizon": int(event_horizon),
        "detection_interval": int(detection_interval),
        "stale_multiplier": float(stale_multiplier),
        "duplicate_window": int(duplicate_window),
        "change_time": int(change_time),
        "replay_jitter": int(replay_jitter),
        "detection_offset": int(detection_interval),
        "detection_tolerance": max(1, int(detection_interval) // 4),
        "replay_tolerance": max(1, int(replay_jitter) + 1),
    }


def _default_checks(device_id):
    names = {
        "D1": [("C-D1-01", "入口区域状态")],
        "D2": [
            ("C-D2-01", "座舱锁止到位"),
            ("C-D2-02", "安全带张力"),
        ],
        "D3": [
            ("C-D3-01", "制动压力"),
            ("C-D3-02", "轮速一致性"),
        ],
        "D4": [("C-D4-01", "门禁联锁")],
        "D5": [("C-D5-01", "综合联锁校验")],
        "D6": [("C-D6-01", "应急通道监测")],
    }
    return names.get(device_id, [("C-%s-01" % device_id, "%s 扩展检测项" % device_id)])


def _subsystem_for(index):
    names = [
        "入口控制",
        "座舱安全",
        "制动控制",
        "门禁联锁",
        "中央校验",
        "应急监测",
    ]
    if index < len(names):
        return names[index]
    return "扩展子系统-%02d" % (index + 1)


def _attach_node_index(device_index, chain_depth):
    # The first six devices form the deterministic acceptance scenario.
    preferred = [1, 3, 4, 2, 5, 5]
    if device_index < len(preferred):
        wanted = preferred[device_index]
    else:
        wanted = 1 + (device_index % chain_depth)
    return min(max(1, wanted), chain_depth)


def _period_for(device_index):
    periods = [4, 5, 6, 4, 8, 7]
    if device_index < len(periods):
        return periods[device_index]
    return 3 + (device_index % 7)


def _build_change_plan(params, nodes_by_id, devices, check_items):
    node_ids = sorted(nodes_by_id)
    device_ids = sorted(item["device_id"] for item in devices)
    target_nodes = node_ids[1:3] if len(node_ids) >= 3 else node_ids[:1]
    target_devices = []
    if len(device_ids) >= 2:
        target_devices = [device_ids[1]]
    elif device_ids:
        target_devices = [device_ids[0]]

    check_ids = {item["check_id"] for item in check_items}
    device_ids_set = set(device_ids)

    missing_targets = []
    for check_id in ("C-D2-02", "C-D3-02", "C-D5-01"):
        if check_id in check_ids:
            missing_targets.append(check_id)

    plan_id = "CHG-RIDE-%s-N%s-L%s" % (
        params["seed"],
        params["device_count"],
        params["chain_depth"],
    )
    script = []
    if target_nodes:
        script.append(
            {
                "step_id": "RB-01",
                "action": "QUIESCE",
                "target": target_nodes[0],
                "depends_on": [],
            }
        )
    if len(target_nodes) >= 2:
        # Deliberately written downstream-first with a forward dependency.
        script.append(
            {
                "step_id": "RB-02",
                "action": "RESTORE_ROUTE",
                "target": target_nodes[1],
                "depends_on": ["RB-03"],
            }
        )
        script.append(
            {
                "step_id": "RB-03",
                "action": "RESTORE_ROUTE",
                "target": target_nodes[0],
                "depends_on": [],
            }
        )
    elif target_nodes:
        script.append(
            {
                "step_id": "RB-03",
                "action": "RESTORE_ROUTE",
                "target": target_nodes[0],
                "depends_on": [],
            }
        )

    reset_devices = []
    for device_id in ("D2", "D3", "D4"):
        if device_id in device_ids_set:
            reset_devices.append(device_id)
    for index, device_id in enumerate(reset_devices):
        deps = ["RB-03"] if "RB-03" in {item["step_id"] for item in script} else []
        script.append(
            {
                "step_id": "RB-%02d" % (4 + index),
                "action": "RESET_DEVICE",
                "target": device_id,
                "depends_on": deps,
            }
        )

    replay_step_id = "RB-%02d" % (4 + len(reset_devices))
    script.append(
        {
            "step_id": replay_step_id,
            "action": "REPLAY_EVENTS",
            "target": "MISSING_DETECTIONS",
            "targets": missing_targets,
            "depends_on": [
                item["step_id"]
                for item in script
                if item["action"] == "RESET_DEVICE"
            ],
        }
    )
    script.append(
        {
            "step_id": "RB-%02d" % (5 + len(reset_devices)),
            "action": "VERIFY",
            "target": "ALL",
            "depends_on": [replay_step_id],
        }
    )

    return {
        "plan_id": plan_id,
        "change_type": "gateway_route_firmware_upgrade",
        "description": "升级网关与现场链路的采集路由固件，并回归检测事件完整性。",
        "devices": target_devices,
        "link_nodes": target_nodes,
        "change_time": params["change_time"],
        "rollback_script": script,
        "fault_injections": [
            {"kind": "DROP_STATE_REPORTS", "target": "D2", "window": [params["change_time"], params["change_time"] + 15]},
            {"kind": "DROP_STATE_REPORTS", "target": "D4", "window": [params["change_time"], params["change_time"] + 12]},
            {"kind": "DUPLICATE_STATE", "target": "D3", "logical_time": params["change_time"] + 3},
            {"kind": "DROP_DETECTION", "target": "C-D2-02", "logical_time": 60},
            {"kind": "DROP_DETECTION", "target": "C-D3-02", "logical_time": 80},
            {"kind": "DROP_DETECTION", "target": "C-D5-01", "logical_time": 100},
        ],
    }


def _history_records(plan_id):
    return [
        {
            "rollback_id": "RB-HIS-001",
            "plan_id": "CHG-RIDE-HIST-001",
            "outcome": "SUCCESS",
            "topology_safe": True,
            "duration_ticks": 18,
            "change_type": "gateway_route_firmware_upgrade",
            "steps": [
                {"action": "QUIESCE", "target": "L2"},
                {"action": "RESTORE_ROUTE", "target": "L2"},
                {"action": "RESTORE_ROUTE", "target": "L3"},
                {"action": "RESET_DEVICE", "target": "D2"},
                {"action": "REPLAY_EVENTS", "target": "MISSING_DETECTIONS"},
                {"action": "VERIFY", "target": "ALL"},
            ],
            "restored_checks": ["C-D2-01", "C-D2-02", "C-D3-01", "C-D3-02", "C-D4-01", "C-D5-01"],
        },
        {
            "rollback_id": "RB-HIS-002",
            "plan_id": "CHG-RIDE-HIST-002",
            "outcome": "FAILED",
            "topology_safe": False,
            "duration_ticks": 27,
            "change_type": "gateway_route_firmware_upgrade",
            "steps": [
                {"action": "RESTORE_ROUTE", "target": "L3"},
                {"action": "RESTORE_ROUTE", "target": "L2"},
                {"action": "RESET_DEVICE", "target": "D2"},
            ],
            "notes": "下游 L3 先于上游 L2 恢复，回放窗口内检测事件再次缺失。",
        },
        {
            "rollback_id": "RB-HIS-%s-003" % plan_id,
            "plan_id": plan_id,
            "outcome": "CURRENT",
            "topology_safe": None,
            "duration_ticks": None,
            "change_type": "gateway_route_firmware_upgrade",
            "steps": [],
            "notes": "当前变更方案，尚未执行。",
        },
    ]


def _history_anomalies():
    return [
        {
            "record_id": "HIS-AN-001",
            "check_id": "C-D2-02",
            "device_id": "D2",
            "type": "MISSING",
            "occurrences": 2,
            "last_logical_time": 40,
            "summary": "历史升级后安全带检测连续两个窗口缺失。",
        },
        {
            "record_id": "HIS-AN-002",
            "check_id": "C-D3-02",
            "device_id": "D3",
            "type": "MISSING",
            "occurrences": 1,
            "last_logical_time": 70,
            "summary": "轮速一致性检测曾因链路重放延迟漏报。",
        },
        {
            "record_id": "HIS-AN-003",
            "check_id": "C-D3-01",
            "device_id": "D3",
            "type": "DUPLICATE",
            "occurrences": 1,
            "last_logical_time": 35,
            "summary": "制动压力状态在去重窗口内重复上报。",
        },
        {
            "record_id": "HIS-AN-004",
            "check_id": "C-D4-01",
            "device_id": "D4",
            "type": "STALE",
            "occurrences": 1,
            "last_logical_time": 50,
            "summary": "门禁联锁状态上报曾超过周期阈值。",
        },
        {
            "record_id": "HIS-AN-005",
            "check_id": "C-D5-01",
            "device_id": "D5",
            "type": "MISSING",
            "occurrences": 1,
            "last_logical_time": 90,
            "summary": "综合联锁校验曾因上游断链漏报。",
        },
    ]


def generate_dataset(
    seed=20261204,
    device_count=6,
    chain_depth=5,
    event_horizon=120,
    detection_interval=20,
    stale_multiplier=2.0,
    duplicate_window=3,
    change_time=60,
    replay_jitter=3,
    apply_change=True,
):
    """Generate one complete sample.

    The no-change baseline is produced by calling this function again with
    apply_change=False.  Fault injection occurs after all random decisions,
    so the baseline and changed runs share the same pre-change timeline.
    """

    params = sample_parameters(
        seed=seed,
        device_count=device_count,
        chain_depth=chain_depth,
        event_horizon=event_horizon,
        detection_interval=detection_interval,
        stale_multiplier=stale_multiplier,
        duplicate_window=duplicate_window,
        change_time=change_time,
        replay_jitter=replay_jitter,
    )
    rng = random.Random(params["seed"])
    node_ids = ["L%d" % index for index in range(1, params["chain_depth"] + 1)]
    nodes = []
    for index, node_id in enumerate(node_ids, start=1):
        allowed = ["HEARTBEAT", "RUNNING"]
        if index % 2 == 0:
            allowed.append("FAULT")
        nodes.append(
            {
                "node_id": node_id,
                "name": "采集链路节点-%02d" % index,
                "upstreams": [] if index == 1 else [node_ids[index - 2]],
                "allowed_status_types": allowed,
            }
        )
    nodes_by_id = {node["node_id"]: node for node in nodes}

    checks = []
    devices = []
    for index in range(params["device_count"]):
        device_id = "D%d" % (index + 1)
        ingress = node_ids[_attach_node_index(index, params["chain_depth"]) - 1]
        check_specs = _default_checks(device_id)
        check_ids = []
        for check_id, description in check_specs:
            check_ids.append(check_id)
            checks.append(
                {
                    "check_id": check_id,
                    "device_id": device_id,
                    "subsystem": _subsystem_for(index),
                    "detection_node": ingress,
                    "description": description,
                    "detection_period": params["detection_interval"],
                    "detection_offset": params["detection_offset"],
                }
            )
        devices.append(
            {
                "device_id": device_id,
                "subsystem": _subsystem_for(index),
                "check_ids": check_ids,
                "report_period": _period_for(index),
                "ingress_node": ingress,
                "status_types": list(nodes_by_id[ingress]["allowed_status_types"]),
            }
        )

    state_events = []
    state_counter = 0
    for device_index, device in enumerate(devices):
        status_types = device["status_types"]
        period = device["report_period"]
        logical_time = period
        while logical_time <= params["event_horizon"]:
            state_counter += 1
            status_type = status_types[rng.randrange(len(status_types))]
            state_events.append(
                {
                    "event_id": "SE-%04d" % state_counter,
                    "logical_time": int(logical_time),
                    "device_id": device["device_id"],
                    "state_type": status_type,
                    "link_node": device["ingress_node"],
                    "sequence": device_index,
                    "injected": False,
                }
            )
            logical_time += period

    detection_events = []
    detection_counter = 0
    for check_index, check in enumerate(checks):
        logical_time = check["detection_offset"]
        while logical_time <= params["event_horizon"]:
            detection_counter += 1
            detection_events.append(
                {
                    "event_id": "DE-%04d" % detection_counter,
                    "logical_time": int(logical_time),
                    "check_id": check["check_id"],
                    "device_id": check["device_id"],
                    "detection_node": check["detection_node"],
                    "conclusion": "PASS",
                    "value": 80 + rng.randrange(21),
                    "sequence": check_index,
                    "injected": False,
                }
            )
            logical_time += params["detection_interval"]

    state_events.sort(key=lambda item: (item["logical_time"], item["event_id"]))
    detection_events.sort(key=lambda item: (item["logical_time"], item["event_id"]))

    plan = _build_change_plan(params, nodes_by_id, devices, checks)
    applied_injections = []
    detected_injected_duplicate = None

    if apply_change:
        changed = params["change_time"]
        for device_id, span in (("D2", 15), ("D4", 12)):
            before_count = len(state_events)
            state_events = [
                event
                for event in state_events
                if not (
                    event["device_id"] == device_id
                    and changed <= event["logical_time"] < changed + span
                )
            ]
            removed = before_count - len(state_events)
            if removed:
                applied_injections.append(
                    {
                        "kind": "DROP_STATE_REPORTS",
                        "target": device_id,
                        "removed_count": removed,
                        "window": [changed, changed + span],
                    }
                )

        source_event = None
        for event in state_events:
            if (
                event["device_id"] == "D3"
                and event["logical_time"] == changed
                and not event["injected"]
            ):
                source_event = event
                break
        if source_event is not None:
            state_counter += 1
            duplicate = dict(source_event)
            duplicate["event_id"] = "SE-%04d" % state_counter
            duplicate["logical_time"] = changed + 3
            duplicate["injected"] = True
            duplicate["duplicate_of"] = source_event["event_id"]
            state_events.append(duplicate)
            detected_injected_duplicate = duplicate["event_id"]
            applied_injections.append(
                {
                    "kind": "DUPLICATE_STATE",
                    "target": "D3",
                    "logical_time": duplicate["logical_time"],
                    "duplicate_of": source_event["event_id"],
                }
            )
        state_events.sort(key=lambda item: (item["logical_time"], item["event_id"]))

        drop_specs = [
            ("C-D2-02", 60),
            ("C-D3-02", 80),
            ("C-D5-01", 100),
        ]
        for check_id, logical_time in drop_specs:
            keep = []
            removed = None
            for event in detection_events:
                if (
                    event["check_id"] == check_id
                    and event["logical_time"] == logical_time
                    and not event["injected"]
                ):
                    removed = event
                    continue
                keep.append(event)
            if removed is not None:
                detection_events = keep
                applied_injections.append(
                    {
                        "kind": "DROP_DETECTION",
                        "target": check_id,
                        "logical_time": logical_time,
                        "removed_event_id": removed["event_id"],
                    }
                )
        detection_events.sort(key=lambda item: (item["logical_time"], item["event_id"]))

    dataset = {
        "meta": {
            "generator": "safe_link.generator.v1",
            "seed": params["seed"],
            "parameters": params,
            "apply_change": bool(apply_change),
            "run_kind": "CHANGED" if apply_change else "BASELINE",
            "deterministic": True,
        },
        "devices": devices,
        "check_items": checks,
        "topology": {"nodes": nodes},
        "state_events": state_events,
        "detection_events": detection_events,
        "change_plan": plan,
        "applied_injections": applied_injections,
        "historical_anomalies": _history_anomalies(),
        "rollback_history": _history_records(plan["plan_id"]),
    }
    summary = validate_dataset(dataset)
    if not summary["ok"]:
        raise SampleValidationError(summary)
    return dataset


def generate_baseline(**kwargs):
    kwargs["apply_change"] = False
    return generate_dataset(**kwargs)


def _normalized_issue(code, category, message, **details):
    issue = {
        "code": code,
        "category": category,
        "message": message,
    }
    for key in sorted(details):
        if details[key] is not None:
            issue[key] = details[key]
    return issue


def _find_cycle(nodes_by_id):
    colors = {}
    stack = []

    def visit(node_id):
        colors[node_id] = 1
        stack.append(node_id)
        for upstream in nodes_by_id[node_id]["upstreams"]:
            if upstream not in nodes_by_id:
                continue
            state = colors.get(upstream, 0)
            if state == 1:
                position = stack.index(upstream)
                return stack[position:] + [upstream]
            if state == 0:
                cycle = visit(upstream)
                if cycle:
                    return cycle
        stack.pop()
        colors[node_id] = 2
        return None

    for node_id in sorted(nodes_by_id):
        if colors.get(node_id, 0) == 0:
            cycle = visit(node_id)
            if cycle:
                return cycle
    return None


def _validation_summary(issues):
    issues.sort(
        key=lambda item: (
            item["category"],
            item["code"],
            json.dumps(item, ensure_ascii=False, sort_keys=True),
        )
    )
    by_category = {}
    for issue in issues:
        by_category[issue["category"]] = by_category.get(issue["category"], 0) + 1
    return {
        "ok": len(issues) == 0,
        "error_code": ERROR_OK if not issues else ERROR_SAMPLE_INVALID,
        "issue_count": len(issues),
        "by_category": {key: by_category[key] for key in sorted(by_category)},
        "issues": issues,
        "normalization": "category/code/message/refs sorted; counts grouped by category",
    }


def validate_dataset(dataset):
    """Validate references, topology acyclicity, and event-time monotonicity."""

    issues = []
    if not isinstance(dataset, dict):
        return _validation_summary(
            [
                _normalized_issue(
                    "E_DATASET_NOT_OBJECT",
                    "structure",
                    "样本根节点必须是 JSON 对象",
                )
            ]
        )

    def list_field(value, field_name):
        if not isinstance(value, list):
            issues.append(
                _normalized_issue(
                    "E_FIELD_TYPE_INVALID",
                    "structure",
                    "字段必须是数组",
                    field=field_name,
                )
            )
            return []
        return value

    def object_field(value, field_name):
        if not isinstance(value, dict):
            issues.append(
                _normalized_issue(
                    "E_FIELD_TYPE_INVALID",
                    "structure",
                    "字段必须是对象",
                    field=field_name,
                )
            )
            return {}
        return value

    def dict_items(value, field_name):
        result = []
        for index, item in enumerate(value):
            if isinstance(item, dict):
                result.append(item)
            else:
                issues.append(
                    _normalized_issue(
                        "E_ARRAY_ITEM_TYPE_INVALID",
                        "structure",
                        "数组元素必须是对象",
                        field=field_name,
                        index=index,
                    )
                )
        return result

    devices = dict_items(list_field(dataset.get("devices", []), "devices"), "devices")
    checks = dict_items(list_field(dataset.get("check_items", []), "check_items"), "check_items")
    topology = object_field(dataset.get("topology", {}), "topology")
    nodes = dict_items(list_field(topology.get("nodes", []), "topology.nodes"), "topology.nodes")
    state_events = dict_items(list_field(dataset.get("state_events", []), "state_events"), "state_events")
    detection_events = dict_items(
        list_field(dataset.get("detection_events", []), "detection_events"),
        "detection_events",
    )
    plan = object_field(dataset.get("change_plan", {}), "change_plan")

    device_by_id = {item.get("device_id"): item for item in devices}
    check_by_id = {item.get("check_id"): item for item in checks}
    node_by_id = {item.get("node_id"): item for item in nodes}

    if len(device_by_id) != len(devices):
        issues.append(_normalized_issue("E_DEVICE_ID_DUPLICATE", "device_reference", "设备标识重复"))
    if len(check_by_id) != len(checks):
        issues.append(_normalized_issue("E_CHECK_ID_DUPLICATE", "device_reference", "检测项标识重复"))
    if len(node_by_id) != len(nodes):
        issues.append(_normalized_issue("E_NODE_ID_DUPLICATE", "topology", "链路节点标识重复"))

    for device in devices:
        device_id = device.get("device_id")
        ingress = device.get("ingress_node")
        if ingress not in node_by_id:
            issues.append(
                _normalized_issue(
                    "E_DEVICE_NODE_MISSING",
                    "device_reference",
                    "设备引用了不存在的链路节点",
                    device_id=device_id,
                    missing_ref=ingress,
                )
            )
        for check_id in device.get("check_ids", []):
            if check_id not in check_by_id:
                issues.append(
                    _normalized_issue(
                        "E_DEVICE_CHECK_MISSING",
                        "device_reference",
                        "设备引用了不存在的检测项",
                        device_id=device_id,
                        missing_ref=check_id,
                    )
                )

    for check in checks:
        check_id = check.get("check_id")
        device_id = check.get("device_id")
        node_id = check.get("detection_node")
        if device_id not in device_by_id:
            issues.append(
                _normalized_issue(
                    "E_CHECK_DEVICE_MISSING",
                    "device_reference",
                    "检测项引用了不存在的设备",
                    check_id=check_id,
                    missing_ref=device_id,
                )
            )
        elif check_id not in device_by_id[device_id].get("check_ids", []):
            issues.append(
                _normalized_issue(
                    "E_CHECK_BACK_REFERENCE",
                    "device_reference",
                    "检测项未出现在所属设备的检测项集合中",
                    check_id=check_id,
                    device_id=device_id,
                )
            )
        if node_id not in node_by_id:
            issues.append(
                _normalized_issue(
                    "E_CHECK_NODE_MISSING",
                    "device_reference",
                    "检测项引用了不存在的检测节点",
                    check_id=check_id,
                    missing_ref=node_id,
                )
            )

    for node in nodes:
        node_id = node.get("node_id")
        upstreams = node.get("upstreams", [])
        if not isinstance(upstreams, list):
            issues.append(
                _normalized_issue(
                    "E_UPSTREAMS_TYPE_INVALID",
                    "topology",
                    "节点上游连接必须是数组",
                    node_id=node_id,
                )
            )
            upstreams = []
        for upstream in upstreams:
            if upstream not in node_by_id:
                issues.append(
                    _normalized_issue(
                        "E_UPSTREAM_NODE_MISSING",
                        "topology",
                        "链路节点引用了不存在的上游节点",
                        node_id=node_id,
                        missing_ref=upstream,
                    )
                )
    cycle = _find_cycle(node_by_id)
    if cycle:
        issues.append(
            _normalized_issue(
                "E_TOPOLOGY_CYCLE",
                "topology",
                "链路拓扑存在环",
                cycle=cycle,
            )
        )

    for event in state_events:
        device_id = event.get("device_id")
        if device_id not in device_by_id:
            issues.append(
                _normalized_issue(
                    "E_STATE_DEVICE_MISSING",
                    "device_reference",
                    "状态上报事件引用了不存在的设备",
                    event_id=event.get("event_id"),
                    missing_ref=device_id,
                )
            )
        link_node = event.get("link_node")
        if link_node not in node_by_id:
            issues.append(
                _normalized_issue(
                    "E_STATE_NODE_MISSING",
                    "device_reference",
                    "状态上报事件引用了不存在的链路节点",
                    event_id=event.get("event_id"),
                    missing_ref=link_node,
                )
            )
        elif device_id in device_by_id:
            ingress = device_by_id[device_id].get("ingress_node")
            if link_node != ingress:
                issues.append(
                    _normalized_issue(
                        "E_STATE_NODE_MISMATCH",
                        "device_reference",
                        "状态事件节点与设备入口节点不一致",
                        event_id=event.get("event_id"),
                        device_id=device_id,
                        expected_ref=ingress,
                        actual_ref=link_node,
                    )
                )
            allowed = node_by_id[link_node].get("allowed_status_types", [])
            if event.get("state_type") not in allowed:
                issues.append(
                    _normalized_issue(
                        "E_STATE_TYPE_NOT_ALLOWED",
                        "device_reference",
                        "状态上报类型不在链路节点允许集合中",
                        event_id=event.get("event_id"),
                        state_type=event.get("state_type"),
                        link_node=link_node,
                    )
                )
    for event in detection_events:
        device_id = event.get("device_id")
        check_id = event.get("check_id")
        if device_id not in device_by_id:
            issues.append(
                _normalized_issue(
                    "E_DETECTION_DEVICE_MISSING",
                    "device_reference",
                    "检测事件引用了不存在的设备",
                    event_id=event.get("event_id"),
                    missing_ref=device_id,
                )
            )
        if check_id not in check_by_id:
            issues.append(
                _normalized_issue(
                    "E_DETECTION_CHECK_MISSING",
                    "device_reference",
                    "检测事件引用了不存在的检测项",
                    event_id=event.get("event_id"),
                    missing_ref=check_id,
                )
            )
        elif check_by_id[check_id].get("device_id") != device_id:
            issues.append(
                _normalized_issue(
                    "E_DETECTION_DEVICE_MISMATCH",
                    "device_reference",
                    "检测事件的设备与检测项所属设备不一致",
                    event_id=event.get("event_id"),
                    check_id=check_id,
                    expected_ref=check_by_id[check_id].get("device_id"),
                    actual_ref=device_id,
                )
            )
        if check_id in check_by_id:
            expected_node = check_by_id[check_id].get("detection_node")
            if event.get("detection_node") != expected_node:
                issues.append(
                    _normalized_issue(
                        "E_DETECTION_NODE_MISMATCH",
                        "device_reference",
                        "检测事件的检测节点与检测项声明不一致",
                        event_id=event.get("event_id"),
                        check_id=check_id,
                        expected_ref=expected_node,
                        actual_ref=event.get("detection_node"),
                    )
                )
        if event.get("detection_node") not in node_by_id:
            issues.append(
                _normalized_issue(
                    "E_DETECTION_NODE_MISSING",
                    "device_reference",
                    "检测事件引用了不存在的检测节点",
                    event_id=event.get("event_id"),
                    missing_ref=event.get("detection_node"),
                )
            )

    plan_devices = plan.get("devices", [])
    if not isinstance(plan_devices, list):
        issues.append(
            _normalized_issue(
                "E_FIELD_TYPE_INVALID",
                "structure",
                "字段必须是数组",
                field="change_plan.devices",
            )
        )
        plan_devices = []
    plan_nodes = plan.get("link_nodes", [])
    if not isinstance(plan_nodes, list):
        issues.append(
            _normalized_issue(
                "E_FIELD_TYPE_INVALID",
                "structure",
                "字段必须是数组",
                field="change_plan.link_nodes",
            )
        )
        plan_nodes = []
    for device_id in plan_devices:
        if device_id not in device_by_id:
            issues.append(
                _normalized_issue(
                    "E_PLAN_DEVICE_MISSING",
                    "device_reference",
                    "变更方案引用了不存在的设备",
                    missing_ref=device_id,
                )
            )
    for node_id in plan_nodes:
        if node_id not in node_by_id:
            issues.append(
                _normalized_issue(
                    "E_PLAN_NODE_MISSING",
                    "device_reference",
                    "变更方案引用了不存在的链路节点",
                    missing_ref=node_id,
                )
            )

    def check_monotonic(events, event_group):
        previous = None
        for event in events:
            current = event.get("logical_time")
            if not isinstance(current, int) and not isinstance(current, float):
                issues.append(
                    _normalized_issue(
                        "E_EVENT_TIME_INVALID",
                        "event_time",
                        "事件逻辑时刻不是数值",
                        event_group=event_group,
                        event_id=event.get("event_id"),
                    )
                )
                continue
            if previous is not None and current < previous:
                issues.append(
                    _normalized_issue(
                        "E_EVENT_TIME_NOT_MONOTONIC",
                        "event_time",
                        "事件逻辑时刻非单调递增",
                        event_group=event_group,
                        event_id=event.get("event_id"),
                        previous_time=previous,
                        current_time=current,
                    )
                )
            previous = current

    check_monotonic(state_events, "state_events")
    check_monotonic(detection_events, "detection_events")

    seen_state_ids = set()
    for event in state_events:
        event_id = event.get("event_id")
        if event_id in seen_state_ids:
            issues.append(
                _normalized_issue(
                    "E_EVENT_ID_DUPLICATE",
                    "event_time",
                    "状态事件标识重复",
                    event_id=event_id,
                )
            )
        seen_state_ids.add(event_id)
    seen_detection_ids = set()
    for event in detection_events:
        event_id = event.get("event_id")
        if event_id in seen_detection_ids:
            issues.append(
                _normalized_issue(
                    "E_EVENT_ID_DUPLICATE",
                    "event_time",
                    "检测事件标识重复",
                    event_id=event_id,
                )
            )
        seen_detection_ids.add(event_id)

    return _validation_summary(issues)


def load_dataset(path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except json.JSONDecodeError as error:
        raise SampleValidationError(
            _validation_summary(
                [
                    _normalized_issue(
                        "E_SAMPLE_JSON_INVALID",
                        "structure",
                        "样本 JSON 无法解析",
                        line=error.lineno,
                        column=error.colno,
                    )
                ]
            )
        )
    summary = validate_dataset(data)
    if not summary["ok"]:
        raise SampleValidationError(summary)
    return data


def dumps(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def pretty(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2)

