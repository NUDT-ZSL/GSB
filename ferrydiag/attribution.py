"""把图诊断与逐时刻调度结果整理为断裂归因与“悬空表现”来源链。"""

from .model import (
    RC_MISSING_PREREQ,
    SCHEMA_ATTRIBUTION,
    ST_BLOCKED,
    ST_DISABLED_DEFECT,
    ST_MUTEX_CONFLICT,
    STATE_LABELS,
    REASON_LABELS,
)

GATE_BRIDGE_KINDS = {"gangway", "shore_ramp", "temp_gangway"}


def trace_chain(graph, states_by_cid, start_cid):
    """从一个未启用组件沿“第一个未启用前置”回溯到根因。"""
    chain = []
    seen = set()
    current = start_cid
    while current and current not in seen:
        seen.add(current)
        state = states_by_cid.get(current)
        comp = graph["comp_by_id"].get(current)
        state_code = state["state"] if state else "unknown"
        reason_code = state.get("reason_code") if state else None
        if state is None and comp is None:
            state_code = ST_DISABLED_DEFECT
            reason_code = RC_MISSING_PREREQ
        node = {
            "cid": current,
            "kind": comp["kind"] if comp else None,
            "state": state_code,
            "state_label": STATE_LABELS.get(state_code, state_code),
            "reason_code": reason_code,
            "reason_label": REASON_LABELS.get(
                reason_code, ""
            ),
        }
        basis = (state or {}).get("basis") or {}
        if basis.get("edge_id"):
            node["edge_id"] = basis["edge_id"]
        chain.append(node)

        if not state or state["state"] == "enabled" or state["state"] == ST_MUTEX_CONFLICT:
            break

        nxt = None
        if state["state"] == ST_BLOCKED and basis.get("src"):
            nxt = basis["src"]
        elif comp:
            for prereq in comp.get("depends_on", []):
                prereq_state = states_by_cid.get(prereq)
                if prereq not in graph["comp_by_id"] or (
                    prereq_state is not None and prereq_state["state"] != "enabled"
                ):
                    nxt = prereq
                    break
        if not nxt:
            break
        current = nxt
    return chain


def _compact_state(cid, state):
    basis = state.get("basis") or {}
    return {
        "cid": cid,
        "name": state.get("name"),
        "entity_id": state.get("entity_id"),
        "kind": state.get("kind"),
        "state": state["state"],
        "state_label": STATE_LABELS.get(state["state"], state["state"]),
        "reason_code": state.get("reason_code"),
        "reason_label": REASON_LABELS.get(state.get("reason_code"), ""),
        "edge_id": basis.get("edge_id"),
        "blocking_prerequisite": basis.get("src"),
        "prerequisite_state": basis.get("prerequisite_state"),
        "group_id": basis.get("group_id"),
        "business_code": basis.get("code"),
        "basis": basis,
    }


def build_attribution(sample, graph, full_ticks):
    diagnosis = graph["diagnosis"]

    break_attributions = []
    for record in diagnosis["missing_prerequisites"]:
        break_attributions.append(dict(record))
    for record in diagnosis["cycles"]:
        break_attributions.append(dict(record))

    mutex_arbitrations = []
    tick_diagnostics = []
    dangling_sources = []

    for tick in full_ticks:
        states_by_cid = {}
        for entity_result in tick["entities"].values():
            states_by_cid.update(entity_result["states"])

        for entity_id, entity_result in tick["entities"].items():
            for arb in entity_result["arbitrations"]:
                mutex_arbitrations.append({
                    "tick_index": tick["tick_index"],
                    "event_seq": tick["event_seq"],
                    "tick_title": tick["title"],
                    "tide": tick["context"]["tide"],
                    **arb,
                })

        disabled = []
        blocked = []
        for cid in sorted(states_by_cid):
            state = states_by_cid[cid]
            if state["state"] in (ST_DISABLED_DEFECT, ST_MUTEX_CONFLICT):
                disabled.append(_compact_state(cid, state))
            elif state["state"] == ST_BLOCKED:
                blocked.append(_compact_state(cid, state))

        tick_diagnostics.append({
            "tick_index": tick["tick_index"],
            "event_seq": tick["event_seq"],
            "title": tick["title"],
            "context": tick["context"],
            "disabled_components": disabled,
            "blocked_components": blocked,
        })

        for cid, state in sorted(states_by_cid.items()):
            comp = graph["comp_by_id"].get(cid)
            if comp is None or comp.get("kind") not in GATE_BRIDGE_KINDS:
                continue
            owner = graph["entity_by_id"][comp["entity_id"]]
            if owner["type"] != "gate":
                continue
            # 只追踪“本应表现却未能启用”的接桥组件：缺陷降级 / 互斥冲突 / 前置阻挡
            if state["state"] not in (ST_BLOCKED, ST_DISABLED_DEFECT, ST_MUTEX_CONFLICT):
                continue
            chain = trace_chain(graph, states_by_cid, cid)
            root = chain[-1] if chain else {}
            dangling_sources.append({
                "tick_index": tick["tick_index"],
                "event_seq": tick["event_seq"],
                "tick_title": tick["title"],
                "gate_entity": comp["entity_id"],
                "gate_name": owner["name"],
                "component": cid,
                "component_name": comp["name"],
                "kind": comp["kind"],
                "final_state": state["state"],
                "reason_code": state.get("reason_code"),
                "chain": chain,
                "root_code": root.get("reason_code"),
                "blocking_gate": comp["entity_id"],
                "conclusion": _conclusion(state, chain, comp["entity_id"]),
            })

    return {
        "schema": SCHEMA_ATTRIBUTION,
        "seed": sample["seed"],
        "break_attributions": break_attributions,
        "mutex_arbitrations": mutex_arbitrations,
        "tick_diagnostics": tick_diagnostics,
        "dangling_sources": dangling_sources,
    }


def _conclusion(state, chain, gate_id):
    root_code = chain[-1].get("reason_code") if chain else state.get("reason_code")
    if root_code == "CYCLE_DEPENDENCY":
        return f"登船口 {gate_id} 的接桥表现无法放下：依赖链命中循环依赖，环内组件已降级禁用"
    if root_code == "MISSING_PREREQUISITE":
        return f"登船口 {gate_id} 的接桥表现悬空：依赖链存在缺失前置组件，断裂边已归因"
    if root_code == "MUTEX_PRIORITY_TIE":
        return f"登船口 {gate_id} 的互斥组件优先级相同，裁决失败（E_CONFLICT），无接桥组件启用"
    if root_code == "AUTH_REVOKED":
        return f"登船口 {gate_id} 授权未生效，挡杆/前置链路未启用，接桥被阻挡"
    if root_code == "SWITCH_OFF":
        return f"登船口 {gate_id} 实体切换未打开，接桥链路未激活"
    return f"登船口 {gate_id} 的接桥组件因前置未启用而被阻挡（{root_code}）"
