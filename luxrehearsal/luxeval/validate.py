"""输入目录装载与业务校验。

输入目录包含（均为本地 JSON，无外部依赖）：
terminals.json channels.json subscriptions.json topology.json exhibits.json
events.json change.json history.json baseline_snapshot.json
"""

from __future__ import annotations

import os
from typing import Any

from .errors import (
    E_CYCLE_TOPO,
    E_EVENT_ORDER,
    E_EVENT_REF,
    E_IO,
    E_POLICY,
    E_REF_CHANNEL,
    E_REF_EXHIBIT,
    E_REF_TERMINAL,
    E_ROLLBACK_CYCLE,
    E_SCHEMA,
    EvalError,
    detail,
)
from .jsonio import load_json

INPUT_FILES = {
    "terminals": "terminals.json",
    "channels": "channels.json",
    "subscriptions": "subscriptions.json",
    "topology": "topology.json",
    "exhibits": "exhibits.json",
    "events": "events.json",
    "change": "change.json",
    "history": "history.json",
    "baseline": "baseline_snapshot.json",
}

REQUIRED_POLICY_KEYS = {
    "state_horizon_tick": int,
    "confirm_timeout_periods": (int, float),
    "stale_after_periods": (int, float),
    "risk": dict,
    "approval": dict,
    "rollback": dict,
}


def load_input_dir(input_dir: str) -> dict[str, Any]:
    if not os.path.isdir(input_dir):
        raise EvalError(E_IO, f"输入目录不存在: {input_dir}", [{"location": input_dir, "reason": "not_a_directory"}])
    data: dict[str, Any] = {}
    for key, filename in INPUT_FILES.items():
        path = os.path.join(input_dir, filename)
        data[key] = load_json(path)
    validate_all(data)
    data["_input_dir"] = os.path.abspath(input_dir)
    return data


def _require_list(container: dict[str, Any], key: str, location: str, details: list[dict[str, Any]]) -> list[Any]:
    value = container.get(key)
    if not isinstance(value, list):
        raise EvalError(E_SCHEMA, f"{location} 缺少列表字段 `{key}`", [detail(location, key, value, "expected list")])
    return value


def validate_all(data: dict[str, Any]) -> None:
    details: list[dict[str, Any]] = []
    terminals = _require_list(data["terminals"], "terminals", "terminals.json", details)
    channels = _require_list(data["channels"], "channels", "channels.json", details)
    subscriptions = _require_list(data["subscriptions"], "edges", "subscriptions.json", details)
    topology = data["topology"]
    if not isinstance(topology, dict):
        raise EvalError(E_SCHEMA, "topology.json 顶层必须是对象", [detail("topology.json", "<root>", topology, "expected object")])
    exhibits = _require_list(data["exhibits"], "exhibits", "exhibits.json", details)
    events = _require_list(data["events"], "events", "events.json", details)
    change = data["change"]
    history = _require_list(data["history"], "records", "history.json", details)
    baseline = data["baseline"]
    if not isinstance(baseline, dict) or not isinstance(baseline.get("exhibits"), list):
        raise EvalError(E_SCHEMA, "baseline_snapshot.json 必须含 exhibits 列表", [])

    term_ids: set[str] = set()
    for idx, term in enumerate(terminals):
        loc = f"terminals.json#terminals[{idx}]"
        if not isinstance(term, dict):
            raise EvalError(E_SCHEMA, f"{loc} 必须是对象", [])
        tid = term.get("terminal_id")
        if not isinstance(tid, str) or not tid:
            raise EvalError(E_SCHEMA, f"{loc} 缺少 terminal_id", [detail(loc, "terminal_id", tid, "required non-empty string")])
        if tid in term_ids:
            raise EvalError(E_SCHEMA, f"终端编号重复: {tid}", [detail(loc, "terminal_id", tid, "duplicate")])
        term_ids.add(tid)
        if not isinstance(term.get("zone"), str) or not term["zone"]:
            raise EvalError(E_SCHEMA, f"{loc} 缺少 zone", [detail(loc, "zone", term.get("zone"), "required string")])
        if not isinstance(term.get("report_period_ticks"), int) or term["report_period_ticks"] <= 0:
            raise EvalError(E_SCHEMA, f"{loc} report_period_ticks 必须为正整数",
                            [detail(loc, "report_period_ticks", term.get("report_period_ticks"), "positive int")])
        subs = term.get("subscribed_channels")
        if not isinstance(subs, list) or not subs or not all(isinstance(c, str) for c in subs):
            raise EvalError(E_SCHEMA, f"{loc} subscribed_channels 必须为非空字符串列表",
                            [detail(loc, "subscribed_channels", subs, "non-empty string list")])

    channel_ids: set[str] = set()
    for idx, channel in enumerate(channels):
        loc = f"channels.json#channels[{idx}]"
        cid = channel.get("channel_id")
        if not isinstance(cid, str) or not cid:
            raise EvalError(E_SCHEMA, f"{loc} 缺少 channel_id", [detail(loc, "channel_id", cid, "required")])
        if cid in channel_ids:
            raise EvalError(E_SCHEMA, f"通道编号重复: {cid}", [detail(loc, "channel_id", cid, "duplicate")])
        channel_ids.add(cid)
        if not isinstance(channel.get("zone"), str):
            raise EvalError(E_SCHEMA, f"{loc} 缺少 zone", [detail(loc, "zone", channel.get("zone"), "required string")])

    exhibit_ids: set[str] = set()
    for idx, exhibit in enumerate(exhibits):
        loc = f"exhibits.json#exhibits[{idx}]"
        eid = exhibit.get("exhibit_id")
        if not isinstance(eid, str) or not eid:
            raise EvalError(E_SCHEMA, f"{loc} 缺少 exhibit_id", [detail(loc, "exhibit_id", eid, "required")])
        if eid in exhibit_ids:
            raise EvalError(E_SCHEMA, f"展项编号重复: {eid}", [detail(loc, "exhibit_id", eid, "duplicate")])
        exhibit_ids.add(eid)
        for field in ("design_lux",):
            if not isinstance(exhibit.get(field), (int, float)) or exhibit[field] <= 0:
                raise EvalError(E_SCHEMA, f"{loc} {field} 必须为正数", [detail(loc, field, exhibit.get(field), "positive number")])

    # 台账订阅通道引用存在
    ref_details: list[dict[str, Any]] = []
    for term in terminals:
        for cid in term["subscribed_channels"]:
            if cid not in channel_ids:
                ref_details.append(detail(
                    "terminals.json", f"subscribed_channels[{term['terminal_id']}]", cid,
                    "终端订阅了不存在的通道",
                ))
    if ref_details:
        raise EvalError(E_REF_CHANNEL, "终端台账存在指向不存在通道的订阅引用", ref_details)

    # subscriptions.json 边与台账一致且引用存在
    ledger_subs = {
        (term["terminal_id"], cid)
        for term in terminals for cid in term["subscribed_channels"]
    }
    edge_subs: set[tuple[str, str]] = set()
    for idx, edge in enumerate(subscriptions):
        loc = f"subscriptions.json#edges[{idx}]"
        tid, cid = edge.get("terminal_id"), edge.get("channel_id")
        if not isinstance(tid, str) or not isinstance(cid, str):
            raise EvalError(E_SCHEMA, f"{loc} 必须含 terminal_id/channel_id 字符串", [])
        if tid not in term_ids:
            raise EvalError(E_REF_TERMINAL, "订阅关系引用了不存在的终端",
                            [detail(loc, "terminal_id", tid, "unknown terminal")])
        if cid not in channel_ids:
            raise EvalError(E_REF_CHANNEL, "订阅关系引用了不存在的通道",
                            [detail(loc, "channel_id", cid, "unknown channel")])
        pair = (tid, cid)
        if pair in edge_subs:
            raise EvalError(E_SCHEMA, f"订阅关系重复: {pair}", [detail(loc, "pair", list(pair), "duplicate edge")])
        edge_subs.add(pair)
    if edge_subs != ledger_subs:
        missing_edges = sorted(ledger_subs - edge_subs)
        extra_edges = sorted(edge_subs - ledger_subs)
        raise EvalError(
            E_SCHEMA,
            "subscriptions.json 与终端台账 subscribed_channels 不一致",
            [{"location": "subscriptions.json", "missing_edges": missing_edges, "extra_edges": extra_edges}],
        )

    # 拓扑边引用与环检测
    channel_edges = _require_list(topology, "channel_dependencies", "topology.json#channel_dependencies", details)
    terminal_links = _require_list(topology, "terminal_links", "topology.json#terminal_links", details)
    exhibit_deps = _require_list(topology, "exhibit_dependencies", "topology.json#exhibit_dependencies", details)

    topo_refs: list[dict[str, Any]] = []
    chan_graph: dict[str, list[str]] = {cid: [] for cid in channel_ids}
    term_graph: dict[str, list[str]] = {tid: [] for tid in term_ids}
    for idx, edge in enumerate(channel_edges):
        loc = f"topology.json#channel_dependencies[{idx}]"
        src, dst = edge.get("from_channel"), edge.get("to_channel")
        if src not in channel_ids:
            topo_refs.append(detail(loc, "from_channel", src, "unknown channel"))
        if dst not in channel_ids:
            topo_refs.append(detail(loc, "to_channel", dst, "unknown channel"))
        if src in channel_ids and dst in channel_ids:
            chan_graph[src].append(dst)
    for idx, edge in enumerate(terminal_links):
        loc = f"topology.json#terminal_links[{idx}]"
        src, dst = edge.get("from_terminal"), edge.get("to_terminal")
        if src not in term_ids:
            topo_refs.append(detail(loc, "from_terminal", src, "unknown terminal"))
        if dst not in term_ids:
            topo_refs.append(detail(loc, "to_terminal", dst, "unknown terminal"))
        if src in term_ids and dst in term_ids:
            term_graph[src].append(dst)
    for idx, dep in enumerate(exhibit_deps):
        loc = f"topology.json#exhibit_dependencies[{idx}]"
        eid, tid, cid = dep.get("exhibit_id"), dep.get("terminal_id"), dep.get("channel_id")
        if eid not in exhibit_ids:
            topo_refs.append(detail(loc, "exhibit_id", eid, "unknown exhibit"))
        if tid not in term_ids:
            topo_refs.append(detail(loc, "terminal_id", tid, "unknown terminal"))
        if cid not in channel_ids:
            topo_refs.append(detail(loc, "channel_id", cid, "unknown channel"))
        weight = dep.get("weight")
        if not isinstance(weight, (int, float)) or weight <= 0:
            raise EvalError(E_SCHEMA, f"{loc} weight 必须为正数", [detail(loc, "weight", weight, "positive")])
        if (tid, cid) in term_ids and cid in channel_ids and (tid, cid) not in edge_subs:
            topo_refs.append(detail(loc, "terminal_id/channel_id", [tid, cid],
                                    "展项依赖的终端-通道组合不在订阅关系中"))
    if topo_refs:
        codes = {E_REF_CHANNEL if any("channel" in d["field"] for d in topo_refs) else E_REF_TERMINAL}
        code = E_REF_CHANNEL if any(d["field"] in ("from_channel", "to_channel", "channel_id") for d in topo_refs) else E_REF_TERMINAL
        if any(d["field"] == "exhibit_id" for d in topo_refs):
            code = E_REF_EXHIBIT
        raise EvalError(code, "依赖拓扑存在悬空引用", topo_refs)

    cycle = find_cycle(chan_graph) or find_cycle(term_graph)
    if cycle:
        raise EvalError(E_CYCLE_TOPO, "依赖拓扑存在有向环", [{"cycle": cycle, "graph": "dependency_topology"}])

    # 事件：统一时间序列严格单调 + 引用存在
    event_refs: list[dict[str, Any]] = []
    prev_time: int | None = None
    for idx, event in enumerate(events):
        loc = f"events.json#events[{idx}]"
        t = event.get("time")
        if not isinstance(t, int) or isinstance(t, bool) or t < 0:
            raise EvalError(E_SCHEMA, f"{loc} time 必须为非负整数", [detail(loc, "time", t, "non-negative int")])
        if prev_time is not None and t <= prev_time:
            raise EvalError(
                E_EVENT_ORDER,
                "事件时刻未严格单调递增",
                [detail(loc, "time", t, f"must be > previous time {prev_time}")],
            )
        prev_time = t
        etype = event.get("type")
        if etype == "terminal_confirm" or etype == "terminal_status":
            tid = event.get("terminal_id")
            if tid not in term_ids:
                event_refs.append(detail(loc, "terminal_id", tid, "unknown terminal"))
            cid = event.get("channel_id")
            if cid is not None and cid not in channel_ids:
                event_refs.append(detail(loc, "channel_id", cid, "unknown channel"))
        elif etype == "exhibit_measurement":
            eid = event.get("exhibit_id")
            if eid not in exhibit_ids:
                event_refs.append(detail(loc, "exhibit_id", eid, "unknown exhibit"))
            if not isinstance(event.get("lux"), (int, float)) or event["lux"] <= 0:
                raise EvalError(E_SCHEMA, f"{loc} lux 必须为正数", [detail(loc, "lux", event.get("lux"), "positive number")])
        else:
            raise EvalError(E_SCHEMA, f"{loc} 未知事件类型 {etype!r}", [detail(loc, "type", etype, "known event type required")])
    if event_refs:
        code = E_REF_EXHIBIT if any(d["field"] == "exhibit_id" for d in event_refs) else (
            E_REF_CHANNEL if any(d["field"] == "channel_id" for d in event_refs) else E_REF_TERMINAL
        )
        raise EvalError(E_EVENT_REF, "事件引用了不存在的实体", event_refs)

    # 变更声明结构与引用
    if not isinstance(change, dict):
        raise EvalError(E_SCHEMA, "change.json 顶层必须是对象", [])
    for field in ("change_id", "change_type", "issued_at_tick", "targets", "policy", "rollback_script"):
        if field not in change:
            raise EvalError(E_SCHEMA, f"change.json 缺少字段 `{field}`", [detail("change.json", field, None, "required")])
    if not isinstance(change["issued_at_tick"], int) or change["issued_at_tick"] < 0:
        raise EvalError(E_SCHEMA, "change.issued_at_tick 必须为非负整数", [])
    change_refs: list[dict[str, Any]] = []
    target_channels: set[str] = set()
    target_terminals: set[str] = set()
    for idx, target in enumerate(change["targets"]):
        loc = f"change.json#targets[{idx}]"
        kind = target.get("kind")
        if kind == "channel":
            cid = target.get("channel_id")
            target_channels.add(cid)
            if cid not in channel_ids:
                change_refs.append(detail(loc, "channel_id", cid, "unknown channel"))
            for vf in ("from_version", "to_version"):
                if not isinstance(target.get(vf), str):
                    raise EvalError(E_SCHEMA, f"{loc} {vf} 必须为字符串", [])
            if not isinstance(target.get("level_ratio"), (int, float)) or target["level_ratio"] <= 0:
                raise EvalError(E_SCHEMA, f"{loc} level_ratio 必须为正数", [])
        elif kind == "terminal":
            tid = target.get("terminal_id")
            target_terminals.add(tid)
            if tid not in term_ids:
                change_refs.append(detail(loc, "terminal_id", tid, "unknown terminal"))
            for vf in ("from_version", "to_version"):
                if not isinstance(target.get(vf), str):
                    raise EvalError(E_SCHEMA, f"{loc} {vf} 必须为字符串", [])
        else:
            raise EvalError(E_SCHEMA, f"{loc} target.kind 必须是 channel/terminal", [detail(loc, "kind", kind, "channel|terminal")])
    if change_refs:
        code = E_REF_CHANNEL if any(d["field"] == "channel_id" for d in change_refs) else E_REF_TERMINAL
        raise EvalError(code, "变更声明引用了不存在的终端或通道", change_refs)

    validate_policy(change.get("policy"), "change.json#policy")
    validate_rollback(change["rollback_script"], term_ids, channel_ids)

    # 历史记录
    for idx, record in enumerate(history):
        loc = f"history.json#records[{idx}]"
        for field in ("record_id", "zone", "change_type"):
            if not isinstance(record.get(field), str) or not record[field]:
                raise EvalError(E_SCHEMA, f"{loc} 缺少 {field}", [detail(loc, field, record.get(field), "required string")])
        for field in ("terminal_total", "confirmed_count", "nonconfirm_count", "failed_count",
                      "affected_exhibit_count", "deviated_exhibit_count"):
            value = record.get(field)
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise EvalError(E_SCHEMA, f"{loc} {field} 必须为非负整数", [detail(loc, field, value, "non-negative int")])
        if record["confirmed_count"] + record["nonconfirm_count"] + record["failed_count"] != record["terminal_total"]:
            raise EvalError(E_SCHEMA, f"{loc} 终端计数之和与 terminal_total 不一致",
                            [detail(loc, "terminal_total", record["terminal_total"], "counts must partition total")])
        if record["deviated_exhibit_count"] > record["affected_exhibit_count"]:
            raise EvalError(E_SCHEMA, f"{loc} 偏离展项数不能超过受影响展项数", [])

    # 基准快照
    baseline_by_eid = {item.get("exhibit_id"): item for item in baseline["exhibits"] if isinstance(item, dict)}
    for eid in exhibit_ids:
        item = baseline_by_eid.get(eid)
        if not item or not isinstance(item.get("baseline_lux"), (int, float)) or item["baseline_lux"] <= 0:
            raise EvalError(E_SCHEMA, f"baseline_snapshot.json 缺少展项 {eid} 的有效 baseline_lux",
                            [detail("baseline_snapshot.json", f"exhibits[{eid}]", None, "positive baseline_lux required")])


def validate_policy(policy: Any, location: str) -> None:
    if not isinstance(policy, dict):
        raise EvalError(E_POLICY, f"{location} 必须是对象", [])
    for key, kind in REQUIRED_POLICY_KEYS.items():
        if key not in policy:
            raise EvalError(E_POLICY, f"{location} 缺少策略字段 `{key}`", [detail(location, key, None, "required")])
        if kind is int and (not isinstance(policy[key], int) or isinstance(policy[key], bool)):
            raise EvalError(E_POLICY, f"{location}.{key} 必须为整数", [detail(location, key, policy[key], "int")])
    risk = policy["risk"]
    for key in ("breach_ratio", "amplitude_full_scale", "duration_full_ticks", "high_score", "medium_score"):
        if not isinstance(risk.get(key), (int, float)) or risk[key] <= 0:
            raise EvalError(E_POLICY, f"{location}.risk.{key} 必须为正数", [])
    if risk["medium_score"] >= risk["high_score"]:
        raise EvalError(E_POLICY, "risk.medium_score 必须小于 high_score", [])
    rb = policy["rollback"]
    for key in ("confirm_timeout_ticks", "horizon_tick", "tolerance_ratio", "step_alert_ratio"):
        if not isinstance(rb.get(key), (int, float)) or rb[key] <= 0:
            raise EvalError(E_POLICY, f"{location}.rollback.{key} 必须为正数", [])
    if not (0 < rb["tolerance_ratio"] < 1):
        raise EvalError(E_POLICY, "rollback.tolerance_ratio 必须在 (0,1)", [])


def validate_rollback(script: Any, term_ids: set[str], channel_ids: set[str]) -> None:
    if not isinstance(script, dict) or not isinstance(script.get("steps"), list) or not script["steps"]:
        raise EvalError(E_SCHEMA, "change.rollback_script.steps 必须为非空列表", [])
    steps = script["steps"]
    ids: set[str] = set()
    for idx, step in enumerate(steps):
        loc = f"rollback_script.steps[{idx}]"
        sid = step.get("step_id")
        if not isinstance(sid, str) or not sid:
            raise EvalError(E_SCHEMA, f"{loc} 缺少 step_id", [])
        if sid in ids:
            raise EvalError(E_SCHEMA, f"回滚步骤编号重复: {sid}", [detail(loc, "step_id", sid, "duplicate")])
        ids.add(sid)
        if not isinstance(step.get("at_tick"), int) or step["at_tick"] < 0:
            raise EvalError(E_SCHEMA, f"{loc} at_tick 必须为非负整数", [])
        deps = step.get("depends_on", [])
        if not isinstance(deps, list) or not all(isinstance(d, str) for d in deps):
            raise EvalError(E_SCHEMA, f"{loc} depends_on 必须为字符串列表", [])
        bindings = step.get("bindings")
        if not isinstance(bindings, list) or not bindings:
            raise EvalError(E_SCHEMA, f"{loc} bindings 必须为非空列表", [])
        for bidx, binding in enumerate(bindings):
            bloc = f"{loc}.bindings[{bidx}]"
            tid = binding.get("terminal_id")
            if tid not in term_ids:
                raise EvalError(E_REF_TERMINAL, "回滚绑定引用了不存在的终端",
                                [detail(bloc, "terminal_id", tid, "unknown terminal")])
            cid = binding.get("channel_id")
            if cid is not None and cid not in channel_ids:
                raise EvalError(E_REF_CHANNEL, "回滚绑定引用了不存在的通道",
                                [detail(bloc, "channel_id", cid, "unknown channel")])
            for vf in ("restore_version",):
                if not isinstance(binding.get(vf), str):
                    raise EvalError(E_SCHEMA, f"{bloc} restore_version 必须为字符串", [])
    for step in steps:
        for dep in step.get("depends_on", []):
            if dep not in ids:
                raise EvalError(E_ROLLBACK_CYCLE, "回滚步骤依赖指向不存在的步骤",
                                [detail("rollback_script", f"steps[{step['step_id']}].depends_on", dep, "unknown step")])
    cycle = find_cycle({s["step_id"]: list(s.get("depends_on", [])) for s in steps})
    if cycle:
        raise EvalError(E_ROLLBACK_CYCLE, "回滚步骤依赖存在环", [{"cycle": cycle}])


def find_cycle(graph: dict[str, list[str]]) -> list[str] | None:
    """返回检测到的环路径（节点 id 列表，首尾相同）；无环返回 None。"""
    WHITE, GRAY, BLACK = 0, 1, 2
    color = {node: WHITE for node in graph}
    stack: list[str] = []

    def dfs(node: str) -> list[str] | None:
        color[node] = GRAY
        stack.append(node)
        for nxt in graph.get(node, []):
            if nxt not in color:
                continue
            if color[nxt] == GRAY:
                return stack[stack.index(nxt):] + [nxt]
            if color[nxt] == WHITE:
                found = dfs(nxt)
                if found:
                    return found
        stack.pop()
        color[node] = BLACK
        return None

    for node in graph:
        if color[node] == WHITE:
            found = dfs(node)
            if found:
                return found
    return None


def topology_indexes(data: dict[str, Any]) -> dict[str, Any]:
    """构建常用索引，供图 / 状态 / 风险模块使用。"""
    terminals_by_id = {t["terminal_id"]: t for t in data["terminals"]["terminals"]}
    channels_by_id = {c["channel_id"]: c for c in data["channels"]["channels"]}
    exhibits_by_id = {e["exhibit_id"]: e for e in data["exhibits"]["exhibits"]}
    subs_by_terminal: dict[str, list[str]] = {tid: list(t.get("subscribed_channels", [])) for tid, t in terminals_by_id.items()}
    subscribers_by_channel: dict[str, list[str]] = {cid: [] for cid in channels_by_id}
    for edge in data["subscriptions"]["edges"]:
        subscribers_by_channel.setdefault(edge["channel_id"], []).append(edge["terminal_id"])
    deps_by_exhibit: dict[str, list[dict[str, Any]]] = {}
    deps_by_binding: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for dep in data["topology"]["exhibit_dependencies"]:
        deps_by_exhibit.setdefault(dep["exhibit_id"], []).append(dep)
        deps_by_binding.setdefault((dep["terminal_id"], dep["channel_id"]), []).append(dep)
    return {
        "terminals_by_id": terminals_by_id,
        "channels_by_id": channels_by_id,
        "exhibits_by_id": exhibits_by_id,
        "subs_by_terminal": subs_by_terminal,
        "subscribers_by_channel": subscribers_by_channel,
        "deps_by_exhibit": deps_by_exhibit,
        "deps_by_binding": deps_by_binding,
    }
