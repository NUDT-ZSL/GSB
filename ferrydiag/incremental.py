"""增量重算：事件变化 -> 依赖闭包 -> 仅重算受影响实体 -> 与全量比对。"""

from collections import deque

from .graph import auth_gate_of
from .model import SCHEMA_COMPARE
from .schedule import (
    Scheduler,
    apply_changes,
    assemble_tick,
    initial_context,
)


def derive_affected(sample, graph, event):
    """根据单个事件的变化维度，求受影响组件闭包与实体集合。

    种子组件：
    - 潮位变化：所有声明了 tide_in 的组件（适用集合可能翻转）；
    - 授权变化：auth_required 且授权门为该登船口的组件；
    - 切换变化：该实体挂载的全部组件。
    闭包沿依赖边方向（前置 -> 后继）做下游传播：被改变组件的后继可能被
    阻挡或改变启用顺序。实体集合取闭包节点与种子节点的挂载实体。
    """
    comp_by_id = graph["comp_by_id"]
    entity_by_id = graph["entity_by_id"]
    out_adj = graph["out_adj"]
    seeds = set()
    change_summary = []

    for change in event.get("changes", []):
        kind = change["type"]
        if kind == "tide":
            change_summary.append({"type": "tide", "level": change["level"]})
            for comp in sample["components"]:
                if comp.get("tide_in") is not None:
                    seeds.add(comp["cid"])
        elif kind == "auth":
            gate = change["gate"]
            change_summary.append({"type": "auth", "gate": gate,
                                   "authorized": change["authorized"]})
            for comp in sample["components"]:
                if comp.get("auth_required") and auth_gate_of(comp, entity_by_id) == gate:
                    seeds.add(comp["cid"])
        elif kind == "switch":
            entity_id = change["entity"]
            change_summary.append({"type": "switch", "entity": entity_id,
                                   "on": change["on"]})
            for comp in sample["components"]:
                if comp["entity_id"] == entity_id:
                    seeds.add(comp["cid"])
        else:
            raise ValueError(f"未知事件变化类型: {kind}")

    closure = set(seeds)
    queue = deque(sorted(seeds))
    while queue:
        node = queue.popleft()
        for nxt in out_adj.get(node, ()):
            if nxt not in closure:
                closure.add(nxt)
                queue.append(nxt)

    affected_entities = sorted({
        comp_by_id[cid]["entity_id"] for cid in closure if cid in comp_by_id
    })
    all_entities = sorted(entity_by_id)
    carried_entities = sorted(eid for eid in all_entities if eid not in affected_entities)

    return {
        "event_seq": event["event_seq"],
        "title": event["title"],
        "changes": change_summary,
        "seed_components": sorted(seeds),
        "closure_components": sorted(closure),
        "affected_entities": affected_entities,
        "recomputed_entities": affected_entities,
        "carried_entities": carried_entities,
    }


def run_incremental(sample, graph):
    """按事件推进的增量重算，返回 (增量 ticks, 每事件影响记录)。"""
    scheduler = Scheduler(sample, graph)
    ctx = initial_context(sample)

    baseline = scheduler.resolve_tick(ctx)
    inc_ticks = [
        assemble_tick(0, None, "初始基线（增量基线，全量计算）",
                      ctx, baseline["entities"], sample)
    ]
    impact_records = []
    previous_tick = inc_ticks[0]

    for event in sample["events"]:
        impact = derive_affected(sample, graph, event)
        impact_records.append(impact)

        ctx = apply_changes(ctx, event["changes"], sample["tide_levels"]["cm"])

        external_states = {}
        for entity_result in previous_tick["entities"].values():
            external_states.update(entity_result["states"])

        fresh = scheduler.resolve_tick(
            ctx,
            scope_entities=impact["affected_entities"],
            external_states=external_states,
        )

        merged_entities = dict(previous_tick["entities"])
        for entity_id in impact["affected_entities"]:
            merged_entities[entity_id] = fresh["entities"][entity_id]

        tick = assemble_tick(
            event["event_seq"] + 1,
            event["event_seq"],
            event["title"],
            ctx,
            merged_entities,
            sample,
        )
        inc_ticks.append(tick)
        previous_tick = tick

    return inc_ticks, impact_records


def compare_timelines(full_ticks, inc_ticks):
    """逐 tick、逐实体比对启用序列（并附带全局顺序与状态比对）。"""
    sequence_mismatches = []
    state_mismatch_count = 0
    global_mismatches = []
    first_mismatch = None

    if len(full_ticks) != len(inc_ticks):
        first_mismatch = {
            "kind": "tick_count",
            "full_tick_count": len(full_ticks),
            "incremental_tick_count": len(inc_ticks),
        }
        return {
            "schema": SCHEMA_COMPARE,
            "consistent": False,
            "first_mismatch": first_mismatch,
            "sequence_mismatch_count": 1,
            "state_mismatch_count": 0,
            "global_order_consistent": False,
            "mismatches": [first_mismatch],
        }

    for full_tick, inc_tick in zip(full_ticks, inc_ticks):
        tick_index = full_tick["tick_index"]
        event_seq = full_tick.get("event_seq")

        if full_tick.get("global_enable_order") != inc_tick.get("global_enable_order"):
            mismatch = {
                "kind": "global_order",
                "tick_index": tick_index,
                "event_seq": event_seq,
                "entity_id": "<GLOBAL>",
                "full_sequence": full_tick.get("global_enable_order"),
                "incremental_sequence": inc_tick.get("global_enable_order"),
            }
            global_mismatches.append(mismatch)
            if first_mismatch is None:
                first_mismatch = mismatch

        entity_ids = sorted(set(full_tick["entities"]) | set(inc_tick["entities"]))
        for entity_id in entity_ids:
            full_entity = full_tick["entities"].get(entity_id, {})
            inc_entity = inc_tick["entities"].get(entity_id, {})
            full_sequence = full_entity.get("sequence", [])
            inc_sequence = inc_entity.get("sequence", [])
            if full_sequence != inc_sequence:
                mismatch = {
                    "kind": "entity_sequence",
                    "tick_index": tick_index,
                    "event_seq": event_seq,
                    "entity_id": entity_id,
                    "full_sequence": full_sequence,
                    "incremental_sequence": inc_sequence,
                }
                sequence_mismatches.append(mismatch)
                if first_mismatch is None:
                    first_mismatch = mismatch

            full_states = full_entity.get("states", {})
            inc_states = inc_entity.get("states", {})
            for cid in sorted(set(full_states) | set(inc_states)):
                if full_states.get(cid) != inc_states.get(cid):
                    state_mismatch_count += 1

    consistent = not sequence_mismatches and not global_mismatches
    return {
        "schema": SCHEMA_COMPARE,
        "consistent": consistent,
        "checked_tick_count": len(full_ticks),
        "checked_entity_tick_pairs": sum(
            len(t["entities"]) for t in full_ticks
        ),
        "sequence_mismatch_count": len(sequence_mismatches),
        "state_mismatch_count": state_mismatch_count,
        "global_order_consistent": not global_mismatches,
        "first_mismatch": first_mismatch,
        "mismatches": sequence_mismatches + global_mismatches,
    }


def build_compare_report(sample, graph, full_ticks, inc_ticks, impact_records):
    comparison = compare_timelines(full_ticks, inc_ticks)
    comparison["seed"] = sample["seed"]
    comparison["events"] = [
        {
            "event_seq": rec["event_seq"],
            "title": rec["title"],
            "affected_entities": rec["affected_entities"],
            "recomputed_entity_count": len(rec["recomputed_entities"]),
            "carried_entities": rec["carried_entities"],
            "closure_component_count": len(rec["closure_components"]),
        }
        for rec in impact_records
    ]
    comparison["impact_detail"] = impact_records
    return comparison
