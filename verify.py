#!/usr/bin/env python3
"""Independent verifier for the consistent-hash simulator outputs.

This file deliberately does not import tile_ring.py.  It parses the inputs,
rebuilds each ring from scratch, recomputes every request assignment, and
checks incremental coverage, affinity statistics, the load ledger and output
file hashes.
"""

from __future__ import annotations

import argparse
import bisect
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


MIN_DIGEST = ""


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                records.append(json.loads(line))
    return records


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def digest_text(text: str, algorithm: str) -> str:
    return hashlib.new(algorithm, text.encode("utf-8")).hexdigest()


def close_number(left: Any, right: Any, tolerance: float = 1e-12) -> bool:
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return abs(float(left) - float(right)) <= tolerance
    return left == right


def parse_inputs(nodes_path: Path, requests_path: Path, events_path: Path) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    nodes_document = read_json(nodes_path)
    config_source = (
        nodes_document.get("config", {})
        if isinstance(nodes_document, dict)
        else {}
    )
    if not isinstance(config_source, dict):
        config_source = {}
    if isinstance(nodes_document, dict):
        config_source = {**nodes_document, **config_source}
    algorithm = config_source.get("hash_algorithm", config_source.get("hash", "sha256"))
    base = config_source.get(
        "virtual_nodes_per_weight",
        config_source.get("vnodes_per_weight", config_source.get("virtual_nodes_base", 64)),
    )
    if not isinstance(algorithm, str) or not isinstance(base, int) or isinstance(base, bool) or base <= 0:
        raise ValueError("invalid ring configuration")
    config = {"hash_algorithm": algorithm.lower(), "virtual_nodes_per_weight": base}

    if isinstance(nodes_document, list):
        raw_nodes = nodes_document
    else:
        raw_nodes = nodes_document["nodes"]
    nodes = []
    for raw in raw_nodes:
        nodes.append(
            {
                "node_id": raw.get("node_id", raw.get("id", raw.get("name"))),
                "region": raw.get("region", "default"),
                "weight": raw.get(
                    "weight",
                    raw.get("weighted_capacity", raw.get("capacity_units")),
                ),
            }
        )
    nodes.sort(key=lambda item: item["node_id"])
    for node in nodes:
        if (
            not isinstance(node["node_id"], str)
            or not node["node_id"]
            or isinstance(node["weight"], bool)
            or not isinstance(node["weight"], int)
            or node["weight"] <= 0
        ):
            raise ValueError("invalid node")

    requests_document = read_json(requests_path)
    raw_requests = (
        requests_document
        if isinstance(requests_document, list)
        else requests_document["requests"]
    )
    requests: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_requests):
        request_key = raw.get("request_key", raw.get("tile_key"))
        if request_key is None:
            tile = raw.get("tile", {})
            request_key = f"{tile.get('z', tile.get('zoom'))}/{tile.get('x')}/{tile.get('y')}"
        parts = str(request_key).split("/")
        parsed = [int(part) for part in parts] if len(parts) == 3 else [None, None, None]
        zoom = int(raw.get("z", raw.get("zoom", parsed[0])))
        x = int(raw.get("x", parsed[1]))
        y = int(raw.get("y", parsed[2]))
        bytes_value = raw.get("bytes_estimate", raw.get("bytes", raw.get("size_bytes")))
        if bytes_value is None:
            bytes_value = 16_384 + (
                int(digest_text(f"bytes:{request_key}", "sha256")[:12], 16) % 480_000
            )
        requests.append(
            {
                "request_index": index,
                "request_key": str(request_key),
                "z": zoom,
                "zoom": zoom,
                "x": x,
                "y": y,
                "region": raw.get("region", "unknown"),
                "bytes_estimate": int(bytes_value),
            }
        )

    events_document = read_json(events_path)
    raw_events = events_document if isinstance(events_document, list) else events_document["events"]
    events: list[dict[str, Any]] = []
    for raw in raw_events:
        raw_node = raw.get("node") if isinstance(raw.get("node"), dict) else {}
        raw_op = str(raw.get("op", raw.get("type", ""))).lower()
        op_aliases = {
            "weight": "weight_change",
            "reweight": "weight_change",
            "weight_change": "weight_change",
            "weight_update": "weight_change",
            "add": "add_node",
            "add_node": "add_node",
            "remove": "remove_node",
            "remove_node": "remove_node",
            "delete": "remove_node",
            "delete_node": "remove_node",
        }
        op = op_aliases[raw_op]
        event: dict[str, Any] = {
            "event_seq": int(raw.get("event_seq", raw.get("seq"))),
            "op": op,
            "node_id": raw.get("node_id", raw.get("target_node_id", raw_node.get("node_id", raw_node.get("id")))),
        }
        if op == "add_node":
            event["region"] = raw.get("region", raw_node.get("region"))
            event["new_weight"] = int(
                raw.get("weight", raw.get("new_weight", raw_node.get("weight")))
            )
        elif op == "weight_change":
            if raw.get("new_weight") is not None or raw.get("weight") is not None or raw.get("target_weight") is not None:
                event["new_weight"] = int(
                    raw.get("new_weight", raw.get("weight", raw.get("target_weight")))
                )
            else:
                event["weight_delta"] = int(raw["delta"])
        events.append(event)
    return config, nodes, requests, events


def build_states(nodes: list[dict[str, Any]], events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    current = {node["node_id"]: dict(node) for node in nodes}
    states = [
        {
            "event_seq": 0,
            "state": "initial",
            "event": None,
            "nodes": [dict(current[node_id]) for node_id in sorted(current)],
        }
    ]
    for event in events:
        node_id = event["node_id"]
        if event["op"] == "add_node":
            current[node_id] = {
                "node_id": node_id,
                "region": event["region"],
                "weight": event["new_weight"],
            }
        elif event["op"] == "remove_node":
            del current[node_id]
        else:
            if "weight_delta" in event:
                current[node_id]["weight"] += event["weight_delta"]
            else:
                current[node_id]["weight"] = event["new_weight"]
        states.append(
            {
                "event_seq": event["event_seq"],
                "state": f"event_{event['event_seq']:03d}",
                "event": event,
                "nodes": [dict(current[node_id]) for node_id in sorted(current)],
            }
        )
    return states


def build_ring(nodes: list[dict[str, Any]], config: dict[str, Any]) -> dict[str, Any]:
    algorithm = config["hash_algorithm"]
    base = config["virtual_nodes_per_weight"]
    total_weight = sum(node["weight"] for node in nodes)
    virtual_nodes: list[dict[str, Any]] = []
    for node in sorted(nodes, key=lambda item: item["node_id"]):
        for sequence in range(node["weight"] * base):
            vnode_key = f"{node['node_id']}#{sequence}"
            virtual_nodes.append(
                {
                    "digest": digest_text(vnode_key, algorithm),
                    "node_id": node["node_id"],
                    "node_region": node["region"],
                    "weight": node["weight"],
                    "sequence": sequence,
                    "vnode_key": vnode_key,
                }
            )
    virtual_nodes.sort(key=lambda item: (item["digest"], item["node_id"], item["sequence"]))
    for index, vnode in enumerate(virtual_nodes):
        previous = virtual_nodes[index - 1]
        following = virtual_nodes[(index + 1) % len(virtual_nodes)]
        vnode["previous_vnode_digest"] = previous["digest"]
        vnode["previous_vnode_node_id"] = previous["node_id"]
        vnode["next_vnode_digest"] = following["digest"]
        vnode["next_vnode_node_id"] = following["node_id"]
        vnode["interval_start_exclusive"] = previous["digest"]
        vnode["interval_end_inclusive"] = vnode["digest"]
        vnode["interval_wraps_boundary"] = index == 0
        vnode["expected_digest"] = digest_text(vnode["vnode_key"], algorithm)
    ring_core = [
        {
            "digest": item["digest"],
            "node_id": item["node_id"],
            "sequence": item["sequence"],
        }
        for item in virtual_nodes
    ]
    return {
        "ring_digest": hashlib.sha256(canonical_json(ring_core).encode("utf-8")).hexdigest(),
        "virtual_nodes": virtual_nodes,
        "nodes": nodes,
        "total_weight": total_weight,
        "hash_width_hex": len(virtual_nodes[0]["digest"]),
    }


def walk_successor(ring: dict[str, Any], request_digest: str) -> dict[str, Any]:
    virtual_nodes = ring["virtual_nodes"]
    digests = [item["digest"] for item in virtual_nodes]
    index = bisect.bisect_left(digests, request_digest)
    if index == len(virtual_nodes):
        index = 0
    linear = next(
        (item for item in virtual_nodes if item["digest"] >= request_digest),
        virtual_nodes[0],
    )
    if virtual_nodes[index]["digest"] != linear["digest"]:
        raise AssertionError("binary and linear successor lookups differ")
    return virtual_nodes[index]


class IntervalSet:
    def __init__(self, intervals: list[dict[str, Any]], width: int = 64):
        maximum = "f" * width
        ranges = []
        for interval in intervals:
            start = interval["interval_start_exclusive"]
            end = interval["interval_end_inclusive"]
            if start < end:
                ranges.append((start, end))
            else:
                ranges.append((start, maximum))
                ranges.append((MIN_DIGEST, end))
        ranges.sort()
        merged: list[list[str]] = []
        for start, end in ranges:
            if not merged or start > merged[-1][1]:
                merged.append([start, end])
            elif end > merged[-1][1]:
                merged[-1][1] = end
        self.ranges = merged
        self.starts = [item[0] for item in merged]

    def contains(self, digest: str) -> bool:
        index = bisect.bisect_left(self.starts, digest) - 1
        return index >= 0 and digest <= self.ranges[index][1]


def moved_intervals(old_ring: dict[str, Any], new_ring: dict[str, Any]) -> tuple[list[dict[str, Any]], IntervalSet]:
    old_vnodes = old_ring["virtual_nodes"]
    new_vnodes = new_ring["virtual_nodes"]
    old_digests = {item["digest"] for item in old_vnodes}
    new_digests = {item["digest"] for item in new_vnodes}
    intervals: list[dict[str, Any]] = []
    for index, vnode in enumerate(old_vnodes):
        if vnode["digest"] not in new_digests:
            intervals.append(
                {
                    "interval_start_exclusive": old_vnodes[index - 1]["digest"],
                    "interval_end_inclusive": vnode["digest"],
                }
            )
    for index, vnode in enumerate(new_vnodes):
        if vnode["digest"] not in old_digests:
            intervals.append(
                {
                    "interval_start_exclusive": new_vnodes[index - 1]["digest"],
                    "interval_end_inclusive": vnode["digest"],
                }
            )
    return intervals, IntervalSet(intervals, new_ring["hash_width_hex"])


def assignment_reason(
    event: dict[str, Any] | None,
    previous_node: str | None,
    hit_node: str,
    affected: bool | None,
) -> str:
    if event is None:
        return "initial_placement"
    changed = previous_node is not None and previous_node != hit_node
    if event["op"] == "add_node":
        if changed and hit_node == event["node_id"]:
            return "added_node_absorbs_interval"
        if changed:
            return "ring_shift_due_to_node_add"
        return "unchanged_after_node_add"
    if event["op"] == "remove_node":
        if previous_node == event["node_id"]:
            return "source_node_deleted"
        if changed:
            return "ring_shift_due_to_node_remove"
        return "unchanged_after_node_remove"
    if changed:
        return "weight_change_interval_shift"
    if affected:
        return "weight_change_recalculated_same_node"
    return "unchanged_outside_weight_moved_intervals"


def expected_assignment(
    request: dict[str, Any],
    request_digest: str,
    ring: dict[str, Any],
    state: dict[str, Any],
    previous: dict[str, Any] | None,
    affected: bool | None,
) -> dict[str, Any]:
    successor = walk_successor(ring, request_digest)
    node_meta = {node["node_id"]: node for node in ring["nodes"]}
    destination_region = node_meta[successor["node_id"]]["region"]
    previous_node = previous["hit_node"] if previous is not None else None
    hit_node = successor["node_id"]
    changed = previous_node is not None and previous_node != hit_node
    return {
        "event_seq": state["event_seq"],
        "ring_state": state["state"],
        "ring_digest": ring["ring_digest"],
        "request_index": request["request_index"],
        "request_key": request["request_key"],
        "region": request["region"],
        "zoom": request["zoom"],
        "z": request["z"],
        "x": request["x"],
        "y": request["y"],
        "bytes_estimate": request["bytes_estimate"],
        "request_digest": request_digest,
        "successor_vnode_digest": successor["digest"],
        "successor_vnode_node_id": successor["node_id"],
        "successor_vnode_sequence": successor["sequence"],
        "hit_node": hit_node,
        "destination_node_region": destination_region,
        "lookup_method": "bisect_left_clockwise_successor",
        "previous_hit_node": previous_node,
        "changed": changed,
        "trigger_event_seq": state["event_seq"] if changed else None,
        "mapping_reason": assignment_reason(
            state["event"], previous_node, hit_node, affected
        ),
        "destination_region_matches_request": destination_region == request["region"],
        "mapped_to_non_affine_node": changed
        and destination_region != request["region"],
    }


def verify_ring_snapshot(
    output_ring: dict[str, Any],
    expected_ring: dict[str, Any],
    state: dict[str, Any],
    config: dict[str, Any],
    errors: list[dict[str, Any]],
) -> None:
    if output_ring.get("ring_digest") != expected_ring["ring_digest"]:
        errors.append(
            {
                "check": "ring_digest",
                "state": state["state"],
                "expected": expected_ring["ring_digest"],
                "actual": output_ring.get("ring_digest"),
            }
        )
    if output_ring.get("total_virtual_nodes") != len(expected_ring["virtual_nodes"]):
        errors.append(
            {
                "check": "virtual_node_count",
                "state": state["state"],
                "expected": len(expected_ring["virtual_nodes"]),
                "actual": output_ring.get("total_virtual_nodes"),
            }
        )
    output_vnodes = output_ring.get("virtual_nodes", [])
    if len(output_vnodes) != len(expected_ring["virtual_nodes"]):
        errors.append(
            {
                "check": "virtual_node_records",
                "state": state["state"],
                "expected": len(expected_ring["virtual_nodes"]),
                "actual": len(output_vnodes),
            }
        )
        return
    for index, (actual, expected) in enumerate(
        zip(output_vnodes, expected_ring["virtual_nodes"])
    ):
        for field in (
            "digest",
            "node_id",
            "sequence",
            "vnode_key",
            "previous_vnode_digest",
            "next_vnode_digest",
            "interval_start_exclusive",
            "interval_end_inclusive",
            "expected_digest",
        ):
            if actual.get(field) != expected[field]:
                errors.append(
                    {
                        "check": "virtual_node_field",
                        "state": state["state"],
                        "index": index,
                        "field": field,
                        "expected": expected[field],
                        "actual": actual.get(field),
                    }
                )
    if len({item["digest"] for item in output_vnodes}) != len(output_vnodes):
        errors.append({"check": "duplicate_digest", "state": state["state"]})
    counts = Counter(item["node_id"] for item in output_vnodes)
    for node in state["nodes"]:
        expected_count = node["weight"] * config["virtual_nodes_per_weight"]
        if counts[node["node_id"]] != expected_count:
            errors.append(
                {
                    "check": "weighted_vnode_count",
                    "state": state["state"],
                    "node_id": node["node_id"],
                    "expected": expected_count,
                    "actual": counts[node["node_id"]],
                }
            )
    if any(
        output_vnodes[index]["digest"] < output_vnodes[index - 1]["digest"]
        for index in range(1, len(output_vnodes))
    ):
        errors.append({"check": "ring_sorted", "state": state["state"]})


def verify_affinity(
    actual: dict[str, Any],
    assignments: list[list[dict[str, Any]]],
    states: list[dict[str, Any]],
    requests: list[dict[str, Any]],
    errors: list[dict[str, Any]],
) -> None:
    initial = {record["request_index"]: record for record in assignments[0]}
    by_group: dict[tuple[str, int], list[int]] = defaultdict(list)
    for index, request in enumerate(requests):
        by_group[(request["region"], request["zoom"])].append(index)

    actual_groups = {(item["region"], item["zoom"]): item for item in actual["groups"]}
    for key, indices in sorted(by_group.items()):
        group = actual_groups.get(key)
        if group is None:
            errors.append({"check": "affinity_group_missing", "region": key[0], "zoom": key[1]})
            continue
        if group["total_requests"] != len(indices):
            errors.append(
                {
                    "check": "affinity_denominator",
                    "region": key[0],
                    "zoom": key[1],
                    "expected": len(indices),
                    "actual": group["total_requests"],
                }
            )
        events_by_seq = {item["event_seq"]: item for item in group["events"]}
        for state_index in range(1, len(states)):
            state = states[state_index]
            event = events_by_seq.get(state["event_seq"])
            if event is None:
                errors.append(
                    {
                        "check": "affinity_event_missing",
                        "region": key[0],
                        "zoom": key[1],
                        "event_seq": state["event_seq"],
                    }
                )
                continue
            before_hits = sum(
                assignments[state_index - 1][index]["hit_node"]
                == initial[index]["hit_node"]
                for index in indices
            )
            after_hits = sum(
                assignments[state_index][index]["hit_node"]
                == initial[index]["hit_node"]
                for index in indices
            )
            local_hits = sum(
                assignments[state_index - 1][index]["hit_node"]
                == assignments[state_index][index]["hit_node"]
                for index in indices
            )
            total = len(indices)
            expected_values = {
                "cumulative_vs_initial": {
                    "before_affinity_hits": before_hits,
                    "before_affinity_hit_rate": before_hits / total,
                    "before_origin_requests": total - before_hits,
                    "before_origin_amplification": (total - before_hits) / total,
                    "after_affinity_hits": after_hits,
                    "after_affinity_hit_rate": after_hits / total,
                    "after_origin_requests": total - after_hits,
                    "after_origin_amplification": (total - after_hits) / total,
                    "affinity_hit_rate_delta": (after_hits - before_hits) / total,
                    "origin_request_delta": before_hits - after_hits,
                    "origin_amplification_delta": (before_hits - after_hits) / total,
                },
                "local_adjustment": {
                    "before_affinity_hits": total,
                    "before_affinity_hit_rate": 1.0,
                    "before_origin_requests": 0,
                    "before_origin_amplification": 0.0,
                    "after_affinity_hits": local_hits,
                    "after_affinity_hit_rate": local_hits / total,
                    "after_origin_requests": total - local_hits,
                    "after_origin_amplification": (total - local_hits) / total,
                    "affinity_hit_rate_delta": (local_hits - total) / total,
                    "origin_request_delta": total - local_hits,
                    "origin_amplification_delta": (total - local_hits) / total,
                    "remapped_requests": total - local_hits,
                },
            }
            for block_name, fields in expected_values.items():
                for field, expected in fields.items():
                    actual_value = event[block_name].get(field)
                    if not close_number(actual_value, expected):
                        errors.append(
                            {
                                "check": "affinity_value",
                                "region": key[0],
                                "zoom": key[1],
                                "event_seq": state["event_seq"],
                                "field": f"{block_name}.{field}",
                                "expected": expected,
                                "actual": actual_value,
                            }
                        )
            if event["total_requests"] != total:
                errors.append(
                    {
                        "check": "affinity_event_denominator",
                        "region": key[0],
                        "zoom": key[1],
                        "event_seq": state["event_seq"],
                        "expected": total,
                        "actual": event["total_requests"],
                    }
                )
    actual_summary = {
        item["event_seq"]: item for item in actual.get("summary_by_event", [])
    }
    total_requests = len(requests)
    initial = {record["request_index"]: record for record in assignments[0]}
    for state_index in range(1, len(states)):
        state = states[state_index]
        summary = actual_summary.get(state["event_seq"])
        if summary is None:
            errors.append(
                {"check": "affinity_summary_missing", "event_seq": state["event_seq"]}
            )
            continue
        before_hits = sum(
            previous["hit_node"] == initial[current["request_index"]]["hit_node"]
            for previous, current in zip(
                assignments[state_index - 1], assignments[state_index]
            )
        )
        after_hits = sum(
            current["hit_node"] == initial[current["request_index"]]["hit_node"]
            for current in assignments[state_index]
        )
        local_hits = sum(
            previous["hit_node"] == current["hit_node"]
            for previous, current in zip(
                assignments[state_index - 1], assignments[state_index]
            )
        )
        expected_values = {
            "total_requests": total_requests,
            "before_affinity_hits": before_hits,
            "before_affinity_hit_rate": before_hits / total_requests,
            "after_affinity_hits": after_hits,
            "after_affinity_hit_rate": after_hits / total_requests,
            "affinity_hit_rate_delta": (after_hits - before_hits) / total_requests,
            "before_origin_requests": total_requests - before_hits,
            "after_origin_requests": total_requests - after_hits,
            "origin_request_delta": before_hits - after_hits,
            "before_origin_amplification": (total_requests - before_hits)
            / total_requests,
            "after_origin_amplification": (total_requests - after_hits)
            / total_requests,
            "origin_amplification_delta": (before_hits - after_hits)
            / total_requests,
            "event_local_affinity_hits": local_hits,
            "event_local_affinity_hit_rate": local_hits / total_requests,
            "event_local_remapped_requests": total_requests - local_hits,
        }
        for field, expected in expected_values.items():
            actual_value = summary.get(field)
            if not close_number(actual_value, expected):
                errors.append(
                    {
                        "check": "affinity_summary_value",
                        "event_seq": state["event_seq"],
                        "field": field,
                        "expected": expected,
                        "actual": actual_value,
                    }
                )


def verify_ledger(
    actual: dict[str, Any],
    assignments: list[list[dict[str, Any]]],
    states: list[dict[str, Any]],
    rings: list[dict[str, Any]],
    errors: list[dict[str, Any]],
) -> None:
    actual_states = {item["event_seq"]: item for item in actual["states"]}
    for state_index, state in enumerate(states):
        state_ledger = actual_states.get(state["event_seq"])
        if state_ledger is None:
            errors.append({"check": "ledger_state_missing", "event_seq": state["event_seq"]})
            continue
        records = assignments[state_index]
        ring = rings[state_index]
        total = len(records)
        total_bytes = sum(item["bytes_estimate"] for item in records)
        if state_ledger["total_requests"] != total:
            errors.append(
                {
                    "check": "ledger_total_requests",
                    "event_seq": state["event_seq"],
                    "expected": total,
                    "actual": state_ledger["total_requests"],
                }
            )
        if state_ledger["total_bytes_estimate"] != total_bytes:
            errors.append(
                {
                    "check": "ledger_total_bytes",
                    "event_seq": state["event_seq"],
                    "expected": total_bytes,
                    "actual": state_ledger["total_bytes_estimate"],
                }
            )
        counts = Counter(item["hit_node"] for item in records)
        bytes_by_node = defaultdict(int)
        for item in records:
            bytes_by_node[item["hit_node"]] += item["bytes_estimate"]
        actual_overall = {
            item["node_id"]: item for item in state_ledger["overall_nodes"]
        }
        nodes = {item["node_id"]: item for item in ring["nodes"]}
        for node_id, node in sorted(nodes.items()):
            row = actual_overall.get(node_id)
            if row is None:
                errors.append(
                    {
                        "check": "ledger_node_missing",
                        "event_seq": state["event_seq"],
                        "node_id": node_id,
                    }
                )
                continue
            expected_capacity = node["weight"] / ring["total_weight"]
            expected_count = counts[node_id]
            expected_bytes = bytes_by_node[node_id]
            expected_share = expected_count / total
            expected_byte_share = expected_bytes / total_bytes if total_bytes else 0.0
            for field, expected in (
                ("capacity_share", expected_capacity),
                ("request_count", expected_count),
                ("request_share", expected_share),
                ("request_share_deviation_from_capacity", expected_share - expected_capacity),
                ("bytes_estimate", expected_bytes),
                ("byte_share", expected_byte_share),
                ("byte_share_deviation_from_capacity", expected_byte_share - expected_capacity),
            ):
                if not close_number(row.get(field), expected):
                    errors.append(
                        {
                            "check": "ledger_overall_value",
                            "event_seq": state["event_seq"],
                            "node_id": node_id,
                            "field": field,
                            "expected": expected,
                            "actual": row.get(field),
                        }
                    )
        actual_groups = {(item["region"], item["zoom"]): item for item in state_ledger["groups"]}
        grouped = defaultdict(list)
        computed_rows: list[dict[str, Any]] = []
        for item in records:
            grouped[(item["region"], item["zoom"])].append(item)
        for key, group_records in sorted(grouped.items()):
            group = actual_groups.get(key)
            if group is None:
                errors.append(
                    {
                        "check": "ledger_group_missing",
                        "event_seq": state["event_seq"],
                        "region": key[0],
                        "zoom": key[1],
                    }
                )
                continue
            group_total = len(group_records)
            group_total_bytes = sum(item["bytes_estimate"] for item in group_records)
            group_counts = Counter(item["hit_node"] for item in group_records)
            group_bytes = defaultdict(int)
            for item in group_records:
                group_bytes[item["hit_node"]] += item["bytes_estimate"]
            if group["total_requests"] != group_total:
                errors.append(
                    {
                        "check": "ledger_group_total",
                        "event_seq": state["event_seq"],
                        "region": key[0],
                        "zoom": key[1],
                        "expected": group_total,
                        "actual": group["total_requests"],
                    }
                )
            actual_rows = {item["node_id"]: item for item in group["nodes"]}
            for node_id, node in sorted(nodes.items()):
                row = actual_rows.get(node_id)
                if row is None:
                    errors.append(
                        {
                            "check": "ledger_group_node_missing",
                            "event_seq": state["event_seq"],
                            "region": key[0],
                            "zoom": key[1],
                            "node_id": node_id,
                        }
                    )
                    continue
                capacity_share = node["weight"] / ring["total_weight"]
                request_count = group_counts[node_id]
                request_share = request_count / group_total
                byte_count = group_bytes[node_id]
                byte_share = byte_count / group_total_bytes if group_total_bytes else 0.0
                expected_values = {
                    "capacity_share": capacity_share,
                    "request_count": request_count,
                    "request_share": request_share,
                    "request_share_deviation_from_capacity": request_share - capacity_share,
                    "bytes_estimate": byte_count,
                    "byte_share": byte_share,
                    "byte_share_deviation_from_capacity": byte_share - capacity_share,
                }
                for field, expected in expected_values.items():
                    if not close_number(row.get(field), expected):
                        errors.append(
                            {
                                "check": "ledger_group_value",
                                "event_seq": state["event_seq"],
                                "region": key[0],
                                "zoom": key[1],
                                "node_id": node_id,
                                "field": field,
                                "expected": expected,
                                "actual": row.get(field),
                            }
                        )
                computed_rows.append(
                    {
                        "node_id": node_id,
                        "region": key[0],
                        "zoom": key[1],
                        "request_share_deviation_from_capacity": request_share
                        - capacity_share,
                        "byte_share_deviation_from_capacity": byte_share - capacity_share,
                    }
                )
        if computed_rows:
            expected_request_max = max(
                computed_rows,
                key=lambda item: (
                    abs(item["request_share_deviation_from_capacity"]),
                    item["node_id"],
                    item["region"],
                    item["zoom"],
                ),
            )
            expected_byte_max = max(
                computed_rows,
                key=lambda item: (
                    abs(item["byte_share_deviation_from_capacity"]),
                    item["node_id"],
                    item["region"],
                    item["zoom"],
                ),
            )
            for suffix, expected_max, deviation_field in (
                (
                    "request",
                    expected_request_max,
                    "request_share_deviation_from_capacity",
                ),
                ("byte", expected_byte_max, "byte_share_deviation_from_capacity"),
            ):
                actual_max = state_ledger[f"max_abs_{suffix}_share_deviation"]
                expected_values = {
                    "node_id": expected_max["node_id"],
                    "region": expected_max["region"],
                    "zoom": expected_max["zoom"],
                    "absolute_deviation": abs(expected_max[deviation_field]),
                }
                for field, expected in expected_values.items():
                    if not close_number(actual_max.get(field), expected):
                        errors.append(
                            {
                                "check": "ledger_max_deviation",
                                "event_seq": state["event_seq"],
                                "kind": suffix,
                                "field": field,
                                "expected": expected,
                                "actual": actual_max.get(field),
                            }
                        )
    final_state = actual["states"][-1]
    for suffix in ("request", "byte"):
        field = f"final_max_abs_{suffix}_share_deviation"
        if actual.get(field) != final_state.get(f"max_abs_{suffix}_share_deviation"):
            errors.append(
                {
                    "check": "ledger_final_max_pointer",
                    "kind": suffix,
                }
            )


def verify(
    nodes_path: Path,
    requests_path: Path,
    events_path: Path,
    output_dir: Path,
) -> dict[str, Any]:
    errors: list[dict[str, Any]] = []
    checks: dict[str, Any] = {}
    try:
        config, base_nodes, requests, events = parse_inputs(
            nodes_path, requests_path, events_path
        )
        states = build_states(base_nodes, events)
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        return {
            "schema_version": 1,
            "status": "failed",
            "checks": checks,
            "errors": [{"check": "input_parse", "message": str(exc)}],
        }

    try:
        manifest = read_json(output_dir / "manifest.json")
    except (OSError, json.JSONDecodeError) as exc:
        return {
            "schema_version": 1,
            "status": "failed",
            "checks": checks,
            "errors": [{"check": "manifest", "message": str(exc)}],
        }
    if manifest.get("status") != "ok":
        return {
            "schema_version": 1,
            "status": "failed",
            "checks": checks,
            "errors": [
                {
                    "check": "manifest_status",
                    "expected": "ok",
                    "actual": manifest.get("status"),
                    "business_code": manifest.get("business_code"),
                }
            ],
        }

    manifest_states = {item["event_seq"]: item for item in manifest["states"]}
    rings: list[dict[str, Any]] = []
    request_digests = [
        digest_text(request["request_key"], config["hash_algorithm"])
        for request in requests
    ]
    assignments: list[list[dict[str, Any]]] = []
    assigned_records = 0
    ring_states_checked = 0
    for state_index, state in enumerate(states):
        ring = build_ring(state["nodes"], config)
        rings.append(ring)
        manifest_state = manifest_states.get(state["event_seq"])
        if manifest_state is None:
            errors.append(
                {"check": "manifest_state_missing", "event_seq": state["event_seq"]}
            )
            continue
        output_ring = read_json(output_dir / manifest_state["ring_file"])
        verify_ring_snapshot(output_ring, ring, state, config, errors)
        ring_states_checked += 1

        previous = assignments[state_index - 1] if assignments else None
        affected: bool | None = None
        interval_set = None
        if state_index and state["event"]["op"] == "weight_change":
            _, interval_set = moved_intervals(rings[state_index - 1], ring)
        expected_records = []
        for request_index, request in enumerate(requests):
            if interval_set is not None:
                affected = interval_set.contains(request_digests[request_index])
            expected_records.append(
                expected_assignment(
                    request,
                    request_digests[request_index],
                    ring,
                    state,
                    previous[request_index] if previous is not None else None,
                    affected,
                )
            )
        assignments.append(expected_records)
        output_records = read_jsonl(output_dir / manifest_state["assignment_file"])
        assigned_records += len(output_records)
        if len(output_records) != len(expected_records):
            errors.append(
                {
                    "check": "assignment_count",
                    "event_seq": state["event_seq"],
                    "expected": len(expected_records),
                    "actual": len(output_records),
                }
            )
            continue
        for expected, actual in zip(expected_records, output_records):
            if expected != actual:
                differing = sorted(
                    key
                    for key in set(expected) | set(actual)
                    if expected.get(key) != actual.get(key)
                )
                errors.append(
                    {
                        "check": "assignment_record",
                        "event_seq": state["event_seq"],
                        "request_index": expected["request_index"],
                        "request_key": expected["request_key"],
                        "differing_fields": differing,
                    }
                )

    checks["ring_states_checked"] = ring_states_checked
    checks["assignment_records_checked"] = assigned_records

    incremental_events_checked = 0
    for state_index, state in enumerate(states):
        if state_index == 0 or state["event"]["op"] != "weight_change":
            continue
        event_seq = state["event_seq"]
        intervals, interval_set = moved_intervals(rings[state_index - 1], rings[state_index])
        del intervals
        expected_covered = {
            index
            for index, digest in enumerate(request_digests)
            if interval_set.contains(digest)
        }
        recalculated_path = output_dir / "incremental" / f"event_{event_seq:03d}_recalculated.jsonl"
        incremental_path = output_dir / "incremental" / f"event_{event_seq:03d}_incremental_assignments.jsonl"
        full_path = output_dir / "incremental" / f"event_{event_seq:03d}_full_assignments.jsonl"
        check_path = output_dir / "incremental" / f"event_{event_seq:03d}_check.json"
        try:
            recalculated = read_jsonl(recalculated_path)
            incremental_records = read_jsonl(incremental_path)
            full_records = read_jsonl(full_path)
            check = read_json(check_path)
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(
                {
                    "check": "incremental_file",
                    "event_seq": event_seq,
                    "message": str(exc),
                }
            )
            continue
        actual_covered = {item["request_index"] for item in recalculated}
        if actual_covered != expected_covered:
            errors.append(
                {
                    "check": "incremental_coverage_set",
                    "event_seq": event_seq,
                    "missing": sorted(expected_covered - actual_covered)[:20],
                    "unexpected": sorted(actual_covered - expected_covered)[:20],
                }
            )
        if check.get("covered_request_count") != len(expected_covered):
            errors.append(
                {
                    "check": "incremental_covered_count",
                    "event_seq": event_seq,
                    "expected": len(expected_covered),
                    "actual": check.get("covered_request_count"),
                }
            )
        if incremental_records != full_records:
            errors.append(
                {
                    "check": "incremental_full_equality",
                    "event_seq": event_seq,
                }
            )
        if incremental_records != assignments[state_index]:
            errors.append(
                {
                    "check": "incremental_independent_rebuild",
                    "event_seq": event_seq,
                }
            )
        if full_records != assignments[state_index]:
            errors.append(
                {
                    "check": "full_independent_rebuild",
                    "event_seq": event_seq,
                }
            )
        comparison = check.get("full_rebuild_comparison", {})
        if comparison.get("all_fields_equal") is not True or comparison.get("mismatch_count") != 0:
            errors.append(
                {
                    "check": "incremental_check_report",
                    "event_seq": event_seq,
                    "actual": comparison,
                }
            )
        incremental_events_checked += 1
    checks["incremental_events_checked"] = incremental_events_checked

    try:
        affinity = read_json(output_dir / "affinity_stats.json")
        verify_affinity(affinity, assignments, states, requests, errors)
        checks["affinity_groups_checked"] = len(affinity["groups"])
    except (OSError, json.JSONDecodeError, KeyError, TypeError) as exc:
        errors.append({"check": "affinity", "message": str(exc)})

    try:
        ledger = read_json(output_dir / "ledger.json")
        verify_ledger(ledger, assignments, states, rings, errors)
        checks["ledger_states_checked"] = len(ledger["states"])
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ZeroDivisionError) as exc:
        errors.append({"check": "ledger", "message": str(exc)})

    try:
        remaps = read_jsonl(output_dir / "remaps.jsonl")
        expected_remap_count = sum(
            1
            for state_index in range(1, len(states))
            for previous, current in zip(
                assignments[state_index - 1], assignments[state_index]
            )
            if previous["hit_node"] != current["hit_node"]
        )
        if len(remaps) != expected_remap_count:
            errors.append(
                {
                    "check": "remap_count",
                    "expected": expected_remap_count,
                    "actual": len(remaps),
                }
            )
        for remap in remaps:
            event_seq = remap["event_seq"]
            state_index = next(
                index for index, item in enumerate(states) if item["event_seq"] == event_seq
            )
            request_index = remap["request_index"]
            previous = assignments[state_index - 1][request_index]
            current = assignments[state_index][request_index]
            expected_values = {
                "from_node": previous["hit_node"],
                "to_node": current["hit_node"],
                "from_vnode_digest": previous["successor_vnode_digest"],
                "to_vnode_digest": current["successor_vnode_digest"],
                "mapping_reason": current["mapping_reason"],
                "mapped_to_non_affine_node": current["mapped_to_non_affine_node"],
            }
            for field, expected in expected_values.items():
                if remap.get(field) != expected:
                    errors.append(
                        {
                            "check": "remap_record",
                            "event_seq": event_seq,
                            "request_index": request_index,
                            "field": field,
                            "expected": expected,
                            "actual": remap.get(field),
                        }
                    )
        checks["remap_records_checked"] = len(remaps)
    except (OSError, json.JSONDecodeError, KeyError, StopIteration, IndexError) as exc:
        errors.append({"check": "remaps", "message": str(exc)})

    try:
        self_check = read_json(output_dir / "self_check.json")
        if self_check.get("status") != "ok":
            errors.append(
                {
                    "check": "self_check_status",
                    "expected": "ok",
                    "actual": self_check.get("status"),
                }
            )
        checks["self_check_status"] = self_check.get("status")
    except (OSError, json.JSONDecodeError) as exc:
        errors.append({"check": "self_check_file", "message": str(exc)})

    manifest_hashes_checked = 0
    for relative, expected_hash in sorted(manifest.get("files", {}).items()):
        path = output_dir / relative
        try:
            actual_hash = sha256_file(path)
        except OSError as exc:
            errors.append(
                {
                    "check": "manifest_file_missing",
                    "file": relative,
                    "message": str(exc),
                }
            )
            continue
        if actual_hash != expected_hash:
            errors.append(
                {
                    "check": "manifest_file_hash",
                    "file": relative,
                    "expected": expected_hash,
                    "actual": actual_hash,
                }
            )
        manifest_hashes_checked += 1
    checks["manifest_file_hashes_checked"] = manifest_hashes_checked

    return {
        "schema_version": 1,
        "status": "ok" if not errors else "failed",
        "checks": checks,
        "errors": errors,
    }


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--nodes", type=Path, required=True)
    parser.add_argument("--requests", type=Path, required=True)
    parser.add_argument("--events", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--report", type=Path, help="Optional path for the full JSON report")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    result = verify(args.nodes, args.requests, args.events, args.output_dir)
    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        with args.report.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(result, handle, ensure_ascii=False, sort_keys=True, indent=2)
            handle.write("\n")
    print(
        json.dumps(
            {
                "status": result["status"],
                "checks": result["checks"],
                "error_count": len(result["errors"]),
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0 if result["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
