"""Fixed-seed input generator.

Produces, under an output directory:

* ``params.json``            - ropeway vision model parameter manifest.
* ``nodes.json``             - initial node ledger (workers + spare + archive).
* ``nodes_recovery.json``    - ledger after the scripted reclaimments.
* ``shard_config.json``      - chosen TP/DP shard configuration (valid).
* ``shard_config_invalid.json`` - configuration that must be rejected.
* ``terminal_event_stream.json`` - full terminal event stream with arrival
                                  metadata and report channel.
* ``backfill_fragments.json``    - cached offline fragments uploaded in batches.
* ``preemption_sequence.json``   - deterministic preemption event sequence.
* ``seed_manifest.json``     - seed + sha256 of every generated file.

Every stochastic choice comes from a RNG seeded by the master seed plus a
stream label, so the same seed always yields identical bytes.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .util import (
    DEFAULT_SEED,
    data_hash,
    det_rng,
    dump_json,
    ensure_dir,
    load_json,
    sha256_file,
)

TERMINALS = ["T01", "T02", "T03", "T04", "T05", "T06"]

# (param name, shape, tensor-parallel axis)
PARAM_SPECS: list[tuple[str, list[int], int]] = [
    ("vision.stem.conv.weight", [16, 3, 3, 3], 0),
    ("vision.block1.attn.qkv.weight", [32, 16], 0),
    ("vision.block2.proj.weight", [32, 32], 0),
    ("temporal.gru.weight_ih", [24, 8], 1),
    ("head.cls.weight", [2, 16], 1),
]

DP_SIZE = 3
TP_SIZE = 2
MICROBATCH_SIZE = 4
ACCUMULATION_STEPS = 4
COMM_ROUND_BUDGET_SLOTS = 80

N_EVENTS = 144
EVENT_STEP_SEC = 7
BASE_TS = int(
    datetime(2026, 12, 8, 8, 0, 0, tzinfo=timezone(timedelta(hours=8))).timestamp()
)

# Explicit rank-slot -> node placement. Slot linear index is dp_rank*TP + tp.
# node-w03 therefore hosts (tp=0, dp=1): the migration target in the cases.
PLACEMENT_PAIRS: list[tuple[int, int]] = [
    (0, 0),  # slot 0 -> node-w01
    (1, 0),  # slot 1 -> node-w02
    (0, 1),  # slot 2 -> node-w03
    (1, 1),  # slot 3 -> node-w04
    (0, 2),  # slot 4 -> node-w05
    (1, 2),  # slot 5 -> node-w06
]
PLACEMENT_NODES = [f"node-w{i:02d}" for i in range(1, 7)]

# Canonical chronological index ranges (half-open) that are cached offline and
# uploaded as backfill fragments. BF-CROSS deliberately straddles canonical
# sample index 48, i.e. the step-0 / step-1 boundary (48 = K*D*M).
FRAGMENT_SPECS: list[dict[str, Any]] = [
    {"fragment_id": "BF-OLD-A", "terminal_id": "T02", "start": 6, "end": 20,
     "upload_after_index": 66, "reason": "weak_coverage_cache"},
    {"fragment_id": "BF-CROSS", "terminal_id": "T05", "start": 42, "end": 60,
     "upload_after_index": 96, "reason": "weak_coverage_cache"},
    {"fragment_id": "BF-OLD-B", "terminal_id": "T04", "start": 70, "end": 82,
     "upload_after_index": 110, "reason": "weak_coverage_cache"},
    {"fragment_id": "BF-OLD-C", "terminal_id": "T01", "start": 90, "end": 100,
     "upload_after_index": 124, "reason": "weak_coverage_cache"},
]

ANOMALY_TYPES = [
    "rope_speed_abnormal",
    "cable_tension_warning",
    "station_crowd_overload",
    "passenger_behavior_risk",
    "weather_visibility_low",
]


def _iso(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=timezone(timedelta(hours=8))).strftime(
        "%Y-%m-%dT%H:%M:%S+08:00"
    )


def build_params() -> list[dict[str, Any]]:
    params: list[dict[str, Any]] = []
    for name, shape, axis in PARAM_SPECS:
        total = 1
        for dim in shape:
            total *= dim
        params.append({
            "param_name": name,
            "shape": list(shape),
            "tp_axis": axis,
            "total_elems": total,
            "dtype": "float32",
            "requires_optimizer_state": ["momentum", "variance"],
        })
    return params


def build_nodes() -> dict[str, Any]:
    nodes: list[dict[str, Any]] = []
    specs = [
        ("node-w01", "worker", "RACK-A", "active", 24),
        ("node-w02", "worker", "RACK-A", "active", 24),
        ("node-w03", "worker", "RACK-B", "active", 24),
        ("node-w04", "worker", "RACK-B", "active", 24),
        ("node-w05", "worker", "RACK-C", "active", 24),
        ("node-w06", "worker", "RACK-C", "active", 24),
        ("node-spare-01", "spare", "RACK-D", "standby", 24),
        ("node-spare-02", "spare", "RACK-D", "standby", 24),
        ("node-archive-01", "archive", "RACK-E", "active", 512),
    ]
    for node_id, role, rack, status, mem in specs:
        nodes.append({
            "node_id": node_id,
            "role": role,
            "rack": rack,
            "status": status,
            "accelerator": "ropeway-vision-gpu",
            "accelerator_count": 1 if role != "archive" else 0,
            "memory_gb": mem,
        })
    return {
        "ledger_id": "node-ledger-initial",
        "description": "Ski resort ropeway training cluster node ledger",
        "nodes": nodes,
        "replacements": {},
    }


def build_nodes_recovery() -> dict[str, Any]:
    ledger = build_nodes()
    ledger["ledger_id"] = "node-ledger-after-preemption"
    ledger["description"] = "Ledger after PRE-02/PRE-03 reclaimments with spares"
    by_id = {node["node_id"]: node for node in ledger["nodes"]}
    by_id["node-w03"].update({
        "status": "reclaimed",
        "reclaimed_by_preempt": "PRE-02",
        "replacement_node_id": "node-spare-01",
    })
    by_id["node-w05"].update({
        "status": "reclaimed",
        "reclaimed_by_preempt": "PRE-03",
        "replacement_node_id": "node-spare-02",
    })
    by_id["node-spare-01"].update({"status": "active", "role": "worker-replacement"})
    by_id["node-spare-02"].update({"status": "active", "role": "worker-replacement"})
    ledger["replacements"] = {
        "node-w03": "node-spare-01",
        "node-w05": "node-spare-02",
    }
    return ledger


def _slices_for_param(shape: list[int], axis: int, tp_size: int) -> list[dict[str, int]]:
    axis_len = shape[axis]
    assert axis_len % tp_size == 0, f"{shape} axis {axis} not divisible by {tp_size}"
    width = axis_len // tp_size
    return [
        {"tp_rank": rank, "axis_start": rank * width, "axis_end": (rank + 1) * width}
        for rank in range(tp_size)
    ]


def build_shard_config(seed: int, tp_size: int = TP_SIZE) -> dict[str, Any]:
    params = build_params()
    slices: dict[str, list[dict[str, int]]] = {}
    tp_axis: dict[str, int] = {}
    for param in params:
        name = param["param_name"]
        tp_axis[name] = param["tp_axis"]
        slices[name] = _slices_for_param(param["shape"], param["tp_axis"], tp_size)
    placement: list[dict[str, Any]] = []
    for slot, (tp_rank, dp_rank) in enumerate(PLACEMENT_PAIRS):
        if tp_rank >= tp_size:
            continue
        node_id = PLACEMENT_NODES[slot]
        placement.append({
            "slot": slot,
            "tp_rank": tp_rank,
            "dp_rank": dp_rank,
            "node_id": node_id,
        })
    return {
        "config_id": f"ropeway-shard-tp{tp_size}-dp{DP_SIZE}",
        "seed": seed,
        "dp_size": DP_SIZE,
        "tp_size": tp_size,
        "microbatch_size": MICROBATCH_SIZE,
        "accumulation_steps": ACCUMULATION_STEPS,
        "comm_round_budget_slots": COMM_ROUND_BUDGET_SLOTS,
        "optimizer": {"name": "adam", "lr": 0.01, "beta1": 0.9, "beta2": 0.999, "eps": 1e-8},
        "tp_axis_by_param": tp_axis,
        "slices": slices,
        "placement": placement,
    }


def build_invalid_config(seed: int) -> dict[str, Any]:
    """A config carrying two deliberate defects.

    1. ``vision.stem.conv.weight`` (axis len 16) is cut into 3 slices whose
       last end is 15 -> indices do not close (E_SHARD_INDEX_NOT_CLOSED)
       and the tp_size declared (2) disagrees with the 3 slice records.
    2. ``head.cls.weight`` slice ``tp=1`` declares [8, 24) on axis length
       16 -> out of bounds (E_SHARD_RANGE_OUT_OF_BOUNDS).
    """
    cfg = build_shard_config(seed, tp_size=2)
    cfg["config_id"] = "ropeway-shard-INVALID-fixture"
    cfg["tp_size"] = 3
    cfg["slices"]["vision.stem.conv.weight"] = [
        {"tp_rank": 0, "axis_start": 0, "axis_end": 5},
        {"tp_rank": 1, "axis_start": 5, "axis_end": 10},
        {"tp_rank": 2, "axis_start": 10, "axis_end": 15},
    ]
    cfg["slices"]["head.cls.weight"] = [
        {"tp_rank": 0, "axis_start": 0, "axis_end": 8},
        {"tp_rank": 1, "axis_start": 8, "axis_end": 24},
    ]
    cfg["placement"] = [
        {"slot": 0, "tp_rank": 0, "dp_rank": 0, "node_id": "node-w01"},
        {"slot": 1, "tp_rank": 1, "dp_rank": 0, "node_id": "node-w02"},
        {"slot": 2, "tp_rank": 0, "dp_rank": 1, "node_id": "node-w03"},
        {"slot": 3, "tp_rank": 1, "dp_rank": 1, "node_id": "node-w04"},
        {"slot": 4, "tp_rank": 0, "dp_rank": 2, "node_id": "node-w05"},
        {"slot": 5, "tp_rank": 1, "dp_rank": 2, "node_id": "node-w06"},
    ]
    return cfg


def build_events(seed: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Build the canonical chronological event list and fragment batches."""
    rng = det_rng(seed, "terminal-events")
    fragment_index: dict[int, dict[str, Any]] = {}
    for spec in FRAGMENT_SPECS:
        for idx in range(spec["start"], spec["end"]):
            fragment_index[idx] = spec

    events: list[dict[str, Any]] = []
    for i in range(N_EVENTS):
        event_ts = BASE_TS + i * EVENT_STEP_SEC
        frag = fragment_index.get(i)
        terminal_id = frag["terminal_id"] if frag else TERMINALS[i % len(TERMINALS)]
        is_anomaly = rng.random() < 0.18
        event_type = rng.choice(ANOMALY_TYPES) if is_anomaly else "normal"
        event = {
            "event_id": f"EV-{i + 1:04d}",
            "canonical_index": i,
            "terminal_id": terminal_id,
            "event_ts": event_ts,
            "event_time": _iso(event_ts),
            "event_type": event_type,
            "label": 1 if is_anomaly else 0,
            "frame_ref": f"FRAME-{i + 1:05d}",
            "confidence": round(rng.uniform(0.62, 0.99), 4),
            "report_channel": "backfill" if frag else "online",
            "fragment_id": frag["fragment_id"] if frag else None,
            "cached_on_terminal": bool(frag),
        }
        events.append(event)

    # Guarantee every cached fragment contains clearly identifiable anomalies.
    for spec in FRAGMENT_SPECS:
        for force_idx, offset in ((spec["start"] + 2, "rope_cable_anomaly"),
                                  (spec["end"] - 3, "station_crowd_overload")):
            event = events[force_idx]
            event["event_type"] = offset
            event["label"] = 1
            event["confidence"] = 0.97

    # Arrival metadata: online events arrive shortly after their event time in
    # canonical order (lag smaller than the event step so order is preserved).
    online_cursor = 0
    for event in events:
        if event["report_channel"] == "online":
            lag = rng.randint(1, 3)
            event["arrival_ts"] = event["event_ts"] + lag
            event["arrival_batch"] = f"ONLINE-BATCH-{online_cursor // 12 + 1:02d}"
            online_cursor += 1
        else:
            event["arrival_ts"] = None
            event["arrival_batch"] = event["fragment_id"]

    # Fragment batch uploads happen after the live stream has reached the
    # referenced canonical clock position; members arrive in cached order.
    fragments: list[dict[str, Any]] = []
    for spec in FRAGMENT_SPECS:
        upload_ts = BASE_TS + spec["upload_after_index"] * EVENT_STEP_SEC + 30
        member_ids: list[str] = []
        for k, idx in enumerate(range(spec["start"], spec["end"])):
            event = events[idx]
            event["arrival_ts"] = upload_ts + k
            event["arrival_within_fragment_seq"] = k
            member_ids.append(event["event_id"])
        fragments.append({
            "fragment_id": spec["fragment_id"],
            "terminal_id": spec["terminal_id"],
            "reason": spec["reason"],
            "cached_event_index_range": [spec["start"], spec["end"]],
            "upload_arrival_ts": upload_ts,
            "upload_arrival_time": _iso(upload_ts),
            "event_count": spec["end"] - spec["start"],
            "member_event_ids": member_ids,
        })

    # Global arrival sequence follows actual arrival timestamp then within-batch
    # order. This is the secondary sort key used by the reorder rule.
    arrival_order = sorted(
        events,
        key=lambda e: (e["arrival_ts"], e.get("arrival_within_fragment_seq", -1),
                       e["canonical_index"]),
    )
    for seq, event in enumerate(arrival_order, start=1):
        event["arrival_seq"] = seq

    return events, fragments


def build_preemptions() -> list[dict[str, Any]]:
    """Scripted preemption sequence whose coordinates hit the acceptance cases.

    Coordinate ``fire_at`` uses the canonical plan geometry:
    ``step_index`` is the open optimizer step (0-based, its predecessor has
    already committed) and ``completed_slots`` is how many of the K
    accumulation slots each DP replica finished inside that open step.
    """
    return [
        {
            "preempt_id": "PRE-01",
            "sequence": 1,
            "kind": "cluster_pause",
            "trigger": "periodic_recycle_window",
            "fire_at": {"step_index": 1, "completed_slots": 2},
            "target_node_id": None,
            "replacement_node_id": None,
            "description": "Cluster-wide recycle pause lands mid accumulation "
                           "(open step 1, 2 of 4 slots done per DP replica).",
        },
        {
            "preempt_id": "PRE-02",
            "sequence": 2,
            "kind": "node_reclaim",
            "trigger": "node_lease_expired",
            "fire_at": {"step_index": 1, "completed_slots": 2},
            "target_node_id": "node-w03",
            "replacement_node_id": "node-spare-01",
            "description": "node-w03 (TP=0, DP=1 rank slot) reclaimed mid "
                           "accumulation; its five parameter shards must migrate.",
        },
        {
            "preempt_id": "PRE-03",
            "sequence": 3,
            "kind": "node_reclaim",
            "trigger": "periodic_node_recycle",
            "fire_at": {"step_index": 2, "completed_slots": 2},
            "target_node_id": "node-w05",
            "replacement_node_id": "node-spare-02",
            "description": "node-w05 (TP=0, DP=2 rank slot) reclaimed during the "
                           "second open step after PRE-02 recovery completed.",
        },
    ]


def generate_all(out_dir: str | Path, seed: int = DEFAULT_SEED) -> dict[str, Any]:
    out = ensure_dir(out_dir)
    params = build_params()
    nodes = build_nodes()
    nodes_recovery = build_nodes_recovery()
    config = build_shard_config(seed)
    invalid_config = build_invalid_config(seed)
    events, fragments = build_events(seed)
    preemptions = build_preemptions()

    artifacts = {
        "params.json": {
            "schema": "ropeway.params.v1",
            "seed": seed,
            "model": "ropeway_vision_monitor",
            "param_count": len(params),
            "parameters": params,
        },
        "nodes.json": {
            "schema": "ropeway.node_ledger.v1",
            "seed": seed,
            **nodes,
        },
        "nodes_recovery.json": {
            "schema": "ropeway.node_ledger.v1",
            "seed": seed,
            **nodes_recovery,
        },
        "shard_config.json": {
            "schema": "ropeway.shard_config.v1",
            **config,
        },
        "shard_config_invalid.json": {
            "schema": "ropeway.shard_config.v1",
            **invalid_config,
        },
        "terminal_event_stream.json": {
            "schema": "ropeway.event_stream.v1",
            "seed": seed,
            "event_count": len(events),
            "events": events,
        },
        "backfill_fragments.json": {
            "schema": "ropeway.backfill_fragments.v1",
            "seed": seed,
            "fragment_count": len(fragments),
            "fragments": fragments,
        },
        "preemption_sequence.json": {
            "schema": "ropeway.preemption_sequence.v1",
            "seed": seed,
            "preemption_count": len(preemptions),
            "preemptions": preemptions,
        },
    }

    manifest_files: dict[str, Any] = {}
    for filename, payload in artifacts.items():
        path = dump_json(out / filename, payload)
        manifest_files[filename] = {
            "sha256": sha256_file(path),
            "bytes": (out / filename).stat().st_size,
            "content_hash": data_hash(payload),
        }

    manifest = {
        "schema": "ropeway.seed_manifest.v1",
        "seed": seed,
        "generator": "ropeway.generator",
        "n_events": N_EVENTS,
        "n_fragments": len(fragments),
        "n_preemptions": len(preemptions),
        "config_id": config["config_id"],
        "files": manifest_files,
    }
    dump_json(out / "seed_manifest.json", manifest)
    return manifest


def load_generated(gen_dir: str | Path) -> dict[str, Any]:
    """Load all generated inputs into a single dict for the kernel."""
    gen = Path(gen_dir)
    return {
        "manifest": load_json(gen / "seed_manifest.json"),
        "params_doc": load_json(gen / "params.json"),
        "nodes_doc": load_json(gen / "nodes.json"),
        "nodes_recovery_doc": load_json(gen / "nodes_recovery.json"),
        "config_doc": load_json(gen / "shard_config.json"),
        "invalid_config_doc": load_json(gen / "shard_config_invalid.json"),
        "events_doc": load_json(gen / "terminal_event_stream.json"),
        "fragments_doc": load_json(gen / "backfill_fragments.json"),
        "preemptions_doc": load_json(gen / "preemption_sequence.json"),
    }
