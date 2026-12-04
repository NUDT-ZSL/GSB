"""Fixed-seed generator for the mountain-rescue UDP recovery task.

Given a config (seed, loss rate, reorder depth, duplicate rate, window and
timing parameters) it deterministically produces three artefacts:

1. ``send_records.jsonl`` - terminal transmission log. One row per sequence
   number, allocated monotonically in send order, with payload bytes and the
   send timestamp (virtual milliseconds).
2. ``network_events.jsonl`` - the receiver-side arrival trace (network event
   truth). Rows are ordered by arrival time and carry the actual arrival
   timestamp. Packets dropped by the channel have no arrival row; reordered
   packets arrive later than their sequence position suggests; a subset of
   arrived packets gets an extra duplicate copy.
3. ``truth_summary.json`` - the injected ground truth (lost / duplicate seq
   sets, per-seq arrival counts, reorder metrics and file hashes). The
   independent reference reassembler does *not* read this file; it recomputes
   expectations from the records and injection config.

Everything is deterministic for a fixed seed and uses only the stdlib.
"""
from __future__ import annotations

import random
from pathlib import Path
from typing import Any

from . import TRACE_VERSION
from .config import file_sha256, write_json, write_jsonl

MESSAGE_TYPES = ("POSITION", "STATUS_OK", "SOS", "BATTERY", "WAYPOINT")


def _payload_bytes(seed: int, seq: int, index: int) -> bytes:
    """Build a deterministic, self-describing payload for one datagram."""
    rng = random.Random(f"rescue-payload|{seed}|{seq}")
    body = bytearray()
    body.extend(b"RSC1")                       # magic
    body.append(0x01)                          # payload format version
    body.extend(seq.to_bytes(4, "big"))
    body.extend(index.to_bytes(2, "big"))
    latitude = 28.0 + rng.random() * 4.0
    longitude = 112.0 + rng.random() * 4.0
    body.extend(f"{latitude:.6f},{longitude:.6f}".encode("ascii"))
    body.append(0x7C)                          # '|'
    body.extend(rng.choice(MESSAGE_TYPES).encode("ascii"))
    body.append(0x7C)
    body.extend(bytes(rng.randrange(256) for _ in range(12)))
    return bytes(body)


def generate_dataset(
    cfg: dict[str, Any],
    send_log_path: str | Path,
    events_path: str | Path,
    truth_path: str | Path | None = None,
) -> dict[str, Any]:
    """Generate the trace files described above and return the truth summary."""
    seed = int(cfg["seed"])
    num_packets = int(cfg["num_packets"])
    start_seq = int(cfg["start_seq"])
    send_interval = int(cfg.get("send_interval_ms", 40))
    base_delay = int(cfg.get("base_delay_ms", 12))
    jitter_max = int(cfg.get("jitter_ms", 8))
    loss_rate = float(cfg.get("loss_rate", 0.0))
    reorder_depth = int(cfg.get("reorder_depth", 0))
    dup_rate = float(cfg.get("dup_rate", 0.0))
    dup_delay = int(cfg.get("dup_delay_ms", 70))
    session_id = str(cfg.get("session_id", f"RESCUE-{seed}"))

    # Independent deterministic RNG streams so parameter tweaks do not shift
    # unrelated draws.
    rng_loss = random.Random(seed ^ 0x1001)
    rng_reorder = random.Random(seed ^ 0x2002)
    rng_timing = random.Random(seed ^ 0x3003)
    rng_dup = random.Random(seed ^ 0x4004)

    send_records: list[dict[str, Any]] = []
    raw_events: list[dict[str, Any]] = []
    lost_seqs: list[int] = []
    duplicate_seqs: list[int] = []
    reorder_draws: list[dict[str, int]] = []
    generation_order = 0

    for index in range(num_packets):
        seq = start_seq + index
        send_ts = index * send_interval
        payload = _payload_bytes(seed, seq, index)
        payload_hex = payload.hex()

        send_records.append(
            {
                "schema": TRACE_VERSION,
                "session_id": session_id,
                "seq": seq,
                "index": index,
                "payload_hex": payload_hex,
                "payload_len": len(payload),
                "send_ts_ms": send_ts,
                "message_family": "mountain-rescue-telemetry",
            }
        )

        if rng_loss.random() < loss_rate:
            lost_seqs.append(seq)
            continue

        depth_units = rng_reorder.randint(0, reorder_depth) if reorder_depth > 0 else 0
        jitter = rng_timing.randint(0, jitter_max) if jitter_max > 0 else 0
        arrival_ts = send_ts + base_delay + depth_units * send_interval + jitter
        reorder_draws.append(
            {"seq": seq, "index": index, "depth_units": depth_units,
             "arrival_ts_ms": arrival_ts}
        )

        raw_events.append(
            {
                "generation_order": generation_order,
                "seq": seq,
                "copy": 0,
                "kind": "data",
                "session_id": session_id,
                "send_ts_ms": send_ts,
                "arrival_ts_ms": arrival_ts,
                "delay_ms": arrival_ts - send_ts,
                "reorder_depth_units": depth_units,
                "payload_hex": payload_hex,
            }
        )
        generation_order += 1

        if rng_dup.random() < dup_rate:
            extra_jitter = rng_timing.randint(0, max(jitter_max, 1))
            dup_arrival = arrival_ts + dup_delay + extra_jitter
            raw_events.append(
                {
                    "generation_order": generation_order,
                    "seq": seq,
                    "copy": 1,
                    "kind": "duplicate",
                    "session_id": session_id,
                    "send_ts_ms": send_ts,
                    "arrival_ts_ms": dup_arrival,
                    "delay_ms": dup_arrival - send_ts,
                    "reorder_depth_units": depth_units,
                    "payload_hex": payload_hex,
                }
            )
            generation_order += 1
            duplicate_seqs.append(seq)

    # Arrival trace is ordered by (arrival time, generation order); assign the
    # stable event id / arrival index used by the receiver.
    raw_events.sort(key=lambda event: (event["arrival_ts_ms"], event["generation_order"]))
    events: list[dict[str, Any]] = []
    for event_id, event in enumerate(raw_events, start=1):
        event["event_id"] = event_id
        event["arrival_index"] = event_id - 1
        events.append(event)

    arrival_counts: dict[str, int] = {}
    for event in events:
        key = str(event["seq"])
        arrival_counts[key] = arrival_counts.get(key, 0) + 1

    # Observable reorder metric on original copies: how many later-sequence
    # packets overtook each delayed packet (max rank displacement).
    originals = [event for event in events if event["copy"] == 0]
    max_overtake = 0
    for arrival_rank, event in enumerate(originals):
        seq_index = int(event["seq"]) - start_seq
        max_overtake = max(max_overtake, arrival_rank - seq_index)

    write_jsonl(send_log_path, send_records)
    write_jsonl(events_path, events)

    truth = {
        "schema": "rescue-truth/v1",
        "session_id": session_id,
        "seed": seed,
        "injection": {
            "num_packets": num_packets,
            "start_seq": start_seq,
            "send_interval_ms": send_interval,
            "loss_rate": loss_rate,
            "reorder_depth": reorder_depth,
            "dup_rate": dup_rate,
            "dup_delay_ms": dup_delay,
            "window_w": int(cfg.get("window_w", 0)),
            "timeout_ms": int(cfg.get("timeout_ms", 0)),
            "max_timeouts": int(cfg.get("max_timeouts", 0)),
        },
        "num_send_records": len(send_records),
        "num_network_events": len(events),
        "lost_seqs": sorted(lost_seqs),
        "duplicate_seqs": sorted(duplicate_seqs),
        "arrival_count_by_seq": dict(sorted(arrival_counts.items(), key=lambda item: int(item[0]))),
        "max_reorder_overtake": max_overtake,
        "reorder_draws": sorted(reorder_draws, key=lambda row: row["seq"]),
        "send_log_sha256": file_sha256(send_log_path),
        "events_sha256": file_sha256(events_path),
    }
    if truth_path is not None:
        write_json(truth_path, truth)
    return truth


def load_truth(path: str | Path) -> dict[str, Any]:
    import json

    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)
