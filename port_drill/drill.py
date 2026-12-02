"""Window-constrained drill sequencing, conflict classification and advice."""

from __future__ import annotations

from typing import Any

CONFLICT_TYPES = (
    "out_of_window_start",
    "out_of_window_end",
    "overlap_in_window",
    "dependency_reversed",
)

CONFLICT_LABELS = {
    "out_of_window_start": "越窗开始",
    "out_of_window_end": "越窗结束",
    "overlap_in_window": "窗口内步骤重叠",
    "dependency_reversed": "依赖边逆序",
}

TYPE_RANK = {
    "out_of_window_start": 0,
    "out_of_window_end": 1,
    "overlap_in_window": 2,
    "dependency_reversed": 3,
}


def window_center(window: dict[str, Any]) -> int:
    return (int(window["start"]) + int(window["end"])) // 2


def adjudicate_time(
    graph: Any, service: str, moment: int, policy: str = "closed_inclusive"
) -> dict[str, Any]:
    """Return the boundary verdict for a switch moment against a window."""
    window = graph.window_of(service)
    if window is None:
        return {
            "service": service,
            "time": moment,
            "boundary_position": "no_window",
            "verdict": "unconstrained",
            "reason": f"服务 {service} 没有登记有效切换窗口，无法判定边界",
        }
    start, end = int(window["start"]), int(window["end"])
    center = window_center(window)
    if policy == "closed_inclusive":
        if moment < start:
            return {
                "service": service,
                "window": [start, end],
                "center": center,
                "time": moment,
                "boundary_position": "outside_start",
                "verdict": "out_of_window_start",
                "magnitude_ticks": start - moment,
                "reason": (
                    f"时刻 {moment} < 窗口起点 {start}；闭区间策略下越出开始边界 "
                    f"{start - moment} 个逻辑时刻，判定为越窗开始"
                ),
            }
        if moment > end:
            return {
                "service": service,
                "window": [start, end],
                "center": center,
                "time": moment,
                "boundary_position": "outside_end",
                "verdict": "out_of_window_end",
                "magnitude_ticks": moment - end,
                "reason": (
                    f"时刻 {moment} > 窗口终点 {end}；闭区间策略下越出结束边界 "
                    f"{moment - end} 个逻辑时刻，判定为越窗结束"
                ),
            }
        if moment == start:
            return {
                "service": service,
                "window": [start, end],
                "center": center,
                "time": moment,
                "boundary_position": "window_start",
                "verdict": "inside_at_start_boundary",
                "magnitude_ticks": 0,
                "reason": (
                    f"时刻 {moment} 恰好等于窗口开始时刻 {start}；按 "
                    f"window_policy.boundary=closed_inclusive，闭区间 [{start},{end}] "
                    f"包含端点，因此不算越窗（越窗开始要求 t < {start}）"
                ),
            }
        if moment == end:
            return {
                "service": service,
                "window": [start, end],
                "center": center,
                "time": moment,
                "boundary_position": "window_end",
                "verdict": "inside_at_end_boundary",
                "magnitude_ticks": 0,
                "reason": (
                    f"时刻 {moment} 恰好等于窗口结束时刻 {end}；按 "
                    f"window_policy.boundary=closed_inclusive，闭区间 [{start},{end}] "
                    f"包含端点，因此不算越窗（越窗结束要求 t > {end}）"
                ),
            }
        return {
            "service": service,
            "window": [start, end],
            "center": center,
            "time": moment,
            "boundary_position": "center" if moment == center else "inside",
            "verdict": "inside_window",
            "magnitude_ticks": 0,
            "reason": f"时刻 {moment} 落在闭区间 [{start},{end}] 内（窗口中心 {center}）",
        }
    raise ValueError(f"未知窗口边界策略: {policy}")


def build_precedence_pairs(group: dict[str, Any], graph: Any) -> list[dict[str, Any]]:
    """Declared ordering constraints between step instances.

    Two kinds of precedence are recognised:
    * same-service drill phase order declared in the registry
      (``drill_phases``), with a separation gap equal to the predecessor
      step duration so sequential phases do not overlap;
    * dependency-edge order between the anchor (``inject`` or first) step of
      each service: an upstream service's drill must not be scheduled after
      its downstream service's anchor step.
    """
    steps = group["steps"]
    by_no = {int(step["step_no"]): step for step in steps}
    pairs: list[dict[str, Any]] = []
    seen: set[tuple[int, int]] = set()

    def add(pred_no: int, succ_no: int, basis: dict[str, Any], gap: int) -> None:
        key = (pred_no, succ_no)
        if key in seen or pred_no == succ_no:
            return
        seen.add(key)
        pairs.append(
            {
                "pred_step_no": pred_no,
                "succ_step_no": succ_no,
                "pred_step_id": by_no[pred_no]["step_id"],
                "succ_step_id": by_no[succ_no]["step_id"],
                "pred_service": by_no[pred_no]["service"],
                "succ_service": by_no[succ_no]["service"],
                "gap_ticks": int(gap),
                "basis": basis,
            }
        )

    by_service: dict[str, list[dict[str, Any]]] = {}
    for step in steps:
        by_service.setdefault(step["service"], []).append(step)
    for service, service_steps in by_service.items():
        phases = graph.services.get(service, {}).get(
            "drill_phases", ["inject", "verify", "restore"]
        )
        rank = {phase: index for index, phase in enumerate(phases)}
        ordered = sorted(
            service_steps,
            key=lambda step: (rank.get(step.get("phase"), 99), int(step["step_no"])),
        )
        for prev, nxt in zip(ordered, ordered[1:]):
            add(
                int(prev["step_no"]),
                int(nxt["step_no"]),
                {
                    "kind": "phase_order",
                    "service": service,
                    "from_phase": prev.get("phase"),
                    "to_phase": nxt.get("phase"),
                    "declaration": "dependency_registry.services[].drill_phases",
                },
                gap=int(prev.get("duration_ticks", 1)),
            )

    anchors: dict[str, dict[str, Any]] = {}
    for service, service_steps in by_service.items():
        injects = [step for step in service_steps if step.get("phase") == "inject"]
        anchors[service] = sorted(
            injects or service_steps, key=lambda step: int(step["step_no"])
        )[0]
    for edge in graph.edges:
        upstream, downstream = edge["upstream"], edge["downstream"]
        if upstream in anchors and downstream in anchors:
            add(
                int(anchors[upstream]["step_no"]),
                int(anchors[downstream]["step_no"]),
                {
                    "kind": "dependency_edge",
                    "edge_id": edge["id"],
                    "upstream": upstream,
                    "downstream": downstream,
                    "threshold_ticks": edge["threshold_ticks"],
                    "declaration": "dependency_registry.edges",
                },
                gap=0,
            )

    pairs.sort(key=lambda pair: (pair["pred_step_no"], pair["succ_step_no"]))
    return pairs


def _overlap_length(a_start: int, a_duration: int, b_start: int, b_duration: int) -> int:
    return max(
        0,
        min(a_start + a_duration, b_start + b_duration) - max(a_start, b_start),
    )


def classify_schedule(
    group: dict[str, Any],
    graph: Any,
    pairs: list[dict[str, Any]],
    time_values: dict[int, int],
    time_label: str,
) -> list[dict[str, Any]]:
    """Classify the four conflict types for a concrete time assignment."""
    steps = sorted(group["steps"], key=lambda step: int(step["step_no"]))
    by_no = {int(step["step_no"]): step for step in steps}
    raw: list[dict[str, Any]] = []
    policy = "closed_inclusive"

    for step in steps:
        no = int(step["step_no"])
        service = step["service"]
        moment = int(time_values[no])
        verdict = adjudicate_time(graph, service, moment, policy)
        if verdict["verdict"] == "out_of_window_start":
            window = graph.window_of(service)
            raw.append(
                {
                    "type": "out_of_window_start",
                    "step_nos": [no],
                    "step_ids": [step["step_id"]],
                    "services": [service],
                    "edge_id": None,
                    "magnitude_ticks": verdict["magnitude_ticks"],
                    "time_label": time_label,
                    "detail": (
                        f"步骤#{no}（{step['step_id']}，{service}）{time_label}时刻 "
                        f"{moment} 早于窗口起点 {window['start']}，越窗开始 "
                        f"{verdict['magnitude_ticks']} 个逻辑时刻"
                    ),
                    "suggestion": (
                        f"将步骤#{no}的切换时刻右移到窗口 [{window['start']},{window['end']}] "
                        f"内，建议取窗口中心 {window_center(window)}"
                    ),
                    "suggested_action": {
                        "op": "move_time",
                        "step_no": no,
                        "from_time": moment,
                        "to_time": window_center(window),
                        "reason": "move_inside_window_center",
                    },
                }
            )
        elif verdict["verdict"] == "out_of_window_end":
            window = graph.window_of(service)
            raw.append(
                {
                    "type": "out_of_window_end",
                    "step_nos": [no],
                    "step_ids": [step["step_id"]],
                    "services": [service],
                    "edge_id": None,
                    "magnitude_ticks": verdict["magnitude_ticks"],
                    "time_label": time_label,
                    "detail": (
                        f"步骤#{no}（{step['step_id']}，{service}）{time_label}时刻 "
                        f"{moment} 晚于窗口终点 {window['end']}，越窗结束 "
                        f"{verdict['magnitude_ticks']} 个逻辑时刻"
                    ),
                    "suggestion": (
                        f"将步骤#{no}的切换时刻左移到窗口 [{window['start']},{window['end']}] "
                        f"内，建议取窗口中心 {window_center(window)}"
                    ),
                    "suggested_action": {
                        "op": "move_time",
                        "step_no": no,
                        "from_time": moment,
                        "to_time": window_center(window),
                        "reason": "move_inside_window_center",
                    },
                }
            )

    for index_i, step_i in enumerate(steps):
        for step_j in steps[index_i + 1 :]:
            if step_i["service"] != step_j["service"]:
                continue
            no_i, no_j = int(step_i["step_no"]), int(step_j["step_no"])
            overlap = _overlap_length(
                int(time_values[no_i]), int(step_i.get("duration_ticks", 1)),
                int(time_values[no_j]), int(step_j.get("duration_ticks", 1)),
            )
            if overlap > 0:
                raw.append(
                    {
                        "type": "overlap_in_window",
                        "step_nos": [no_i, no_j],
                        "step_ids": [step_i["step_id"], step_j["step_id"]],
                        "services": [step_i["service"]],
                        "edge_id": None,
                        "magnitude_ticks": overlap,
                        "time_label": time_label,
                        "detail": (
                            f"同服务 {step_i['service']} 的步骤#{no_i}（{step_i['step_id']}，"
                            f"区间 [{time_values[no_i]},{time_values[no_i] + step_i.get('duration_ticks', 1)})）"
                            f"与步骤#{no_j}（{step_j['step_id']}，区间 "
                            f"[{time_values[no_j]},{time_values[no_j] + step_j.get('duration_ticks', 1)})）"
                            f"重叠 {overlap} 个逻辑时刻"
                        ),
                        "suggestion": (
                            f"按登记相位先后将#{no_j}顺延到#{no_i}动作结束之后"
                            f"（>= {time_values[no_i] + int(step_i.get('duration_ticks', 1))}），"
                            "或缩短其中一个步骤的占用时长"
                        ),
                        "suggested_action": {
                            "op": "reorder_or_shift",
                            "step_nos": [no_i, no_j],
                            "shift_step_no": no_j,
                            "target_time_min": time_values[no_i]
                            + int(step_i.get("duration_ticks", 1)),
                            "reason": "separate_same_service_actions",
                        },
                    }
                )

    for pair in pairs:
        pred_no, succ_no = pair["pred_step_no"], pair["succ_step_no"]
        pred_time = int(time_values[pred_no])
        succ_time = int(time_values[succ_no])
        if pred_time > succ_time:
            basis = pair["basis"]
            if basis["kind"] == "dependency_edge":
                basis_text = (
                    f"依赖边 {basis['edge_id']}（{basis['upstream']} → "
                    f"{basis['downstream']}，阈值 {basis['threshold_ticks']}）"
                )
                edge_id = basis["edge_id"]
            else:
                basis_text = (
                    f"登记表声明的同服务相位先后 "
                    f"{basis.get('service', pair['pred_service'])}: "
                    f"{basis.get('from_phase', '?')} -> {basis.get('to_phase', '?')}"
                )
                edge_id = None
            raw.append(
                {
                    "type": "dependency_reversed",
                    "step_nos": [pred_no, succ_no],
                    "step_ids": [pair["pred_step_id"], pair["succ_step_id"]],
                    "services": sorted({pair["pred_service"], pair["succ_service"]}),
                    "edge_id": edge_id,
                    "basis": basis,
                    "magnitude_ticks": pred_time - succ_time,
                    "time_label": time_label,
                    "detail": (
                        f"{basis_text} 要求步骤#{pred_no}（{pair['pred_step_id']}，"
                        f"{pair['pred_service']}，时刻 {pred_time}）不晚于步骤#{succ_no}"
                        f"（{pair['succ_step_id']}，{pair['succ_service']}，时刻 {succ_time}），"
                        f"实际逆序 {pred_time - succ_time} 个逻辑时刻"
                    ),
                    "suggestion": (
                        f"按建议拓扑顺序先执行 #{pred_no} 再执行 #{succ_no}，"
                        f"并将 #{succ_no} 的切换时刻顺延至 >= {pred_time}"
                        + (
                            f" + {pair['gap_ticks']}（相位占用间隔）"
                            if pair["gap_ticks"]
                            else ""
                        )
                    ),
                    "suggested_action": {
                        "op": "restore_precedence",
                        "pred_step_no": pred_no,
                        "succ_step_no": succ_no,
                        "pred_time": pred_time,
                        "succ_time": succ_time,
                        "required_succ_time_min": pred_time + pair["gap_ticks"],
                        "reason": basis["kind"],
                    },
                }
            )

    raw.sort(
        key=lambda conflict: (
            min(conflict["step_nos"]),
            TYPE_RANK[conflict["type"]],
            ",".join(conflict["step_ids"]),
        )
    )
    for index, conflict in enumerate(raw, start=1):
        conflict["conflict_id"] = f"{group['id'].upper()}-C{index:03d}"
        conflict["type_label"] = CONFLICT_LABELS[conflict["type"]]
    return raw


def topological_order(group: dict[str, Any], pairs: list[dict[str, Any]]) -> list[int]:
    """Kahn order with stable selection by candidate step number."""
    step_nos = {int(step["step_no"]) for step in group["steps"]}
    indegree = {no: 0 for no in step_nos}
    successors: dict[int, list[int]] = {no: [] for no in step_nos}
    for pair in pairs:
        pred, succ = pair["pred_step_no"], pair["succ_step_no"]
        if succ not in indegree:
            continue
        indegree[succ] += 1
        successors[pred].append(succ)
    ready = sorted(no for no, degree in indegree.items() if degree == 0)
    order: list[int] = []
    while ready:
        current = ready.pop(0)
        order.append(current)
        for nxt in sorted(successors[current]):
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                ready.append(nxt)
                ready.sort()
    if len(order) != len(step_nos):
        raise RuntimeError(f"演练步骤依赖图存在环: {step_nos - set(order)}")
    return order


def solve_schedule(
    group: dict[str, Any],
    graph: Any,
    plan: Any,
    affected_services: set[str] | None = None,
) -> dict[str, Any]:
    """Find a feasible window/order-respecting timeline.

    Placement policy (declared in ``plan.json``): anchor each step at its
    window centre, then propagate predecessor lower bounds along the declared
    precedence pairs; choose the earliest integer time at or above the lower
    bound (which is the closest feasible point to the centre).
    """
    pairs = build_precedence_pairs(group, graph)
    order = topological_order(group, pairs)
    by_no = {int(step["step_no"]): step for step in group["steps"]}
    predecessors: dict[int, list[dict[str, Any]]] = {no: [] for no in by_no}
    for pair in pairs:
        predecessors[pair["succ_step_no"]].append(pair)

    scheduled: dict[int, int] = {}
    placement_reasons: dict[int, str] = {}
    infeasible: list[dict[str, Any]] = []
    for no in order:
        step = by_no[no]
        service = step["service"]
        window = graph.window_of(service)
        if window is None:
            infeasible.append({"step_no": no, "reason": f"服务 {service} 无切换窗口"})
            scheduled[no] = int(step["requested_time"])
            placement_reasons[no] = "no_window_fallback"
            continue
        start, end = int(window["start"]), int(window["end"])
        center = window_center(window)
        lower = start
        for pair in predecessors[no]:
            pred_no = pair["pred_step_no"]
            lower = max(lower, scheduled[pred_no] + int(pair["gap_ticks"]))
        target = max(center, lower)
        if target <= end:
            scheduled[no] = target
            placement_reasons[no] = (
                "center_anchor" if lower <= center else "precedence_propagate"
            )
        else:
            scheduled[no] = end
            placement_reasons[no] = "window_end_clamp_infeasible"
            infeasible.append(
                {
                    "step_no": no,
                    "step_id": step["step_id"],
                    "service": service,
                    "lower_bound": lower,
                    "window_end": end,
                    "reason": "按声明先后约束推算的最早时刻超出窗口结束",
                }
            )

    affected_services = set(affected_services or [])
    eligibility_by_service: dict[str, bool] = {}
    for step in group["steps"]:
        eligibility_by_service[step["service"]] = step["service"] in affected_services
    eligibility_ok = all(eligibility_by_service.values()) if affected_services else True

    timeline_entries = []
    chronological = sorted(by_no.values(), key=lambda step: (scheduled[int(step["step_no"])], int(step["step_no"])))
    for chrono_index, step in enumerate(chronological, start=1):
        no = int(step["step_no"])
        moment = scheduled[no]
        verdict = adjudicate_time(graph, step["service"], moment)
        window = graph.window_of(step["service"])
        duration = int(step.get("duration_ticks", 1))
        timeline_entries.append(
            {
                "chronological_index": chrono_index,
                "solve_order_index": order.index(no) + 1,
                "step_no": no,
                "step_id": step["step_id"],
                "service": step["service"],
                "service_name": graph.services.get(step["service"], {}).get("name", step["service"]),
                "region": graph.services.get(step["service"], {}).get("region"),
                "phase": step.get("phase"),
                "requested_time": int(step["requested_time"]),
                "scheduled_time": moment,
                "duration_ticks": duration,
                "occupancy_interval": [moment, moment + duration],
                "window": [window["start"], window["end"]] if window else None,
                "window_center": window_center(window) if window else None,
                "center_hit": bool(window and moment == window_center(window)),
                "boundary_position": verdict["boundary_position"],
                "window_annotation": verdict["reason"],
                "placement_reason": placement_reasons[no],
                "service_in_affected_set": eligibility_by_service.get(step["service"], True),
                "note": step.get("note", ""),
            }
        )

    requested_values = {no: int(step["requested_time"]) for no, step in by_no.items()}
    raw_conflicts = classify_schedule(group, graph, pairs, requested_values, "请求")
    residual_conflicts = classify_schedule(group, graph, pairs, scheduled, "求解后")

    adjustments = []
    for no in sorted(by_no):
        requested = int(by_no[no]["requested_time"])
        solved = scheduled[no]
        if solved != requested:
            adjustments.append(
                {
                    "step_no": no,
                    "step_id": by_no[no]["step_id"],
                    "service": by_no[no]["service"],
                    "requested_time": requested,
                    "scheduled_time": solved,
                    "delta_ticks": solved - requested,
                    "placement_reason": placement_reasons[no],
                }
            )

    suggested_order_steps = [
        {
            "order_position": index,
            "step_no": no,
            "step_id": by_no[no]["step_id"],
            "service": by_no[no]["service"],
            "phase": by_no[no].get("phase"),
            "scheduled_time": scheduled[no],
        }
        for index, no in enumerate(order, start=1)
    ]

    return {
        "group_id": group["id"],
        "group_label": group.get("label", group["id"]),
        "strategy": group.get("strategy"),
        "feasible": not infeasible and not residual_conflicts and eligibility_ok,
        "infeasible_items": infeasible,
        "eligibility": {
            "rule": "演练步骤绑定的目标服务必须处于事件推演得到的受影响集合内",
            "all_steps_in_affected_set": eligibility_ok,
            "services": eligibility_by_service,
        },
        "precedence_pairs": pairs,
        "suggested_order": suggested_order_steps,
        "timeline": timeline_entries,
        "raw_conflicts": raw_conflicts,
        "residual_conflicts": residual_conflicts,
        "adjustments": adjustments,
        "center_hits": sum(
            1
            for no, moment in scheduled.items()
            if graph.window_of(by_no[no]["service"])
            and moment == window_center(graph.window_of(by_no[no]["service"]))
        ),
        "step_count": len(by_no),
    }


def adjudicate_boundary_samples(graph: Any, windows_doc: dict[str, Any],
                                drill_results: list[dict[str, Any]],
                                policy: str = "closed_inclusive") -> list[dict[str, Any]]:
    adjudications: list[dict[str, Any]] = []
    for sample in windows_doc.get("boundary_samples", []):
        verdict = adjudicate_time(graph, sample["service"], int(sample["time"]), policy)
        adjudications.append(
            {
                "case_id": sample["id"],
                "source": "declared_boundary_sample",
                "group_id": None,
                "step_no": None,
                "boundary_case": sample.get("boundary"),
                "case_description": sample.get("case"),
                **verdict,
            }
        )
    for result in drill_results:
        group_id = result["group_id"]
        for entry in result["timeline"]:
            requested = entry["requested_time"]
            verdict = adjudicate_time(graph, entry["service"], requested, policy)
            if verdict["boundary_position"] in ("window_start", "window_end", "outside_start", "outside_end"):
                adjudications.append(
                    {
                        "case_id": f"BOUND-{group_id.upper()}-S{entry['step_no']:02d}",
                        "source": "candidate_step_requested_time",
                        "group_id": group_id,
                        "step_no": entry["step_no"],
                        "step_id": entry["step_id"],
                        "boundary_case": entry.get("phase"),
                        "case_description": entry.get("note", ""),
                        **verdict,
                    }
                )
    adjudications.sort(key=lambda item: (str(item.get("case_id")), item.get("time", 0)))
    return adjudications
