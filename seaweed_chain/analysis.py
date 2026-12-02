"""Version interval table, snapshot reference table and block refcounts.

NumPy is used for the numeric interval analysis: per-key sorted sequence
arrays, vectorized cutoff resolution via ``searchsorted``, interval end
calculation with ``diff`` and channel reading statistics.
"""

from __future__ import annotations

from bisect import bisect_right
from typing import Any

import numpy as np

from .model import canonical_fingerprint


def block_id_for_seq(seq: int) -> str:
    return f"blk-{seq:06d}"


def _entry(block: dict[str, Any]) -> dict[str, Any]:
    return {
        "block_id": block["block_id"],
        "seq": block["seq"],
        "value": block["value"],
        "sources": [block["block_id"]],
    }


def analyze_scenario(scenario: dict[str, Any], fingerprint: str | None = None) -> dict[str, Any]:
    """Build all read-model tables required by planning, merge and reading."""
    writes = scenario["writes"]
    events = scenario["snapshot_events"]
    write_count = len(writes)

    blocks: dict[str, dict[str, Any]] = {}
    writes_by_key: dict[str, list[dict[str, Any]]] = {}
    all_seqs: list[int] = []
    for write in writes:
        bid = block_id_for_seq(write["seq"])
        block = {
            "block_id": bid,
            "key": write["key"],
            "seq": int(write["seq"]),
            "value": int(write["value"]),
            "kind": "write",
            "status": "active",
            "sources": [bid],
        }
        blocks[bid] = block
        writes_by_key.setdefault(write["key"], []).append(block)
        all_seqs.append(block["seq"])

    # ---- NumPy numeric interval analysis per channel ---------------------
    interval_rows: list[dict[str, Any]] = []
    channel_stats: dict[str, Any] = {}
    key_seq_arrays: dict[str, np.ndarray] = {}
    key_value_arrays: dict[str, np.ndarray] = {}
    for key, key_blocks in writes_by_key.items():
        key_blocks.sort(key=lambda item: item["seq"])
        seqs = np.asarray([b["seq"] for b in key_blocks], dtype=np.int64)
        values = np.asarray([b["value"] for b in key_blocks], dtype=np.int64)
        key_seq_arrays[key] = seqs
        key_value_arrays[key] = values
        # Version interval: a write block is the effective value from its own
        # sequence until the next write to the same key minus one.
        ends = np.empty_like(seqs)
        ends[:-1] = seqs[1:] - 1
        ends[-1] = write_count
        for block, start, end in zip(key_blocks, seqs, ends):
            interval_rows.append(
                {
                    "key": key,
                    "block_id": block["block_id"],
                    "start_seq": int(start),
                    "end_seq": int(end),
                    "value": int(block["value"]),
                    "interval_length": int(end - start + 1),
                }
            )
        channel_stats[key] = {
            "channel_name": scenario.get("channel_names", {}).get(key, key),
            "write_count": int(seqs.size),
            "value_min": int(values.min()),
            "value_max": int(values.max()),
            "value_mean": round(float(values.mean()), 2),
            "value_std": round(float(values.std(ddof=0)), 2),
            "interval_total_span": int(seqs[-1] - seqs[0] + 1),
            "mean_interval_length": round(float(np.diff(seqs).mean()) if seqs.size > 1 else 0.0, 2),
        }

    # ---- Snapshot chain metadata (create events define chain versions) ----
    creates: list[dict[str, Any]] = []
    deletes: list[dict[str, Any]] = []
    for event_index, event in enumerate(events):
        if event["kind"] == "create":
            creates.append(
                {
                    "version": int(event["version"]),
                    "time": int(event["time"]),
                    "cutoff": int(event["time"]),
                    "event_index": event_index,
                    "reason": event.get("reason", "scheduled"),
                }
            )
        else:
            deletes.append(
                {
                    "version": int(event["version"]),
                    "time": int(event["time"]),
                    "event_index": event_index,
                }
            )
    creates.sort(key=lambda item: item["version"])
    deleted_versions = {item["version"] for item in deletes}
    live_versions = [item["version"] for item in creates if item["version"] not in deleted_versions]
    cutoff_by_version: dict[int, int] = {item["version"]: item["cutoff"] for item in creates}
    create_by_version = {item["version"]: item for item in creates}
    max_version = max(item["version"] for item in creates)

    cutoffs = np.asarray([item["cutoff"] for item in creates], dtype=np.int64)

    # ---- Snapshot reference table: effective block per (version, key) -----
    snapshot_refs: dict[int, dict[str, str]] = {item["version"]: {} for item in creates}
    snapshot_ref_rows: list[dict[str, Any]] = []
    for key, seqs in key_seq_arrays.items():
        values = key_value_arrays[key]
        # searchsorted(side='right')-1 => last write with seq <= cutoff.
        indices = np.searchsorted(seqs, cutoffs, side="right") - 1
        for create, index in zip(creates, indices):
            if int(index) < 0:
                continue
            block = writes_by_key[key][int(index)]
            bid = block["block_id"]
            snapshot_refs[create["version"]][key] = bid
            snapshot_ref_rows.append(
                {
                    "version": create["version"],
                    "cutoff": create["cutoff"],
                    "key": key,
                    "block_id": bid,
                    "value": int(values[int(index)]),
                    "snapshot_alive": create["version"] not in deleted_versions,
                }
            )

    # ---- Latest reader anchor: newest block per key at log end ------------
    latest_bid: dict[str, str] = {}
    for key, key_blocks in writes_by_key.items():
        latest_bid[key] = key_blocks[-1]["block_id"]

    # ---- Per-block reference counting -------------------------------------
    live_versions_by_block: dict[str, list[int]] = {bid: [] for bid in blocks}
    deleted_versions_by_block: dict[str, list[int]] = {bid: [] for bid in blocks}
    for row in snapshot_ref_rows:
        bid = row["block_id"]
        if row["snapshot_alive"]:
            live_versions_by_block[bid].append(row["version"])
        else:
            deleted_versions_by_block[bid].append(row["version"])

    refcounts: dict[str, dict[str, Any]] = {}
    for bid, block in blocks.items():
        live_refs = len(live_versions_by_block[bid])
        deleted_refs = len(deleted_versions_by_block[bid])
        latest_ref = 1 if latest_bid.get(block["key"]) == bid else 0
        maintained_refcount = live_refs + latest_ref
        if maintained_refcount > 0:
            classification = "live_pinned"
        elif deleted_refs > 0:
            classification = "deleted_exclusive"
        else:
            classification = "unreferenced"
        refcounts[bid] = {
            "block_id": bid,
            "key": block["key"],
            "seq": block["seq"],
            "value": block["value"],
            "live_refs": live_refs,
            "deleted_refs": deleted_refs,
            "latest_ref": latest_ref,
            "refcount": maintained_refcount,
            "total_snapshot_refs": live_refs + deleted_refs,
            "live_versions": sorted(live_versions_by_block[bid]),
            "deleted_versions": sorted(deleted_versions_by_block[bid]),
            "classification": classification,
        }

    reclaim_items = [
        dict(row)
        for row in sorted(refcounts.values(), key=lambda item: (item["seq"], item["block_id"]))
        if row["refcount"] == 0
    ]
    for item in reclaim_items:
        if item["classification"] == "deleted_exclusive":
            item["reclaim_reason"] = "引用计数为零且无存活快照引用（仅被已删除快照独占引用）"
            item["reclaim_subreason"] = "deleted_snapshot_exclusive"
        else:
            item["reclaim_reason"] = "引用计数为零且无存活快照引用（版本区间已被后续写入覆盖且无快照固定）"
            item["reclaim_subreason"] = "unreferenced_version"

    # ---- Initial physical chain: one sparse segment layer per snapshot ----
    # Layer L_v covers writes with seq in (prev_cutoff, cutoff_v].  The layer
    # index keeps only the newest block per key inside its segment (segment
    # tail); read descent newest->oldest then reproduces point-in-time views.
    ordered_cutoffs = [item["cutoff"] for item in creates]
    initial_nodes: list[dict[str, Any]] = []
    previous_boundary = 0
    for create, cutoff in zip(creates, ordered_cutoffs):
        lo = previous_boundary
        hi = cutoff
        entries: dict[str, dict[str, Any]] = {}
        start_pos = bisect_right(all_seqs, lo)
        end_pos = bisect_right(all_seqs, hi)
        for block in [blocks[block_id_for_seq(seq)] for seq in all_seqs[start_pos:end_pos]]:
            entries[block["key"]] = _entry(block)
        initial_nodes.append(
            {
                "node_id": f"L{create['version']}",
                "kind": "snapshot",
                "version": create["version"],
                "versions": [create["version"]],
                "lo": lo,
                "hi": hi,
                "entries": entries,
                "status": "active",
            }
        )
        previous_boundary = hi

    head_lo = ordered_cutoffs[-1] if ordered_cutoffs else 0
    head_entries: dict[str, dict[str, Any]] = {}
    head_start = bisect_right(all_seqs, head_lo)
    for seq in all_seqs[head_start:]:
        block = blocks[block_id_for_seq(seq)]
        head_entries[block["key"]] = _entry(block)
    head_node = {
        "node_id": "LATEST-HEAD",
        "kind": "head",
        "version": None,
        "versions": [],
        "lo": head_lo,
        "hi": write_count,
        "entries": head_entries,
        "status": "active",
    }

    effective_values: dict[str, dict[str, int | None]] = {}
    all_keys = sorted(writes_by_key.keys())
    for create in creates:
        version = create["version"]
        effective_values[str(version)] = {
            key: blocks[snapshot_refs[version][key]]["value"]
            if key in snapshot_refs[version]
            else None
            for key in all_keys
        }

    fingerprint = fingerprint or canonical_fingerprint(scenario)
    return {
        "fingerprint": fingerprint,
        "seed": scenario.get("seed"),
        "format": scenario.get("format"),
        "channels": scenario.get("channels", all_keys),
        "channel_names": scenario.get("channel_names", {}),
        "writes": writes,
        "events": events,
        "write_count": write_count,
        "all_keys": all_keys,
        "blocks": blocks,
        "interval_rows": interval_rows,
        "channel_stats": channel_stats,
        "creates": creates,
        "deletes": deletes,
        "create_versions": [item["version"] for item in creates],
        "live_versions": live_versions,
        "deleted_versions": sorted(deleted_versions),
        "max_version": max_version,
        "cutoff_by_version": cutoff_by_version,
        "create_by_version": create_by_version,
        "snapshot_refs": snapshot_refs,
        "snapshot_ref_rows": snapshot_ref_rows,
        "latest_bid": latest_bid,
        "refcounts": refcounts,
        "reclaim_items": reclaim_items,
        "initial_nodes": initial_nodes,
        "head_node": head_node,
        "effective_values": effective_values,
        "focus": scenario.get("focus"),
    }
