"""Requirement 1: parameter tensor sharding with strict config validation.

A shard is identified by ``(param_name, tp_rank, dp_rank)`` and owns a
half-open slice ``[axis_start, axis_end)`` of the parameter's tensor-parallel
axis. Every shard record carries its owner node, slice bounds and element
counts.

Configuration defects are reported with stable business codes and the exact
offending shard(s); the kernel never builds a mapping from an invalid config.
"""

from __future__ import annotations

import copy
from typing import Any

from .util import BizCode, ShardConfigError


def shard_id(param_name: str, tp_rank: int, dp_rank: int) -> str:
    return f"{param_name}.tp{tp_rank}.dp{dp_rank}"


def slice_label(param_name: str, tp_rank: Any) -> str:
    """Label for a TP-axis slice configuration record (before DP replication)."""
    return f"{param_name}.tp{tp_rank if _is_int(tp_rank) else '?'}"


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _offender(code: str, shard: str | None = None, **detail: Any) -> dict[str, Any]:
    row: dict[str, Any] = {"code": code}
    if shard is not None:
        row["shard_id"] = shard
    row.update(detail)
    return row


def validate_shard_config(
    config: dict[str, Any],
    params_doc: dict[str, Any],
    nodes_doc: dict[str, Any],
    *,
    raise_on_error: bool = True,
) -> list[dict[str, Any]]:
    """Validate the shard configuration. Returns the offender list.

    When ``raise_on_error`` is true (default) the first validation pass raises
    :class:`ShardConfigError` carrying every detected offender.
    """
    params = {p["param_name"]: p for p in params_doc["parameters"]}
    nodes = {n["node_id"]: n for n in nodes_doc["nodes"]}
    dp_size = int(config.get("dp_size", 0))
    tp_size = int(config.get("tp_size", 0))
    slices_by_param: dict[str, list[dict[str, Any]]] = config.get("slices", {})
    axis_by_param = config.get("tp_axis_by_param", {})

    offenders: list[dict[str, Any]] = []

    if dp_size <= 0 or tp_size <= 0:
        offenders.append(_offender(
            BizCode.E_TP_SIZE_MISMATCH,
            config_id=config.get("config_id"),
            detail=f"dp_size={dp_size}, tp_size={tp_size} must be positive",
        ))

    # --- slice geometry -----------------------------------------------------
    for param_name, slices in slices_by_param.items():
        param = params.get(param_name)
        if param is None:
            offenders.append(_offender(
                BizCode.E_UNKNOWN_PARAM,
                param_name=param_name,
                detail="slice config references a parameter absent from the manifest",
            ))
            continue

        shape = list(param["shape"])
        axis = int(axis_by_param.get(param_name, param["tp_axis"]))
        axis_len = shape[axis]

        if not isinstance(slices, list) or not slices:
            offenders.append(_offender(
                BizCode.E_INDEX_NOT_CLOSED,
                f"{param_name}.tp?",
                param_name=param_name, axis=axis, shape=shape,
                detail="missing or empty slice list",
            ))
            continue

        normalized: list[dict[str, Any]] = []
        ranks: list[int] = []
        for raw in slices:
            rank = raw.get("tp_rank")
            start = raw.get("axis_start")
            end = raw.get("axis_end")
            label = slice_label(param_name, rank)
            ranks.append(rank if _is_int(rank) else -1)

            if not (_is_int(start) and _is_int(end)):
                offenders.append(_offender(
                    BizCode.E_SLICE_EMPTY, label,
                    param_name=param_name, tp_rank=rank,
                    detail=f"axis_start/axis_end must be integers, got {start!r}/{end!r}",
                ))
                continue

            if start < 0 or end > axis_len:
                offenders.append(_offender(
                    BizCode.E_RANGE_OOB, label,
                    param_name=param_name, tp_rank=rank, axis=axis,
                    param_shape=shape, axis_len=axis_len,
                    axis_start=start, axis_end=end,
                    exceeded_by=max(0, end - axis_len) + max(0, -start),
                    detail=f"slice [{start},{end}) exceeds axis {axis} length {axis_len}",
                ))

            if start >= end:
                offenders.append(_offender(
                    BizCode.E_SLICE_EMPTY, label,
                    param_name=param_name, tp_rank=rank,
                    axis_start=start, axis_end=end,
                    detail=f"empty or inverted slice [{start},{end})",
                ))

            normalized.append({"tp_rank": rank, "axis_start": start, "axis_end": end})

        if sorted(r for r in ranks if _is_int(r)) != list(range(tp_size)):
            offenders.append(_offender(
                BizCode.E_TP_SIZE_MISMATCH,
                f"{param_name}.tp-ranks",
                param_name=param_name, declared_tp_size=tp_size,
                observed_tp_ranks=sorted(ranks),
                detail=f"tp ranks must be exactly 0..{tp_size - 1}",
            ))

        ordered = sorted(normalized, key=lambda s: s["axis_start"])
        cursor = 0
        for slice_rec in ordered:
            start = slice_rec["axis_start"]
            end = slice_rec["axis_end"]
            label = shard_id(param_name, slice_rec["tp_rank"], -1)
            if start > cursor:
                code = BizCode.E_INDEX_NOT_CLOSED if start < end else BizCode.E_INDEX_NOT_CLOSED
                offenders.append(_offender(
                    code, label,
                    param_name=param_name, tp_rank=slice_rec["tp_rank"], axis=axis,
                    axis_len=axis_len, cursor=cursor, axis_start=start, axis_end=end,
                    gap=cursor - start,
                    detail=f"index gap/non-closure: previous coverage ends at {cursor}, "
                           f"shard starts at {start}",
                ))
            elif start < cursor:
                offenders.append(_offender(
                    BizCode.E_SLICE_OVERLAP, label,
                    param_name=param_name, tp_rank=slice_rec["tp_rank"], axis=axis,
                    cursor=cursor, axis_start=start, axis_end=end,
                    overlap=cursor - start,
                    detail=f"slice overlaps already-covered range ending at {cursor}",
                ))
            cursor = max(cursor, end)

        if cursor != axis_len:
            last = ordered[-1] if ordered else {}
            offenders.append(_offender(
                BizCode.E_INDEX_NOT_CLOSED,
                slice_label(param_name, last.get("tp_rank")),
                param_name=param_name, axis=axis, axis_len=axis_len,
                covered_end=cursor,
                axis_start=last.get("axis_start"), axis_end=last.get("axis_end"),
                missing_tail=axis_len - cursor,
                detail=f"slices close at {cursor} but parameter axis {axis} has "
                       f"length {axis_len}; indices do not close",
            ))

    # Every manifest parameter must be sharded.
    for param_name in params:
        if param_name not in slices_by_param:
            offenders.append(_offender(
                BizCode.E_INDEX_NOT_CLOSED,
                f"{param_name}.tp?",
                param_name=param_name,
                detail="parameter manifest entry has no slice configuration",
            ))

    # --- placement ----------------------------------------------------------
    placement = config.get("placement")
    if isinstance(placement, list) and placement:
        seen: set[tuple[int, int]] = set()
        for entry in placement:
            tp_rank = entry.get("tp_rank")
            dp_rank = entry.get("dp_rank")
            node_id = entry.get("node_id")
            slot_label = f"slot={entry.get('slot', '?')} tp={tp_rank} dp={dp_rank}"
            if not (_is_int(tp_rank) and _is_int(dp_rank)):
                offenders.append(_offender(
                    BizCode.E_PLACEMENT_MISSING, None,
                    placement=entry, detail="placement requires integer tp/dp ranks",
                ))
                continue
            key = (tp_rank, dp_rank)
            if key in seen:
                offenders.append(_offender(
                    BizCode.E_PLACEMENT_DUPLICATE,
                    f"tp{tp_rank}.dp{dp_rank}",
                    placement=entry,
                    detail=f"rank pair {key} has more than one placement",
                ))
            seen.add(key)
            if tp_rank >= tp_size or dp_rank >= dp_size or tp_rank < 0 or dp_rank < 0:
                offenders.append(_offender(
                    BizCode.E_PLACEMENT_MISSING,
                    f"tp{tp_rank}.dp{dp_rank}",
                    placement=entry, declared_tp_size=tp_size, declared_dp_size=dp_size,
                    detail="placement rank outside declared TP/DP dimensions",
                ))
            if node_id not in nodes:
                offenders.append(_offender(
                    BizCode.E_PLACEMENT_NODE_UNKNOWN,
                    f"tp{tp_rank}.dp{dp_rank}",
                    node_id=node_id, placement=entry,
                    available_nodes=sorted(nodes),
                    detail=f"placement references node {node_id!r} absent from ledger",
                ))

        expected = {(t, d) for t in range(tp_size) for d in range(dp_size)}
        missing = sorted(expected - seen)
        for tp_rank, dp_rank in missing:
            offenders.append(_offender(
                BizCode.E_PLACEMENT_MISSING,
                f"tp{tp_rank}.dp{dp_rank}",
                tp_rank=tp_rank, dp_rank=dp_rank,
                detail="no placement entry for this TP/DP rank pair",
            ))
    elif config.get("placement_strategy") == "round_robin":
        node_ids = config.get("placement_node_ids") or [
            n["node_id"] for n in nodes_doc["nodes"] if n["role"] == "worker"
        ]
        unknown = [nid for nid in node_ids if nid not in nodes]
        for node_id in unknown:
            offenders.append(_offender(
                BizCode.E_PLACEMENT_NODE_UNKNOWN, node_id=node_id,
                detail="round-robin placement references unknown node",
            ))
    else:
        offenders.append(_offender(
            BizCode.E_PLACEMENT_MISSING, None,
            detail="config needs explicit placement list or round_robin strategy",
        ))

    if offenders and raise_on_error:
        primary = offenders[0]
        raise ShardConfigError(
            primary["code"],
            f"shard configuration rejected with {len(offenders)} issue(s); "
            f"first: {primary.get('detail', primary['code'])}",
            offenders=offenders,
        )
    return offenders


def resolve_placement(
    config: dict[str, Any], nodes_doc: dict[str, Any]
) -> list[dict[str, Any]]:
    """Return the concrete rank-slot placement table for a config."""
    nodes = {n["node_id"]: n for n in nodes_doc["nodes"]}
    tp_size = int(config["tp_size"])
    dp_size = int(config["dp_size"])
    placement: list[dict[str, Any]] = []

    explicit = config.get("placement")
    if isinstance(explicit, list) and explicit:
        for entry in explicit:
            node_id = entry["node_id"]
            placement.append({
                "slot": entry.get("slot", len(placement)),
                "tp_rank": int(entry["tp_rank"]),
                "dp_rank": int(entry["dp_rank"]),
                "node_id": node_id,
                "node_role": nodes[node_id]["role"],
                "node_status": nodes[node_id]["status"],
            })
        return placement

    node_ids = config.get("placement_node_ids") or [
        n["node_id"] for n in nodes_doc["nodes"] if n["role"] == "worker"
    ]
    for slot in range(tp_size * dp_size):
        tp_rank = slot % tp_size
        dp_rank = slot // tp_size
        node_id = node_ids[slot % len(node_ids)]
        placement.append({
            "slot": slot,
            "tp_rank": tp_rank,
            "dp_rank": dp_rank,
            "node_id": node_id,
            "node_role": nodes[node_id]["role"],
            "node_status": nodes[node_id]["status"],
        })
    return placement


def build_shard_mapping(
    config: dict[str, Any],
    params_doc: dict[str, Any],
    nodes_doc: dict[str, Any],
    *,
    validate: bool = True,
) -> dict[str, Any]:
    """Build the full shard mapping; call only on a validated config."""
    if validate:
        validate_shard_config(config, params_doc, nodes_doc)

    params = {p["param_name"]: p for p in params_doc["parameters"]}
    nodes = {n["node_id"]: n for n in nodes_doc["nodes"]}
    placement = resolve_placement(config, nodes_doc)
    placement_by_pair = {(p["tp_rank"], p["dp_rank"]): p for p in placement}

    shards: list[dict[str, Any]] = []
    for param in params_doc["parameters"]:
        name = param["param_name"]
        shape = list(param["shape"])
        axis = int(config.get("tp_axis_by_param", {}).get(name, param["tp_axis"]))
        axis_len = shape[axis]
        total_elems = int(param["total_elems"])
        for slice_rec in config["slices"][name]:
            tp_rank = int(slice_rec["tp_rank"])
            start = int(slice_rec["axis_start"])
            end = int(slice_rec["axis_end"])
            for dp_rank in range(int(config["dp_size"])):
                place = placement_by_pair[(tp_rank, dp_rank)]
                node = nodes[place["node_id"]]
                axis_len_slice = end - start
                slice_elems = (total_elems // axis_len) * axis_len_slice
                sid = shard_id(name, tp_rank, dp_rank)
                shards.append({
                    "shard_id": sid,
                    "param_name": name,
                    "param_shape": shape,
                    "tp_axis": axis,
                    "tp_rank": tp_rank,
                    "dp_rank": dp_rank,
                    "axis_start": start,
                    "axis_end": end,
                    "axis_length": axis_len_slice,
                    "axis_total": axis_len,
                    "total_elems": total_elems,
                    "slice_elems": slice_elems,
                    "owner_node": place["node_id"],
                    "node_role": node["role"],
                    "node_status": node["status"],
                    "placement_slot": place["slot"],
                    "state_components": ["parameter", "optimizer_momentum",
                                         "optimizer_variance", "comm_group_members"],
                })

    shards.sort(key=lambda s: (s["param_name"], s["tp_rank"], s["dp_rank"]))
    return {
        "schema": "ropeway.shard_mapping.v1",
        "config_id": config.get("config_id"),
        "seed": config.get("seed"),
        "dp_size": int(config["dp_size"]),
        "tp_size": int(config["tp_size"]),
        "microbatch_size": int(config["microbatch_size"]),
        "accumulation_steps": int(config["accumulation_steps"]),
        "comm_round_budget_slots": int(config["comm_round_budget_slots"]),
        "placement": placement,
        "shard_count": len(shards),
        "shards": shards,
    }


def shards_for_dp(mapping: dict[str, Any], dp_rank: int) -> list[dict[str, Any]]:
    return [s for s in mapping["shards"] if s["dp_rank"] == dp_rank]


def shards_for_node(mapping: dict[str, Any], node_id: str) -> list[dict[str, Any]]:
    return [s for s in mapping["shards"] if s["owner_node"] == node_id]


def clone_mapping(mapping: dict[str, Any]) -> dict[str, Any]:
    return copy.deepcopy(mapping)


def apply_replacement_ledger(
    mapping: dict[str, Any], recovery_nodes_doc: dict[str, Any]
) -> dict[str, Any]:
    """Return a mapping copy with reclaimed nodes replaced per the ledger."""
    updated = clone_mapping(mapping)
    replacements = recovery_nodes_doc.get("replacements", {})
    node_by_id = {n["node_id"]: n for n in recovery_nodes_doc["nodes"]}
    for shard in updated["shards"]:
        owner = shard["owner_node"]
        new_owner = replacements.get(owner) or node_by_id.get(owner, {}).get(
            "replacement_node_id")
        if new_owner and node_by_id.get(owner, {}).get("status") == "reclaimed":
            shard["previous_owner_node"] = owner
            shard["owner_node"] = new_owner
            shard["node_role"] = node_by_id[new_owner]["role"]
            shard["node_status"] = node_by_id[new_owner]["status"]
    for slot in updated["placement"]:
        owner = slot["node_id"]
        new_owner = replacements.get(owner)
        if new_owner and node_by_id.get(owner, {}).get("status") == "reclaimed":
            slot["previous_node_id"] = owner
            slot["node_id"] = new_owner
            slot["node_role"] = node_by_id[new_owner]["role"]
            slot["node_status"] = node_by_id[new_owner]["status"]
    updated["config_id"] = f"{mapping['config_id']}#recovery"
    return updated
