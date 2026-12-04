"""逐时刻启用调度：资格判定、互斥裁决、依赖闭包启用与拓扑+代价排序。

排序规则（全系统一致、确定性）：
- 拓扑约束优先：前置组件必须先于后继；
- Kahn 算法每一步在“零未满足前置”的候选中选择 ``cost`` 最小者，
  代价相同按组件 cid 字典序，因此同一实体的序列稳定可复现；
- 实体级序列取该实体组件在实体内部依赖上的局部拓扑序
  （跨实体边只决定启用/阻挡与全局顺序，不改变同一实体内两个组件的相对次序）；
- 全局顺序在全部已启用组件上跑同一 Kahn 规则，供客户端整体启用参照。
"""

import copy
import heapq
from collections import defaultdict

from .graph import auth_gate_of
from .model import (
    E_CONFLICT,
    OUTCOME_CONFLICT,
    OUTCOME_IDLE,
    OUTCOME_RESOLVED,
    OUTCOME_SINGLE,
    RC_AUTH_REVOKED,
    RC_BLOCKED,
    RC_CYCLE,
    RC_ENABLED,
    RC_MUTEX_LOWER_PRIORITY,
    RC_MUTEX_TIE,
    RC_SWITCH_OFF,
    RC_TIDE_MISMATCH,
    ST_BLOCKED,
    ST_DISABLED_DEFECT,
    ST_ENABLED,
    ST_INELIGIBLE,
    ST_MUTEX_CONFLICT,
    ST_MUTEX_SUPPRESSED,
)


def initial_context(sample):
    return {
        "tide": sample["tide_levels"]["initial"],
        "tide_cm": sample["tide_levels"]["cm"][sample["tide_levels"]["initial"]],
        "auth": {e["id"]: False for e in sample["entities"] if e["type"] == "gate"},
        "switch": {e["id"]: False for e in sample["entities"]},
    }


def apply_changes(context, changes, tide_cm):
    ctx = copy.deepcopy(context)
    for change in changes:
        kind = change["type"]
        if kind == "tide":
            ctx["tide"] = change["level"]
            ctx["tide_cm"] = tide_cm[change["level"]]
        elif kind == "auth":
            ctx["auth"][change["gate"]] = bool(change["authorized"])
        elif kind == "switch":
            ctx["switch"][change["entity"]] = bool(change["on"])
        else:
            raise ValueError(f"未知事件变化类型: {kind}")
    return ctx


def local_toposort(comp_by_id, enabled_ids, entity_id):
    """实体内部依赖上的确定性拓扑+代价排序。"""
    enabled = set(enabled_ids)
    indegree = {cid: 0 for cid in enabled}
    out_adj = defaultdict(list)
    for cid in enabled:
        comp = comp_by_id[cid]
        for prereq in comp.get("depends_on", []):
            if prereq in enabled and comp_by_id[prereq]["entity_id"] == entity_id:
                out_adj[prereq].append(cid)
                indegree[cid] += 1
    heap = [
        (comp_by_id[cid]["cost"], cid)
        for cid in enabled
        if indegree[cid] == 0
    ]
    heapq.heapify(heap)
    order = []
    while heap:
        _, cid = heapq.heappop(heap)
        order.append(cid)
        for nxt in sorted(out_adj[cid]):
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                heapq.heappush(heap, (comp_by_id[nxt]["cost"], nxt))
    if len(order) != len(enabled):
        raise RuntimeError(f"实体 {entity_id} 启用集合存在环，无法拓扑排序")
    return order


def global_toposort(comp_by_id, enabled_ids):
    """跨实体全局拓扑+代价排序。"""
    enabled = set(enabled_ids)
    indegree = {cid: 0 for cid in enabled}
    out_adj = defaultdict(list)
    for cid in enabled:
        for prereq in comp_by_id[cid].get("depends_on", []):
            if prereq in enabled:
                out_adj[prereq].append(cid)
                indegree[cid] += 1
    heap = [
        (comp_by_id[cid]["cost"], cid)
        for cid in enabled
        if indegree[cid] == 0
    ]
    heapq.heapify(heap)
    order = []
    while heap:
        _, cid = heapq.heappop(heap)
        order.append(cid)
        for nxt in sorted(out_adj[cid]):
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                heapq.heappush(heap, (comp_by_id[nxt]["cost"], nxt))
    if len(order) != len(enabled):
        raise RuntimeError("全局启用集合存在环，无法拓扑排序")
    return order


class Scheduler:
    """逐时刻解析器；``scope_entities`` 用于增量模式只重算受影响实体。"""

    def __init__(self, sample, graph):
        self.sample = sample
        self.graph = graph
        self.comp_by_id = graph["comp_by_id"]
        self.entity_by_id = graph["entity_by_id"]
        self.structural_defects = graph["structural_defects"]
        self.edge_by_pair = {
            (e["src"], e["dst"]): e for e in graph["diagnosis"]["edges"]
        }
        self.groups_by_entity = defaultdict(list)
        for rule in sample["mutex_rules"]:
            self.groups_by_entity[rule["entity_id"]].append(rule)

    def is_eligible(self, comp, ctx):
        """返回 (是否满足激活条件, 不满足原因码)。"""
        owner_id = comp["entity_id"]
        if comp.get("switch_required", True) and not ctx["switch"].get(owner_id, False):
            return False, RC_SWITCH_OFF
        tide_in = comp.get("tide_in")
        if tide_in is not None and ctx["tide"] not in tide_in:
            return False, RC_TIDE_MISMATCH
        if comp.get("auth_required"):
            gate = auth_gate_of(comp, self.entity_by_id)
            if not ctx["auth"].get(gate, False):
                return False, RC_AUTH_REVOKED
        return True, None

    def arbitrate(self, rule, ctx):
        """对一个互斥组在当前时刻做优先级裁决。"""
        candidates = []
        candidate_records = []
        for cid in rule["components"]:
            comp = self.comp_by_id[cid]
            eligible, reason = self.is_eligible(comp, ctx)
            defects = self.structural_defects.get(cid, [])
            record = {
                "cid": cid,
                "name": comp["name"],
                "priority": comp.get("priority", 0),
                "cost": comp["cost"],
                "eligible": eligible,
                "ineligible_reason": reason,
                "structural_defects": defects,
            }
            candidate_records.append(record)
            if eligible and not defects:
                candidates.append((comp.get("priority", 0), comp["cost"], cid))

        result = {
            "group_id": rule["group_id"],
            "entity_id": rule["entity_id"],
            "group_name": rule.get("name", rule["group_id"]),
            "rule": rule.get("rule", "priority"),
            "tie_policy": rule.get("tie_policy", E_CONFLICT),
            "candidates": candidate_records,
            "outcome": OUTCOME_IDLE,
            "conflict_code": None,
            "winner": None,
            "conflicting_components": [],
            "final_enabled": [],
        }
        if not candidates:
            result["outcome"] = OUTCOME_IDLE
            return result

        top_priority = max(item[0] for item in candidates)
        top = sorted(
            [cid for prio, _cost, cid in candidates if prio == top_priority],
            key=lambda cid: cid,
        )
        if len(top) == 1:
            winner = top[0]
            result["outcome"] = (
                OUTCOME_SINGLE
                if len(candidates) == 1
                else OUTCOME_RESOLVED
            )
            result["winner"] = winner
            result["final_enabled"] = [winner]
            return result

        result["outcome"] = OUTCOME_CONFLICT
        result["conflict_code"] = E_CONFLICT
        result["conflicting_components"] = top
        result["final_enabled"] = []
        return result

    def resolve_tick(self, ctx, scope_entities=None, external_states=None):
        scope = set(self.entity_by_id) if scope_entities is None else set(scope_entities)
        external_states = external_states or {}

        phase = {}
        arbitrations_by_entity = {}

        for entity_id in sorted(scope):
            entity_components = sorted(
                (c for c in self.sample["components"] if c["entity_id"] == entity_id),
                key=lambda c: c["cid"],
            )
            eligibility = {}
            for comp in entity_components:
                eligible, reason = self.is_eligible(comp, ctx)
                eligibility[comp["cid"]] = (eligible, reason)
                if not eligible:
                    phase[comp["cid"]] = {
                        "phase": ST_INELIGIBLE,
                        "reason_code": reason,
                    }
                elif comp["cid"] in self.structural_defects:
                    defect = self.structural_defects[comp["cid"]][0]
                    phase[comp["cid"]] = {
                        "phase": ST_DISABLED_DEFECT,
                        "reason_code": defect["defect"],
                        "basis": defect,
                    }
                else:
                    phase[comp["cid"]] = {"phase": "ready"}

            arbitrations = []
            mutex_phase = {}
            for rule in self.groups_by_entity.get(entity_id, []):
                arb = self.arbitrate(rule, ctx)
                arbitrations.append(arb)
                for record in arb["candidates"]:
                    cid = record["cid"]
                    if not record["eligible"] or record["structural_defects"]:
                        continue
                    if arb["outcome"] == OUTCOME_CONFLICT and cid in arb["conflicting_components"]:
                        mutex_phase[cid] = {
                            "phase": ST_MUTEX_CONFLICT,
                            "reason_code": RC_MUTEX_TIE,
                            "basis": {
                                "group_id": arb["group_id"],
                                "code": E_CONFLICT,
                                "conflicting_components": arb["conflicting_components"],
                            },
                        }
                    elif arb["winner"] == cid:
                        mutex_phase[cid] = {"phase": "ready"}
                    else:
                        winner_rec = next(
                            r for r in arb["candidates"] if r["cid"] == arb["winner"]
                        )
                        mutex_phase[cid] = {
                            "phase": ST_MUTEX_SUPPRESSED,
                            "reason_code": RC_MUTEX_LOWER_PRIORITY,
                            "basis": {
                                "group_id": arb["group_id"],
                                "winner": arb["winner"],
                                "winner_priority": winner_rec["priority"],
                                "component_priority": record["priority"],
                            },
                        }
            phase.update(mutex_phase)
            arbitrations_by_entity[entity_id] = arbitrations

        memo = {}
        visiting = set()

        def evaluate(cid):
            if cid in memo:
                return memo[cid]
            if cid not in self.comp_by_id:
                state = {
                    "state": ST_DISABLED_DEFECT,
                    "reason_code": RC_MISSING_PREREQ,
                    "basis": {"missing_cid": cid},
                }
                memo[cid] = state
                return state
            owner_entity = self.comp_by_id[cid]["entity_id"]
            if owner_entity not in scope:
                state = external_states.get(cid)
                if state is None:
                    state = {
                        "state": ST_BLOCKED,
                        "reason_code": RC_BLOCKED,
                        "basis": {"note": "增量重算缺少外部前置状态"},
                    }
                memo[cid] = state
                return state

            current = phase[cid]
            if current["phase"] != "ready":
                state = {
                    "state": current["phase"],
                    "reason_code": current.get("reason_code"),
                    "basis": current.get("basis"),
                }
                memo[cid] = state
                return state

            if cid in visiting:
                state = {
                    "state": ST_DISABLED_DEFECT,
                    "reason_code": RC_CYCLE,
                    "basis": {"note": "运行时依赖环保护"},
                }
                memo[cid] = state
                return state
            visiting.add(cid)

            blocking = None
            comp = self.comp_by_id[cid]
            for prereq in comp.get("depends_on", []):
                prereq_state = evaluate(prereq)
                if prereq_state["state"] != ST_ENABLED:
                    edge = self.edge_by_pair.get((prereq, cid))
                    blocking = {
                        "state": ST_BLOCKED,
                        "reason_code": RC_BLOCKED,
                        "basis": {
                            "edge_id": edge["edge_id"] if edge else None,
                            "edge_status": edge["status"] if edge else None,
                            "src": prereq,
                            "dst": cid,
                            "prerequisite_state": prereq_state["state"],
                            "prerequisite_reason": prereq_state.get("reason_code"),
                            "prerequisite_basis": prereq_state.get("basis"),
                        },
                    }
                    break
            visiting.discard(cid)

            state = blocking or {"state": ST_ENABLED, "reason_code": RC_ENABLED}
            memo[cid] = state
            return state

        entities = {}
        for entity_id in sorted(scope):
            entity_components = sorted(
                (c for c in self.sample["components"] if c["entity_id"] == entity_id),
                key=lambda c: c["cid"],
            )
            states = {}
            enabled_ids = []
            for comp in entity_components:
                cid = comp["cid"]
                result_state = evaluate(cid)
                states[cid] = {
                    "cid": cid,
                    "entity_id": entity_id,
                    "kind": comp["kind"],
                    "name": comp["name"],
                    "cost": comp["cost"],
                    "presentation": bool(comp.get("presentation", False)),
                    **result_state,
                }
                if result_state["state"] == ST_ENABLED:
                    enabled_ids.append(cid)
            sequence = local_toposort(self.comp_by_id, enabled_ids, entity_id)
            entities[entity_id] = {
                "entity_id": entity_id,
                "sequence": sequence,
                "states": states,
                "arbitrations": arbitrations_by_entity[entity_id],
            }

        return {"entities": entities, "state_cache": memo}


def _tick_context_summary(ctx, sample):
    return {
        "tide": ctx["tide"],
        "tide_label": {"low": "低潮", "mid": "中潮", "high": "高潮"}[ctx["tide"]],
        "tide_cm": ctx["tide_cm"],
        "auth": dict(ctx["auth"]),
        "switch": dict(ctx["switch"]),
    }


def assemble_tick(tick_index, event_seq, title, ctx, entities, sample):
    enabled_ids = []
    states_map = {}
    for entity_result in entities.values():
        for cid, state in entity_result["states"].items():
            states_map[cid] = state
            if state["state"] == ST_ENABLED:
                enabled_ids.append(cid)
    global_order = global_toposort(
        {c["cid"]: c for c in sample["components"]}, enabled_ids
    )
    return {
        "tick_index": tick_index,
        "event_seq": event_seq,
        "title": title,
        "context": _tick_context_summary(ctx, sample),
        "global_enable_order": global_order,
        "entities": entities,
    }


def run_full_timeline(sample, graph):
    """全量重算：基线 + 每个事件时刻。"""
    scheduler = Scheduler(sample, graph)
    ctx = initial_context(sample)
    baseline = scheduler.resolve_tick(ctx)
    ticks = [
        assemble_tick(
            0, None, "初始基线（事件发生前，所有切换关闭、授权收回）",
            ctx, baseline["entities"], sample,
        )
    ]
    for event in sample["events"]:
        ctx = apply_changes(ctx, event["changes"], sample["tide_levels"]["cm"])
        resolved = scheduler.resolve_tick(ctx)
        ticks.append(
            assemble_tick(
                event["event_seq"] + 1,
                event["event_seq"],
                event["title"],
                ctx,
                resolved["entities"],
                sample,
            )
        )
    return ticks
