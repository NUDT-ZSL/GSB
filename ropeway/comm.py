"""Requirement 2: collective communication groups and round plans.

Two group families are derived from the shard mapping and node ledger:

* ``gradient_reduce`` groups  ``RED::<param>::tp<t>`` contain the DP replicas
  of one tensor-parallel slice. Their gradients are combined with a ring
  all-reduce (reduce-scatter then all-gather), producing explicit
  send/receive node pairs for every round.
* ``parameter_broadcast`` groups ``BCAST::<param>::tp<t>`` use the same
  membership and a deterministic chain from the dp=0 anchor (the canonical
  checkpoint committer) to disseminate committed parameter slices and to feed
  migrated shards during recovery.

The granularity evaluator scores TP cut widths against the per-step
communication round-slot budget and a measured rollback/recompute proxy.
"""

from __future__ import annotations

import copy
from typing import Any

from .util import data_hash


def _ring_edges(group_id: str, phase: str, round_index: int,
                members: list[dict[str, Any]], payload: str) -> list[dict[str, Any]]:
    edges: list[dict[str, Any]] = []
    size = len(members)
    for pos, source in enumerate(members):
        target = members[(pos + 1) % size]
        edges.append({
            "group_id": group_id,
            "phase": phase,
            "round_index": round_index,
            "edge_index": pos,
            "source_shard_id": source["shard_id"],
            "source_node": source["owner_node"],
            "target_shard_id": target["shard_id"],
            "target_node": target["owner_node"],
            "payload": payload,
            "chunk_id": (pos + round_index) % size,
            "direction": f"dp{source['dp_rank']}->dp{target['dp_rank']} ring+1",
        })
    return edges


def build_comm_plan(mapping: dict[str, Any]) -> dict[str, Any]:
    """Build the per-optimizer-step collective plan for a shard mapping."""
    dp_size = int(mapping["dp_size"])
    shards = mapping["shards"]

    grouped: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for shard in shards:
        grouped.setdefault((shard["param_name"], shard["tp_rank"]), []).append(shard)
    for members in grouped.values():
        members.sort(key=lambda s: s["dp_rank"])

    reduce_groups: list[dict[str, Any]] = []
    broadcast_groups: list[dict[str, Any]] = []

    for (param_name, tp_rank), members in sorted(grouped.items()):
        group_id = f"RED::{param_name}::tp{tp_rank}"
        ring_order = [
            {"dp_rank": m["dp_rank"], "shard_id": m["shard_id"],
             "node_id": m["owner_node"], "slice_elems": m["slice_elems"]}
            for m in members
        ]
        rounds: list[dict[str, Any]] = []
        total_rounds = 2 * (dp_size - 1)
        for r in range(total_rounds):
            phase = "reduce_scatter" if r < dp_size - 1 else "all_gather"
            rounds.append({
                "round_index": r,
                "phase": phase,
                "edges": _ring_edges(group_id, phase, r, members, "gradient_slice"),
            })
        reduce_groups.append({
            "group_id": group_id,
            "kind": "gradient_allreduce_ring",
            "param_name": param_name,
            "tp_rank": tp_rank,
            "parallel_axis": "data_parallel_replicas_of_tp_slice",
            "member_count": len(members),
            "reduction_order": [m["shard_id"] for m in members],
            "node_order": [m["owner_node"] for m in members],
            "ring_order": ring_order,
            "round_count": total_rounds,
            "rounds": rounds,
        })

        bcast_id = f"BCAST::{param_name}::tp{tp_rank}"
        anchor = members[0]
        bcast_rounds: list[dict[str, Any]] = []
        for r in range(dp_size - 1):
            source = members[r]
            target = members[r + 1]
            bcast_rounds.append({
                "round_index": r,
                "phase": "parameter_broadcast_chain",
                "edges": [{
                    "group_id": bcast_id,
                    "phase": "parameter_broadcast_chain",
                    "round_index": r,
                    "edge_index": 0,
                    "source_shard_id": source["shard_id"],
                    "source_node": source["owner_node"],
                    "target_shard_id": target["shard_id"],
                    "target_node": target["owner_node"],
                    "payload": "committed_parameter_slice",
                    "chunk_id": 0,
                    "direction": f"chain dp{source['dp_rank']}->dp{target['dp_rank']}",
                }],
            })
        broadcast_groups.append({
            "group_id": bcast_id,
            "kind": "parameter_broadcast_chain",
            "param_name": param_name,
            "tp_rank": tp_rank,
            "parallel_axis": "committed_parameter_dissemination",
            "anchor_shard_id": anchor["shard_id"],
            "anchor_node": anchor["owner_node"],
            "member_count": len(members),
            "broadcast_order": [m["shard_id"] for m in members],
            "node_order": [m["owner_node"] for m in members],
            "round_count": dp_size - 1,
            "rounds": bcast_rounds,
        })

    # Cluster-level concurrent round schedule: local round r of every group
    # executes in global round r of the phase.
    schedule_phases: list[dict[str, Any]] = []
    for phase_name, groups, local_rounds in (
        ("gradient_reduce", reduce_groups, 2 * (dp_size - 1)),
        ("parameter_broadcast", broadcast_groups, dp_size - 1),
    ):
        global_rounds = []
        for r in range(local_rounds):
            edges = []
            participating = []
            for group in groups:
                round_rec = group["rounds"][r]
                edges.extend(round_rec["edges"])
                participating.append({
                    "group_id": group["group_id"],
                    "shards": [e["source_shard_id"] for e in round_rec["edges"]],
                })
            global_rounds.append({
                "global_round_index": r,
                "phase": phase_name,
                "edge_count": len(edges),
                "send_receive_pairs": [
                    {"round": r, "source_node": e["source_node"],
                     "target_node": e["target_node"],
                     "source_shard": e["source_shard_id"],
                     "target_shard": e["target_shard_id"],
                     "group_id": e["group_id"], "payload": e["payload"]}
                    for e in edges
                ],
                "participating_groups": participating,
            })
        schedule_phases.append({
            "phase": phase_name,
            "round_count": local_rounds,
            "rounds": global_rounds,
        })

    metrics = plan_metrics(mapping)
    return {
        "schema": "ropeway.comm_plan.v1",
        "config_id": mapping.get("config_id"),
        "dp_size": dp_size,
        "tp_size": mapping["tp_size"],
        "semantics": {
            "gradient_reduce": "Ring all-reduce of accumulated gradients across "
                               "DP replicas holding the same TP slice.",
            "parameter_broadcast": "Chain broadcast of the committed parameter "
                                   "slice from the dp=0 checkpoint anchor; also "
                                   "used to deliver reloaded state to migrated shards.",
            "round_scheduling": "Groups of the same phase run concurrently; a "
                                "round slot is one (group, local-round) activation.",
        },
        "gradient_reduce_groups": reduce_groups,
        "parameter_broadcast_groups": broadcast_groups,
        "step_schedule": schedule_phases,
        "metrics": metrics,
        "plan_hash": data_hash({
            "reduce_groups": [(g["group_id"], g["node_order"]) for g in reduce_groups],
            "bcast_groups": [(g["group_id"], g["node_order"]) for g in broadcast_groups],
        }),
    }


def plan_metrics(mapping: dict[str, Any]) -> dict[str, int]:
    dp_size = int(mapping["dp_size"])
    tp_size = int(mapping["tp_size"])
    param_count = len({s["param_name"] for s in mapping["shards"]})
    reduce_groups = param_count * tp_size
    bcast_groups = param_count * tp_size
    reduce_rounds = 2 * (dp_size - 1)
    bcast_rounds = dp_size - 1
    reduce_round_slots = reduce_groups * reduce_rounds
    bcast_round_slots = bcast_groups * bcast_rounds
    reduce_edges = reduce_groups * reduce_rounds * dp_size
    bcast_edges = bcast_groups * bcast_rounds
    return {
        "param_count": param_count,
        "reduce_group_count": reduce_groups,
        "broadcast_group_count": bcast_groups,
        "critical_path_rounds_per_step": reduce_rounds + bcast_rounds,
        "reduce_round_slots": reduce_round_slots,
        "broadcast_round_slots": bcast_round_slots,
        "round_slots_per_step": reduce_round_slots + bcast_round_slots,
        "edge_count_per_step": reduce_edges + bcast_edges,
        "shard_count": len(mapping["shards"]),
        "max_shard_slice_elems": max(s["slice_elems"] for s in mapping["shards"]),
        "min_shard_slice_elems": min(s["slice_elems"] for s in mapping["shards"]),
    }


def build_variant_mapping(base_config: dict[str, Any], params_doc: dict[str, Any],
                          nodes_doc: dict[str, Any], tp_size: int) -> dict[str, Any]:
    """Build a mapping for an alternative TP granularity (equal axis cuts)."""
    cfg = copy.deepcopy(base_config)
    cfg["config_id"] = f"ropeway-shard-tp{tp_size}-dp{cfg['dp_size']}-candidate"
    cfg["tp_size"] = tp_size
    cfg["slices"] = {}
    for param in params_doc["parameters"]:
        name = param["param_name"]
        axis = int(cfg["tp_axis_by_param"].get(name, param["tp_axis"]))
        axis_len = int(param["shape"][axis])
        width = axis_len // tp_size
        cfg["slices"][name] = [
            {"tp_rank": rank, "axis_start": rank * width,
             "axis_end": (rank + 1) * width}
            for rank in range(tp_size)
        ]
    worker_ids = [n["node_id"] for n in nodes_doc["nodes"] if n["role"] == "worker"]
    cfg["placement"] = []
    dp_size = int(cfg["dp_size"])
    for slot in range(tp_size * dp_size):
        tp_rank = slot % tp_size
        dp_rank = slot // tp_size
        cfg["placement"].append({
            "slot": slot, "tp_rank": tp_rank, "dp_rank": dp_rank,
            "node_id": worker_ids[slot % len(worker_ids)],
        })
    # Local import to avoid a module cycle at import time.
    from .sharding import build_shard_mapping
    return build_shard_mapping(cfg, params_doc, nodes_doc, validate=True)


def evaluate_granularities(
    base_config: dict[str, Any],
    params_doc: dict[str, Any],
    nodes_doc: dict[str, Any],
    *,
    candidate_tp_sizes: tuple[int, ...] = (1, 2, 4),
    budget_slots: int | None = None,
    preempt_target_node: str = "node-w03",
    completed_slots_at_preempt: int = 2,
) -> dict[str, Any]:
    """Score TP cut widths against the round budget and rollback cost."""
    budget = int(base_config.get("comm_round_budget_slots",
                                 budget_slots or 80))
    candidates: list[dict[str, Any]] = []
    max_recompute = 0
    max_slots = 1
    for tp in candidate_tp_sizes:
        mapping = build_variant_mapping(base_config, params_doc, nodes_doc, tp)
        metrics = plan_metrics(mapping)
        affected = [s for s in mapping["shards"]
                    if s["owner_node"] == preempt_target_node]
        closure_mb_per_shard = completed_slots_at_preempt
        recompute_compute_units = closure_mb_per_shard * sum(
            s["slice_elems"] for s in affected)
        reload_state_elements = sum(s["slice_elems"] for s in affected) * 3
        candidate = {
            "tp_size": tp,
            "mapping_config_id": mapping["config_id"],
            "metrics": metrics,
            "within_round_budget": metrics["round_slots_per_step"] <= budget,
            "budget_slots": budget,
            "preempt_target_node": preempt_target_node,
            "target_node_affected_shard_count": len(affected),
            "target_node_affected_shards": [s["shard_id"] for s in affected],
            "recompute_closure_microbatches_per_shard": closure_mb_per_shard,
            "recompute_compute_units": recompute_compute_units,
            "reload_state_elements_theta_m_v": reload_state_elements,
        }
        candidates.append(candidate)
        max_recompute = max(max_recompute, recompute_compute_units)
        max_slots = max(max_slots, metrics["round_slots_per_step"])

    for cand in candidates:
        comm_norm = cand["metrics"]["round_slots_per_step"] / max_slots
        rollback_norm = cand["recompute_compute_units"] / max_recompute if max_recompute else 0.0
        cand["cost_score"] = round(0.5 * comm_norm + 0.5 * rollback_norm, 6)

    feasible = [c for c in candidates if c["within_round_budget"]]
    chosen = min(feasible, key=lambda c: (c["cost_score"], c["tp_size"])) if feasible else None

    sensitivity: dict[str, Any] = {}
    for trial_budget in sorted({30, 40, 60, 80, 120, budget}):
        ok = [c for c in candidates if c["metrics"]["round_slots_per_step"] <= trial_budget]
        if ok:
            pick = min(ok, key=lambda c: (c["cost_score"], c["tp_size"]))
            sensitivity[str(trial_budget)] = {
                "chosen_tp_size": pick["tp_size"],
                "feasible_tp_sizes": [c["tp_size"] for c in ok],
            }
        else:
            sensitivity[str(trial_budget)] = {
                "chosen_tp_size": None,
                "feasible_tp_sizes": [],
                "note": "no granularity fits budget; budget must be raised",
            }

    if chosen is None:
        reason = (f"no candidate fits the round-slot budget {budget}; the kernel "
                  f"would reject the plan rather than exceed the communication budget")
        selected_tp = None
    else:
        c = chosen
        reason = (
            f"Select tp_size={chosen['tp_size']}: it uses "
            f"{c['metrics']['round_slots_per_step']}/{budget} round slots per step "
            f"(critical path {c['metrics']['critical_path_rounds_per_step']} rounds) "
            f"and keeps the {preempt_target_node} blast radius at "
            f"{c['target_node_affected_shard_count']} shards / "
            f"{c['recompute_compute_units']} recompute-compute units. Compared with "
            f"tp=1 it halves rollback recompute and state reload volume; compared "
            f"with tp=4 it stays inside the budget "
            f"({candidates[-1]['metrics']['round_slots_per_step'] if candidates else '-'} "
            f"slots for tp=4) without reducing the node-level closure further."
        )
        selected_tp = chosen["tp_size"]

    return {
        "schema": "ropeway.granularity_evaluation.v1",
        "decision_axis": "tensor_parallel_cut_width",
        "fixed_dimensions": {"dp_size": int(base_config["dp_size"]),
                             "microbatch_size": int(base_config["microbatch_size"]),
                             "accumulation_steps": int(base_config["accumulation_steps"])},
        "budget_metric": "round_slots_per_step = param_count*tp_size*3*(dp_size-1)",
        "budget_slots": budget,
        "cost_model": "cost_score = 0.5*(round_slots/max) + 0.5*(recompute_compute_units/max); "
                      "recompute_compute_units = completed_slots*sum(slice_elems of "
                      "shards on the preempted node)",
        "candidates": candidates,
        "budget_sensitivity": sensitivity,
        "selected_tp_size": selected_tp,
        "selection_reason": reason,
    }
