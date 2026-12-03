"""Propagation, anomaly, risk, rollback, and baseline-diff analysis."""

import json

from .generator import generate_baseline, generate_dataset, validate_dataset


ANOMALY_WEIGHTS = {
    "MISSING": 4.0,
    "STALE": 2.0,
    "DUPLICATE": 1.0,
}
PROPAGATION_WEIGHTS = {
    "DIRECT": 2.0,
    "INDIRECT": 1.0,
}
HISTORY_WEIGHT_PER_EVENT = 0.5
HISTORY_SCORE_CAP = 3.0
AFFECTED_COUNT_WEIGHT = 0.25
AFFECTED_COUNT_CAP = 2.0
GRADE_THRESHOLDS = {
    "LOW": 4.0,
    "MEDIUM": 7.0,
    "HIGH": 10.0,
}
ACTION_PHASE = {
    "QUIESCE": 0,
    "RESTORE_ROUTE": 1,
    "RESET_DEVICE": 2,
    "REPLAY_EVENTS": 3,
    "VERIFY": 4,
}


def _copy(value):
    return json.loads(json.dumps(value, ensure_ascii=False))


def _event_sort(events):
    events.sort(key=lambda item: (item["logical_time"], item["event_id"]))


def _link_path(node_ids):
    return ["link:%s" % item for item in node_ids]


def build_dependency_graph(dataset):
    nodes = dataset["topology"]["nodes"]
    nodes_by_id = {node["node_id"]: node for node in nodes}
    devices = {item["device_id"]: item for item in dataset["devices"]}
    checks = {item["check_id"]: item for item in dataset["check_items"]}
    node_children = {node_id: [] for node_id in nodes_by_id}
    attach_children = {node_id: [] for node_id in nodes_by_id}
    device_checks = {}
    for node in nodes:
        for upstream in node["upstreams"]:
            node_children.setdefault(upstream, []).append(node["node_id"])
    for key in node_children:
        node_children[key] = sorted(node_children[key])
    for device_id, device in devices.items():
        attach_children.setdefault(device["ingress_node"], []).append(device_id)
        device_checks[device_id] = sorted(device["check_ids"])
    for key in attach_children:
        attach_children[key] = sorted(attach_children[key])

    edges = []
    for upstream in sorted(node_children):
        for downstream in node_children[upstream]:
            edges.append({"from": "link:%s" % upstream, "to": "link:%s" % downstream, "kind": "link"})
    for node_id in sorted(attach_children):
        for device_id in attach_children[node_id]:
            edges.append({"from": "link:%s" % node_id, "to": "device:%s" % device_id, "kind": "attach"})
    for device_id in sorted(device_checks):
        for check_id in device_checks[device_id]:
            edges.append({"from": "device:%s" % device_id, "to": "check:%s" % check_id, "kind": "check"})
    return {
        "nodes_by_id": nodes_by_id,
        "devices_by_id": devices,
        "checks_by_id": checks,
        "node_children": node_children,
        "attach_children": attach_children,
        "device_checks": device_checks,
        "edges": edges,
    }


def _descendant_links(graph, start_node):
    result = []
    seen = {start_node}
    queue = []
    for child in graph["node_children"].get(start_node, []):
        queue.append((child, [start_node, child]))
    while queue:
        current, path = queue.pop(0)
        if current in seen:
            continue
        seen.add(current)
        result.append((current, path))
        for child in graph["node_children"].get(current, []):
            queue.append((child, path + [child]))
    return result


def _better_path(existing, candidate, impact_type):
    priority = 0 if impact_type == "DIRECT" else 1
    if existing is None:
        return {"path": candidate, "priority": priority}
    existing_priority = existing["priority"]
    key = (priority, len(candidate), candidate)
    if key < (existing_priority, len(existing["path"]), existing["path"]):
        return {"path": candidate, "priority": priority}
    return existing


def derive_affected(dataset):
    graph = build_dependency_graph(dataset)
    plan = dataset["change_plan"]
    target_devices = set(plan.get("devices", []))
    target_nodes = set(plan.get("link_nodes", []))

    direct_devices = set(target_devices)
    for node_id in target_nodes:
        for device_id in graph["attach_children"].get(node_id, []):
            direct_devices.add(device_id)

    check_paths = {}
    for device_id in sorted(direct_devices):
        for check_id in graph["device_checks"].get(device_id, []):
            candidate = ["device:%s" % device_id, "check:%s" % check_id]
            existing = check_paths.get(check_id)
            better = _better_path(existing, candidate, "DIRECT")
            if better is not None:
                check_paths[check_id] = better

    indirect_devices = set()
    for node_id in sorted(target_nodes):
        for downstream, link_path in _descendant_links(graph, node_id):
            for device_id in graph["attach_children"].get(downstream, []):
                if device_id in direct_devices:
                    continue
                indirect_devices.add(device_id)
                for check_id in graph["device_checks"].get(device_id, []):
                    candidate = _link_path(link_path) + [
                        "device:%s" % device_id,
                        "check:%s" % check_id,
                    ]
                    better = _better_path(check_paths.get(check_id), candidate, "INDIRECT")
                    if better is not None:
                        check_paths[check_id] = better

    for device_id in sorted(target_devices):
        device = graph["devices_by_id"].get(device_id)
        if not device:
            continue
        ingress = device["ingress_node"]
        for downstream, link_path in _descendant_links(graph, ingress):
            for affected_device_id in graph["attach_children"].get(downstream, []):
                if affected_device_id in direct_devices:
                    continue
                indirect_devices.add(affected_device_id)
                for check_id in graph["device_checks"].get(affected_device_id, []):
                    candidate = (
                        ["device:%s" % device_id]
                        + _link_path(link_path)
                        + ["device:%s" % affected_device_id, "check:%s" % check_id]
                    )
                    better = _better_path(check_paths.get(check_id), candidate, "INDIRECT")
                    if better is not None:
                        check_paths[check_id] = better

    direct_check_ids = set()
    for device_id in direct_devices:
        direct_check_ids.update(graph["device_checks"].get(device_id, []))
    indirect_check_ids = set()
    for device_id in indirect_devices:
        indirect_check_ids.update(graph["device_checks"].get(device_id, []))
    indirect_check_ids.difference_update(direct_check_ids)

    checks = []
    for check_id in sorted(check_paths):
        item = graph["checks_by_id"][check_id]
        if check_id in direct_check_ids:
            impact_type = "DIRECT"
            path = check_paths[check_id]["path"]
            if path[0].startswith("link:"):
                source_kind = "LINK"
                source_id = path[0].split(":", 1)[1]
            else:
                source_kind = "DEVICE"
                source_id = path[0].split(":", 1)[1]
        else:
            impact_type = "INDIRECT"
            path = check_paths[check_id]["path"]
            if path[0].startswith("link:"):
                source_kind = "LINK"
                source_id = path[0].split(":", 1)[1]
            else:
                source_kind = "DEVICE"
                source_id = path[0].split(":", 1)[1]
        checks.append(
            {
                "check_id": check_id,
                "device_id": item["device_id"],
                "subsystem": item["subsystem"],
                "description": item["description"],
                "impact_type": impact_type,
                "source_kind": source_kind,
                "source_id": source_id,
                "path": path,
            }
        )

    descriptors = []
    for device_id in sorted(direct_devices | indirect_devices):
        device = graph["devices_by_id"].get(device_id)
        if not device:
            continue
        impact_type = "DIRECT" if device_id in direct_devices else "INDIRECT"
        check_ids = graph["device_checks"].get(device_id, [])
        path = None
        for check in checks:
            if check["device_id"] == device_id:
                device_path = check["path"][:-1]
                if path is None or (len(path), path) > (len(device_path), device_path):
                    path = device_path
        descriptors.append(
            {
                "device_id": device_id,
                "subsystem": device["subsystem"],
                "impact_type": impact_type,
                "check_ids": check_ids,
                "path": path or [],
            }
        )

    return {
        "direct_device_ids": sorted(direct_devices),
        "indirect_device_ids": sorted(indirect_devices),
        "direct_check_ids": sorted(direct_check_ids),
        "indirect_check_ids": sorted(indirect_check_ids),
        "checks": checks,
        "devices": descriptors,
        "graph": {
            "node_count": len(graph["nodes_by_id"]),
            "device_count": len(graph["devices_by_id"]),
            "check_count": len(graph["checks_by_id"]),
            "edge_count": len(graph["edges"]),
            "edges": graph["edges"],
        },
    }


def _state_anomalies(dataset, params):
    stale = []
    duplicates = []
    events_by_device = {}
    for event in dataset["state_events"]:
        events_by_device.setdefault(event["device_id"], []).append(event)
    for events in events_by_device.values():
        events.sort(key=lambda item: (item["logical_time"], item["event_id"]))
    device_by_id = {item["device_id"]: item for item in dataset["devices"]}
    check_ids_by_device = {
        item["device_id"]: list(item["check_ids"]) for item in dataset["devices"]
    }
    for device_id in sorted(events_by_device):
        device = device_by_id.get(device_id)
        if not device:
            continue
        events = events_by_device[device_id]
        threshold = round(
            device["report_period"] * params["stale_multiplier"], 4
        )
        for index in range(1, len(events)):
            previous = events[index - 1]
            current = events[index]
            gap = current["logical_time"] - previous["logical_time"]
            if gap > threshold:
                stale.append(
                    {
                        "type": "STALE",
                        "device_id": device_id,
                        "window": [previous["logical_time"], current["logical_time"]],
                        "gap": gap,
                        "threshold": threshold,
                        "report_period": device["report_period"],
                        "event_ids": [previous["event_id"], current["event_id"]],
                        "affected_check_ids": sorted(check_ids_by_device.get(device_id, [])),
                    }
                )
        by_type = {}
        for event in events:
            by_type.setdefault(event["state_type"], []).append(event)
        for state_type in sorted(by_type):
            sequence = by_type[state_type]
            for index in range(1, len(sequence)):
                previous = sequence[index - 1]
                current = sequence[index]
                gap = current["logical_time"] - previous["logical_time"]
                if 0 < gap <= params["duplicate_window"]:
                    duplicates.append(
                        {
                            "type": "DUPLICATE",
                            "device_id": device_id,
                            "state_type": state_type,
                            "window": [previous["logical_time"], current["logical_time"]],
                            "gap": gap,
                            "duplicate_window": params["duplicate_window"],
                            "event_ids": [previous["event_id"], current["event_id"]],
                            "affected_check_ids": sorted(check_ids_by_device.get(device_id, [])),
                        }
                    )
    return stale, duplicates, events_by_device


def _expected_slots(check, params):
    offset = check.get("detection_offset", params["detection_offset"])
    period = check.get("detection_period", params["detection_interval"])
    slots = []
    logical_time = offset
    while logical_time <= params["event_horizon"]:
        slots.append(logical_time)
        logical_time += period
    return slots


def evaluate_dataset(dataset):
    params = dataset["meta"]["parameters"]
    stale, duplicates, events_by_device = _state_anomalies(dataset, params)
    missing = []
    detection_by_check = {}
    for event in dataset["detection_events"]:
        detection_by_check.setdefault(event["check_id"], []).append(event)
    for events in detection_by_check.values():
        events.sort(key=lambda item: (item["logical_time"], item["event_id"]))

    check_by_id = {item["check_id"]: item for item in dataset["check_items"]}
    for check_id in sorted(check_by_id):
        check = check_by_id[check_id]
        events = detection_by_check.get(check_id, [])
        slots = _expected_slots(check, params)
        missing_slots = []
        for slot in slots:
            matched = [
                item
                for item in events
                if abs(item["logical_time"] - slot) <= params["detection_tolerance"]
            ]
            if not matched:
                missing_slots.append(slot)
        if missing_slots:
            missing.append(
                {
                    "type": "MISSING",
                    "check_id": check_id,
                    "device_id": check["device_id"],
                    "detection_node": check["detection_node"],
                    "missing_slots": missing_slots,
                    "expected_slot_count": len(slots),
                    "actual_event_count": len(events),
                    "window_tolerance": params["detection_tolerance"],
                }
            )

    stale_by_device = {}
    for item in stale:
        stale_by_device.setdefault(item["device_id"], []).append(item)
    duplicate_by_device = {}
    for item in duplicates:
        duplicate_by_device.setdefault(item["device_id"], []).append(item)
    missing_by_check = {item["check_id"]: item for item in missing}

    check_results = []
    conclusions = {}
    anomaly_check_items = []
    for check_id in sorted(check_by_id):
        check = check_by_id[check_id]
        device_id = check["device_id"]
        types = []
        reasons = []
        for item in stale_by_device.get(device_id, []):
            if "STALE" not in types:
                types.append("STALE")
            reasons.append(_copy(item))
        for item in duplicate_by_device.get(device_id, []):
            if "DUPLICATE" not in types:
                types.append("DUPLICATE")
            reasons.append(_copy(item))
        if check_id in missing_by_check:
            if "MISSING" not in types:
                types.append("MISSING")
            reasons.append(_copy(missing_by_check[check_id]))
        types.sort()
        if "MISSING" in types:
            conclusion = "MISSING"
        elif "STALE" in types and "DUPLICATE" in types:
            conclusion = "STALE+DUPLICATE"
        elif "STALE" in types:
            conclusion = "STALE"
        elif "DUPLICATE" in types:
            conclusion = "DUPLICATE"
        else:
            conclusion = "PASS"
        conclusions[check_id] = conclusion
        result = {
            "check_id": check_id,
            "device_id": device_id,
            "impact_node": check["detection_node"],
            "anomaly_types": types,
            "conclusion": conclusion,
            "reasons": reasons,
            "detection_events": [_copy(item) for item in detection_by_check.get(check_id, [])],
            "expected_slots": _expected_slots(check, params),
            "missing_slots": missing_by_check.get(check_id, {}).get("missing_slots", []),
        }
        check_results.append(result)
        if types:
            anomaly_check_items.append(
                {
                    "check_id": check_id,
                    "device_id": device_id,
                    "anomaly_types": types,
                    "conclusion": conclusion,
                    "reasons": [_copy(item) for item in reasons],
                }
            )

    summary = {
        "state_event_count": len(dataset["state_events"]),
        "detection_event_count": len(dataset["detection_events"]),
        "STALE": len(stale),
        "DUPLICATE": len(duplicates),
        "MISSING": len(missing),
        "anomaly_check_count": len(anomaly_check_items),
    }
    return {
        "check_results": check_results,
        "check_by_id": {item["check_id"]: item for item in check_results},
        "conclusions": conclusions,
        "state_anomalies": stale + duplicates,
        "detection_anomalies": missing,
        "anomaly_check_items": anomaly_check_items,
        "summary": summary,
    }


def _grade_for_score(score):
    if score < GRADE_THRESHOLDS["LOW"]:
        return "LOW"
    if score < GRADE_THRESHOLDS["MEDIUM"]:
        return "MEDIUM"
    if score < GRADE_THRESHOLDS["HIGH"]:
        return "HIGH"
    return "CRITICAL"


def _history_frequency(dataset):
    result = {}
    for item in dataset.get("historical_anomalies", []):
        check_id = item.get("check_id")
        if not check_id:
            continue
        count = item.get("occurrences", 1)
        if not isinstance(count, int):
            count = 1
        result[check_id] = result.get(check_id, 0) + count
    return result


def calculate_risk(dataset, affected, after_evaluation):
    affected_count = len(affected["checks"])
    affected_component = round(
        min(AFFECTED_COUNT_CAP, AFFECTED_COUNT_WEIGHT * affected_count), 4
    )
    history = _history_frequency(dataset)
    items = []
    counts = {"LOW": 0, "MEDIUM": 0, "HIGH": 0, "CRITICAL": 0}
    for check in affected["checks"]:
        evaluation = after_evaluation["check_by_id"][check["check_id"]]
        anomaly_types = list(evaluation["anomaly_types"])
        direct_weight = PROPAGATION_WEIGHTS[check["impact_type"]]
        impact_score = round(direct_weight + affected_component, 4)
        anomaly_weights = {}
        for anomaly_type in anomaly_types:
            anomaly_weights[anomaly_type] = ANOMALY_WEIGHTS[anomaly_type]
        anomaly_component = round(sum(anomaly_weights.values()), 4)
        history_occurrences = int(history.get(check["check_id"], 0))
        history_score = round(
            min(HISTORY_SCORE_CAP, HISTORY_WEIGHT_PER_EVENT * history_occurrences), 4
        )
        severity_score = round(anomaly_component + history_score, 4)
        risk_score = round(impact_score + severity_score, 4)
        risk_grade = _grade_for_score(risk_score)
        counts[risk_grade] += 1
        anomaly_occurrences = {}
        for reason in evaluation["reasons"]:
            anomaly_type = reason["type"]
            anomaly_occurrences[anomaly_type] = anomaly_occurrences.get(anomaly_type, 0) + 1
        rationale = {
            "formula": {
                "impact": "propagation_weight + min(2.0, 0.25 * affected_check_count)",
                "severity": "sum(anomaly_type_weights) + min(3.0, 0.5 * history_occurrences)",
                "risk_score": "impact_score + severity_score",
            },
            "affected_checks_total": affected_count,
            "propagation_type": check["impact_type"],
            "propagation_weight": direct_weight,
            "affected_count_component": affected_component,
            "impact_score": impact_score,
            "anomaly_types": anomaly_types,
            "anomaly_occurrences": anomaly_occurrences,
            "anomaly_type_weights": anomaly_weights,
            "anomaly_weight_sum": anomaly_component,
            "history_occurrences": history_occurrences,
            "history_weight_per_event": HISTORY_WEIGHT_PER_EVENT,
            "history_score": history_score,
            "severity_score": severity_score,
            "risk_score": risk_score,
            "grade_thresholds": {
                "LOW": "score < 4.0",
                "MEDIUM": "4.0 <= score < 7.0",
                "HIGH": "7.0 <= score < 10.0",
                "CRITICAL": "score >= 10.0",
            },
            "path": check["path"],
        }
        items.append(
            {
                "check_id": check["check_id"],
                "device_id": check["device_id"],
                "subsystem": check["subsystem"],
                "description": check["description"],
                "impact_type": check["impact_type"],
                "path": check["path"],
                "risk_grade": risk_grade,
                "risk_level": risk_grade,
                "risk_score": risk_score,
                "impact_score": impact_score,
                "severity_score": severity_score,
                "anomaly_types": anomaly_types,
                "history_occurrences": history_occurrences,
                "rationale": rationale,
            }
        )

    critical = [item["check_id"] for item in items if item["risk_grade"] == "CRITICAL"]
    high = [item["check_id"] for item in items if item["risk_grade"] == "HIGH"]
    if critical:
        decision = "BLOCK"
        label = "阻断"
        reason = "存在 CRITICAL 风险检测项：%s" % ", ".join(critical)
        conditions = [
            "先修复 CRITICAL 检测项对应链路或设备的异常",
            "按调整后的回滚序列演练并确认无不可容忍差异",
            "重新生成样本后复核风险分级",
        ]
    elif high:
        decision = "CONDITIONAL"
        label = "带条件放行"
        reason = "存在 HIGH 风险检测项：%s" % ", ".join(high)
        conditions = ["完成高风险项整改并保留回滚窗口"]
    else:
        decision = "PASS"
        label = "放行"
        reason = "未发现 HIGH 或 CRITICAL 风险检测项"
        conditions = []
    return {
        "items": items,
        "counts": counts,
        "highest_score": max([item["risk_score"] for item in items], default=0.0),
        "approval": {
            "decision": decision,
            "label": label,
            "reason": reason,
            "conditions": conditions,
        },
    }


def _constraint_reasons(dataset, steps):
    graph = build_dependency_graph(dataset)
    reasons = {}
    by_id = {item["step_id"]: item for item in steps}

    def add(pred, success, reason):
        if pred not in by_id or success not in by_id or pred == success:
            return
        reasons.setdefault((pred, success), []).append(reason)

    for step in steps:
        for dependency in step.get("depends_on", []):
            add(dependency, step["step_id"], "explicit dependency")

    route_steps = [
        item for item in steps if item.get("action") == "RESTORE_ROUTE"
    ]
    for upstream_step in route_steps:
        upstream_target = upstream_step.get("target")
        for downstream_step in route_steps:
            downstream_target = downstream_step.get("target")
            if upstream_target == downstream_target:
                continue
            downstream_ids = {
                item[0] for item in _descendant_links(graph, upstream_target)
            }
            if downstream_target in downstream_ids:
                add(
                    upstream_step["step_id"],
                    downstream_step["step_id"],
                    "topology: %s is upstream of %s" % (upstream_target, downstream_target),
                )

    phase_pairs = [
        ("QUIESCE", "RESTORE_ROUTE"),
        ("QUIESCE", "RESET_DEVICE"),
        ("QUIESCE", "REPLAY_EVENTS"),
        ("QUIESCE", "VERIFY"),
        ("RESTORE_ROUTE", "RESET_DEVICE"),
        ("RESTORE_ROUTE", "REPLAY_EVENTS"),
        ("RESTORE_ROUTE", "VERIFY"),
        ("RESET_DEVICE", "REPLAY_EVENTS"),
        ("RESET_DEVICE", "VERIFY"),
        ("REPLAY_EVENTS", "VERIFY"),
    ]
    for early_action, late_action in phase_pairs:
        early = [item for item in steps if item.get("action") == early_action]
        late = [item for item in steps if item.get("action") == late_action]
        for first in early:
            for second in late:
                add(
                    first["step_id"],
                    second["step_id"],
                    "phase: %s before %s" % (early_action, late_action),
                )
    return reasons


def order_rollback_steps(dataset, history):
    plan = dataset["change_plan"]
    original_steps = [_copy(item) for item in plan.get("rollback_script", [])]
    original_index = {
        item["step_id"]: index for index, item in enumerate(original_steps)
    }
    reasons = _constraint_reasons(dataset, original_steps)

    history_template = None
    for record in history:
        if record.get("outcome") == "SUCCESS" and record.get("topology_safe"):
            history_template = record
            break
    history_rank = {}
    if history_template:
        for index, item in enumerate(history_template.get("steps", [])):
            history_rank[(item.get("action"), item.get("target"))] = index

    indegree = {item["step_id"]: 0 for item in original_steps}
    successors = {item["step_id"]: [] for item in original_steps}
    predecessors = {item["step_id"]: [] for item in original_steps}
    for (pred, success), pair_reasons in reasons.items():
        successors[pred].append(success)
        predecessors[success].append(pred)
        indegree[success] += 1
    for key in successors:
        successors[key] = sorted(
            set(successors[key]),
            key=lambda item: original_index.get(item, 9999),
        )
        predecessors[key] = sorted(
            set(predecessors[key]),
            key=lambda item: original_index.get(item, 9999),
        )

    ready = sorted(
        [step_id for step_id in indegree if indegree[step_id] == 0],
        key=lambda step_id: (
            ACTION_PHASE.get(original_steps[original_index[step_id]]["action"], 9),
            history_rank.get(
                (
                    original_steps[original_index[step_id]]["action"],
                    original_steps[original_index[step_id]].get("target"),
                ),
                9999,
            ),
            original_index[step_id],
        ),
    )
    ordered_ids = []
    while ready:
        step_id = ready.pop(0)
        ordered_ids.append(step_id)
        for successor in successors[step_id]:
            indegree[successor] -= 1
            if indegree[successor] == 0:
                ready.append(successor)
        ready.sort(
            key=lambda item: (
                ACTION_PHASE.get(original_steps[original_index[item]]["action"], 9),
                history_rank.get(
                    (
                        original_steps[original_index[item]]["action"],
                        original_steps[original_index[item]].get("target"),
                    ),
                    9999,
                ),
                original_index[item],
            )
        )
    if len(ordered_ids) != len(original_steps):
        ordered_ids = [item["step_id"] for item in original_steps]

    adjusted_steps = []
    for sequence, step_id in enumerate(ordered_ids, start=1):
        step = _copy(original_steps[original_index[step_id]])
        step["seq"] = sequence
        step["effective_depends_on"] = predecessors.get(step_id, [])
        adjusted_steps.append(step)

    conflicts = []
    for (pred, success), pair_reasons in sorted(
        reasons.items(), key=lambda item: (original_index.get(item[0][1], 9999), item[0])
    ):
        if original_index.get(pred, 0) > original_index.get(success, 0):
            conflicts.append(
                {
                    "conflict_id": "RC-%02d" % (len(conflicts) + 1),
                    "predecessor": pred,
                    "successor": success,
                    "original_order": [pred, success],
                    "adjustment": "%s must execute before %s" % (pred, success),
                    "reasons": sorted(pair_reasons),
                    "message": "回滚剧本顺序与依赖/链路拓扑冲突：%s 必须先于 %s 执行。"
                    % (pred, success),
                }
            )

    adjusted_order = [item["step_id"] for item in adjusted_steps]
    feasible = True
    for (pred, success) in reasons:
        if adjusted_order.index(pred) >= adjusted_order.index(success):
            feasible = False
            break
    return {
        "original_sequence": [item["step_id"] for item in original_steps],
        "adjusted_sequence": adjusted_order,
        "steps": adjusted_steps,
        "conflicts": conflicts,
        "sequence_changed": adjusted_order != [item["step_id"] for item in original_steps],
        "feasible": feasible,
        "constraint_count": len(reasons),
        "history_evidence": (
            {
                "rollback_id": history_template["rollback_id"],
                "plan_id": history_template["plan_id"],
                "outcome": history_template["outcome"],
                "topology_safe": history_template["topology_safe"],
                "duration_ticks": history_template.get("duration_ticks"),
                "used_for": "topological ordering tie-break and replay confidence",
            }
            if history_template
            else None
        ),
    }


def _apply_reset_device(simulation, baseline, device_id):
    simulation["state_events"] = [
        item for item in simulation["state_events"] if item["device_id"] != device_id
    ]
    simulation["state_events"].extend(
        _copy(item)
        for item in baseline["state_events"]
        if item["device_id"] == device_id
    )
    _event_sort(simulation["state_events"])


def _nearest_event(events, logical_time):
    if not events:
        return None
    return min(events, key=lambda item: (abs(item["logical_time"] - logical_time), item["event_id"]))


def _apply_replay_events(simulation, baseline, targets, params):
    added = []
    for check_id in targets:
        baseline_events = [
            item for item in baseline["detection_events"] if item["check_id"] == check_id
        ]
        current_events = [
            item for item in simulation["detection_events"] if item["check_id"] == check_id
        ]
        check = None
        for item in baseline["check_items"]:
            if item["check_id"] == check_id:
                check = item
                break
        if not check:
            continue
        for slot in _expected_slots(check, params):
            nearest = _nearest_event(current_events, slot)
            if nearest is not None and abs(nearest["logical_time"] - slot) <= params["detection_tolerance"]:
                continue
            source = _nearest_event(baseline_events, slot)
            if source is None:
                continue
            new_event = _copy(source)
            new_event["event_id"] = source["event_id"] + "-RB"
            new_event["logical_time"] = int(source["logical_time"] + params["replay_jitter"])
            new_event["replayed"] = True
            new_event["replay_source_event_id"] = source["event_id"]
            simulation["detection_events"].append(new_event)
            current_events.append(new_event)
            added.append(
                {
                    "check_id": check_id,
                    "event_id": new_event["event_id"],
                    "source_event_id": source["event_id"],
                    "logical_time": new_event["logical_time"],
                    "baseline_logical_time": source["logical_time"],
                }
            )
    _event_sort(simulation["detection_events"])
    return added


def _expected_step_state(step, evaluation, affected, runtime, replay_added, simulation):
    affected_check_ids = [item["check_id"] for item in affected["checks"]]
    remaining_checks = [
        check_id
        for check_id in affected_check_ids
        if evaluation["check_by_id"][check_id]["anomaly_types"]
    ]
    conclusions = {
        check_id: evaluation["conclusions"].get(check_id, "UNKNOWN")
        for check_id in affected_check_ids
    }
    device_states = {}
    state_event_counts = {
        device_id: 0
        for device_id in sorted(set(affected["direct_device_ids"] + affected["indirect_device_ids"]))
    }
    for event in simulation["state_events"]:
        if event["device_id"] in state_event_counts:
            state_event_counts[event["device_id"]] += 1
    for device_id in sorted(set(affected["direct_device_ids"] + affected["indirect_device_ids"])):
        remaining_types = set()
        for check_id in affected_check_ids:
            if evaluation["check_by_id"][check_id]["device_id"] != device_id:
                continue
            for anomaly_type in evaluation["check_by_id"][check_id]["anomaly_types"]:
                remaining_types.add(anomaly_type)
        device_states[device_id] = {
            "status": "HEALTHY" if not remaining_types else "DEGRADED",
            "remaining_state_anomalies": sorted(remaining_types),
        }
    if remaining_checks:
        state_label = "DEGRADED" if not runtime.get("verified") else "VERIFY_PENDING"
    elif runtime.get("verified"):
        state_label = "VERIFIED"
    else:
        state_label = "RECOVERED"
    detection_stream = {}
    for check_id in affected_check_ids:
        result = evaluation["check_by_id"][check_id]
        detection_stream[check_id] = {
            "event_count": len(result["detection_events"]),
            "expected_slot_count": len(result["expected_slots"]),
            "missing_slots": list(result["missing_slots"]),
            "conclusion": result["conclusion"],
        }
    return {
        "status": state_label,
        "link_states": {
            key: runtime["link_states"][key] for key in sorted(runtime["link_states"])
        },
        "device_states": device_states,
        "state_event_counts": state_event_counts,
        "detection_event_stream": detection_stream,
        "detection_conclusions": conclusions,
        "remaining_anomaly_checks": remaining_checks,
        "recovered_check_count": len(affected_check_ids) - len(remaining_checks),
        "remaining_check_count": len(remaining_checks),
        "replayed_events": replay_added,
    }


def simulate_rollback(dataset, baseline, affected, ordering):
    params = dataset["meta"]["parameters"]
    simulation = _copy(dataset)
    runtime = {
        "link_states": {
            node["node_id"]: "HEALTHY" for node in simulation["topology"]["nodes"]
        },
        "verified": False,
    }
    for node_id in dataset["change_plan"].get("link_nodes", []):
        if node_id in runtime["link_states"]:
            runtime["link_states"][node_id] = "DEGRADED"

    steps = []
    for step in ordering["steps"]:
        action = step.get("action")
        target = step.get("target")
        replay_added = []
        if action == "QUIESCE":
            if target in runtime["link_states"]:
                runtime["link_states"][target] = "QUIESCED"
        elif action == "RESTORE_ROUTE":
            if target in runtime["link_states"]:
                runtime["link_states"][target] = "HEALTHY"
        elif action == "RESET_DEVICE":
            _apply_reset_device(simulation, baseline, target)
        elif action == "REPLAY_EVENTS":
            replay_added = _apply_replay_events(
                simulation,
                baseline,
                step.get("targets", []),
                params,
            )
        elif action == "VERIFY":
            runtime["verified"] = True

        evaluation = evaluate_dataset(simulation)
        expected_state = _expected_step_state(
            step,
            evaluation,
            affected,
            runtime,
            replay_added,
            simulation,
        )
        steps.append(
            {
                "seq": step["seq"],
                "step_id": step["step_id"],
                "action": action,
                "target": target,
                "targets": step.get("targets", []),
                "depends_on": step.get("depends_on", []),
                "effective_depends_on": step.get("effective_depends_on", []),
                "expected_state": expected_state,
            }
        )
    return {
        "steps": steps,
        "final_evaluation": evaluate_dataset(simulation),
        "final_dataset": simulation,
    }


def compare_with_baseline(dataset, baseline_evaluation, rollback_evaluation, affected):
    params = dataset["meta"]["parameters"]
    plan_id = dataset["change_plan"]["plan_id"]
    check_path = {
        item["check_id"]: item["path"] for item in affected["checks"]
    }
    check_by_id = {item["check_id"]: item for item in dataset["check_items"]}
    differences = []
    for check_id in sorted(check_by_id):
        check = check_by_id[check_id]
        path = check_path.get(
            check_id,
            ["device:%s" % check["device_id"], "check:%s" % check_id],
        )
        baseline_result = baseline_evaluation["check_by_id"][check_id]
        rollback_result = rollback_evaluation["check_by_id"][check_id]
        if baseline_result["conclusion"] != rollback_result["conclusion"]:
            differences.append(
                {
                    "scope": "ROLLBACK_VS_BASELINE",
                    "check_id": check_id,
                    "device_id": check["device_id"],
                    "diff_type": "CONCLUSION_MISMATCH",
                    "tolerable": False,
                    "path": path,
                    "baseline": {
                        "conclusion": baseline_result["conclusion"],
                        "anomaly_types": baseline_result["anomaly_types"],
                    },
                    "rollback": {
                        "conclusion": rollback_result["conclusion"],
                        "anomaly_types": rollback_result["anomaly_types"],
                    },
                    "reason": "回滚后的检测结论与无变更基准不一致。",
                    "logical_slot": None,
                    "delta_ticks": None,
                }
            )

        baseline_events = baseline_result["detection_events"]
        rollback_events = rollback_result["detection_events"]
        used_rollback_ids = set()
        for slot in baseline_result["expected_slots"]:
            source = _nearest_event(baseline_events, slot)
            if source is None:
                continue
            target = _nearest_event(rollback_events, slot)
            if target is None or abs(target["logical_time"] - slot) > params["detection_tolerance"]:
                differences.append(
                    {
                        "scope": "ROLLBACK_VS_BASELINE",
                        "check_id": check_id,
                        "device_id": check["device_id"],
                        "diff_type": "MISSING_DETECTION_EVENT",
                        "tolerable": False,
                        "path": path,
                        "baseline": {
                            "logical_time": source["logical_time"],
                            "event_id": source["event_id"],
                            "conclusion": source["conclusion"],
                        },
                        "rollback": None,
                        "reason": "回滚后缺失本应存在的检测事件。",
                        "logical_slot": slot,
                        "delta_ticks": None,
                    }
                )
                continue
            used_rollback_ids.add(target["event_id"])
            delta = target["logical_time"] - source["logical_time"]
            if delta != 0:
                tolerable = abs(delta) <= params["replay_tolerance"]
                differences.append(
                    {
                        "scope": "ROLLBACK_VS_BASELINE",
                        "check_id": check_id,
                        "device_id": check["device_id"],
                        "diff_type": "TIMESTAMP_DRIFT",
                        "tolerable": tolerable,
                        "path": path,
                        "baseline": {
                            "logical_time": source["logical_time"],
                            "event_id": source["event_id"],
                            "conclusion": source["conclusion"],
                        },
                        "rollback": {
                            "logical_time": target["logical_time"],
                            "event_id": target["event_id"],
                            "conclusion": target["conclusion"],
                            "replayed": target.get("replayed", False),
                        },
                        "reason": (
                            "回滚回放产生时隙抖动，仍在容忍窗口内。"
                            if tolerable
                            else "回滚回放时隙偏移超过容忍窗口。"
                        ),
                        "logical_slot": slot,
                        "delta_ticks": delta,
                    }
                )
            if source["conclusion"] != target["conclusion"]:
                differences.append(
                    {
                        "scope": "ROLLBACK_VS_BASELINE",
                        "check_id": check_id,
                        "device_id": check["device_id"],
                        "diff_type": "EVENT_CONCLUSION_MISMATCH",
                        "tolerable": False,
                        "path": path,
                        "baseline": {
                            "logical_time": source["logical_time"],
                            "event_id": source["event_id"],
                            "conclusion": source["conclusion"],
                        },
                        "rollback": {
                            "logical_time": target["logical_time"],
                            "event_id": target["event_id"],
                            "conclusion": target["conclusion"],
                        },
                        "reason": "同一检测时隙的事件结论不一致。",
                        "logical_slot": slot,
                        "delta_ticks": delta,
                    }
                )
        for event in rollback_events:
            if event["event_id"] in used_rollback_ids:
                continue
            if any(
                abs(event["logical_time"] - slot) <= params["detection_tolerance"]
                for slot in baseline_result["expected_slots"]
            ):
                differences.append(
                    {
                        "scope": "ROLLBACK_VS_BASELINE",
                        "check_id": check_id,
                        "device_id": check["device_id"],
                        "diff_type": "EXTRA_DETECTION_EVENT",
                        "tolerable": False,
                        "path": path,
                        "baseline": None,
                        "rollback": {
                            "logical_time": event["logical_time"],
                            "event_id": event["event_id"],
                            "conclusion": event["conclusion"],
                        },
                        "reason": "回滚后出现基准中不存在的额外检测事件。",
                        "logical_slot": None,
                        "delta_ticks": None,
                    }
                )

    differences.sort(
        key=lambda item: (
            item["check_id"],
            item["logical_slot"] if item["logical_slot"] is not None else 999999,
            item["diff_type"],
        )
    )
    for index, item in enumerate(differences, start=1):
        item["diff_id"] = "DIF-%03d" % index
        item["plan_id"] = plan_id
    first = differences[0] if differences else None
    tolerable_count = sum(1 for item in differences if item["tolerable"])
    intolerable_count = len(differences) - tolerable_count
    conclusion_consistent = all(
        baseline_evaluation["conclusions"].get(item["check_id"])
        == rollback_evaluation["conclusions"].get(item["check_id"])
        for item in dataset["check_items"]
    )
    if intolerable_count:
        verification_status = "INCONSISTENT"
    elif tolerable_count:
        verification_status = "CONSISTENT_WITH_TOLERATED_TIMING_DRIFT"
    else:
        verification_status = "EXACT_MATCH"
    return {
        "baseline_run_kind": "BASELINE",
        "rollback_run_kind": "ROLLBACK_SIMULATION",
        "baseline_independence": "regenerated by the same generator with apply_change=False",
        "differences": differences,
        "difference_count": len(differences),
        "tolerable_count": tolerable_count,
        "intolerable_count": intolerable_count,
        "conclusion_consistent": conclusion_consistent,
        "strict_event_consistent": len(differences) == 0,
        "verified": intolerable_count == 0,
        "verification_status": verification_status,
        "first_difference": first,
        "first_difference_check_id": first["check_id"] if first else None,
        "first_difference_path": first["path"] if first else None,
    }


def run_analysis(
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
    current = generate_dataset(
        seed=seed,
        device_count=device_count,
        chain_depth=chain_depth,
        event_horizon=event_horizon,
        detection_interval=detection_interval,
        stale_multiplier=stale_multiplier,
        duplicate_window=duplicate_window,
        change_time=change_time,
        replay_jitter=replay_jitter,
        apply_change=True,
    )
    baseline = generate_baseline(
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
    baseline_validation = validate_dataset(baseline)
    changed_validation = validate_dataset(current)

    affected = derive_affected(current)
    baseline_evaluation = evaluate_dataset(baseline)
    changed_evaluation = evaluate_dataset(current)
    risk = calculate_risk(current, affected, changed_evaluation)
    ordering = order_rollback_steps(current, current.get("rollback_history", []))
    simulation = simulate_rollback(current, baseline, affected, ordering)
    diff_result = compare_with_baseline(
        current,
        baseline_evaluation,
        simulation["final_evaluation"],
        affected,
    )
    rollback = {
        "original_sequence": ordering["original_sequence"],
        "adjusted_sequence": ordering["adjusted_sequence"],
        "sequence_changed": ordering["sequence_changed"],
        "feasible": ordering["feasible"],
        "constraint_count": ordering["constraint_count"],
        "conflicts": ordering["conflicts"],
        "history_evidence": ordering["history_evidence"],
        "steps": simulation["steps"],
    }
    report = {
        "ok": True,
        "meta": {
            "seed": current["meta"]["parameters"]["seed"],
            "parameters": current["meta"]["parameters"],
            "deterministic": True,
        },
        "validation": {
            "changed": changed_validation,
            "baseline": baseline_validation,
        },
        "sample": {
            "plan_id": current["change_plan"]["plan_id"],
            "change_type": current["change_plan"]["change_type"],
            "devices": current["devices"],
            "check_items": current["check_items"],
            "topology": current["topology"],
            "change_plan": current["change_plan"],
            "applied_injections": current["applied_injections"],
            "state_event_count": len(current["state_events"]),
            "detection_event_count": len(current["detection_events"]),
            "logical_horizon": current["meta"]["parameters"]["event_horizon"],
        },
        "affected": affected,
        "anomalies": {
            "before_change": baseline_evaluation["summary"],
            "after_change": changed_evaluation["summary"],
            "before_change_check_conclusions": baseline_evaluation["conclusions"],
            "after_change_check_conclusions": changed_evaluation["conclusions"],
            "items": changed_evaluation["anomaly_check_items"],
            "state_anomalies": changed_evaluation["state_anomalies"],
            "detection_anomalies": changed_evaluation["detection_anomalies"],
        },
        "risk": risk,
        "rollback": rollback,
        "diff_check": diff_result,
        "baseline": {
            "run_kind": "BASELINE",
            "state_event_count": len(baseline["state_events"]),
            "detection_event_count": len(baseline["detection_events"]),
            "anomaly_summary": baseline_evaluation["summary"],
            "check_conclusions": baseline_evaluation["conclusions"],
        },
    }
    return report

