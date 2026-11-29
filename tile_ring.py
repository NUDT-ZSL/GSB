#!/usr/bin/env python3
"""Deterministic consistent-hash ring simulator for edge tile delivery.

Only the Python standard library is used.  The implementation intentionally
keeps all persisted ordering explicit so that repeated runs against identical
inputs produce byte-identical output files.
"""

from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import shutil
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable


SCHEMA_VERSION = 1
DEFAULT_HASH_ALGORITHM = "sha256"
DEFAULT_VNODES_PER_WEIGHT = 64
MIN_DIGEST = ""
SUPPORTED_HASHES = {"md5", "sha1", "sha224", "sha256", "sha384", "sha512"}

OUTPUT_FILES = (
    "manifest.json",
    "run_summary.json",
    "self_check.json",
    "affinity_stats.json",
    "ledger.json",
    "remaps.jsonl",
    "remap_summary.json",
)
OUTPUT_DIRS = ("ring", "assignments", "incremental")


class SimulationInputError(Exception):
    """An input/configuration error that must be rendered as a business code."""

    def __init__(self, business_code: str, message: str, record: dict[str, Any] | None = None):
        super().__init__(message)
        self.business_code = business_code
        self.message = message
        self.record = record or {}


class IncrementalMismatchError(Exception):
    def __init__(self, message: str, records: list[dict[str, Any]] | None = None):
        super().__init__(message)
        self.message = message
        self.records = records or []


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, sort_keys=True, indent=2)
        handle.write("\n")


def write_jsonl(path: Path, records: Iterable[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for record in records:
            handle.write(canonical_json(record))
            handle.write("\n")


def read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def prepare_output_dir(output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    for name in OUTPUT_DIRS:
        target = output_dir / name
        if target.exists():
            shutil.rmtree(target)
    for name in OUTPUT_FILES:
        target = output_dir / name
        if target.exists():
            target.unlink()


def _as_positive_int(value: Any, field_name: str, record: dict[str, Any]) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise SimulationInputError(
            "E_WEIGHT_INVALID",
            f"{field_name} must be a positive integer",
            {**record, "field": field_name, "value": value},
        )
    return value


def _hash_digest(key: str, hash_algorithm: str) -> str:
    return hashlib.new(hash_algorithm, key.encode("utf-8")).hexdigest()


def _extract_config(nodes_document: Any, config_document: Any) -> dict[str, Any]:
    if config_document is not None:
        if not isinstance(config_document, dict):
            raise SimulationInputError(
                "E_WEIGHT_INVALID",
                "ring configuration must be a JSON object",
                {"record_type": "configuration"},
            )
        config_source = config_document
    elif isinstance(nodes_document, dict):
        embedded = nodes_document.get("config")
        config_source = embedded if isinstance(embedded, dict) else nodes_document
    else:
        config_source = {}

    hash_algorithm = DEFAULT_HASH_ALGORITHM
    for key in ("hash_algorithm", "hash", "digest_algorithm"):
        if key in config_source and config_source[key] is not None:
            hash_algorithm = config_source[key]
            break
    if not isinstance(hash_algorithm, str) or hash_algorithm.lower() not in SUPPORTED_HASHES:
        raise SimulationInputError(
            "E_WEIGHT_INVALID",
            f"unsupported hash algorithm: {hash_algorithm!r}",
            {
                "record_type": "configuration",
                "field": "hash_algorithm",
                "value": hash_algorithm,
            },
        )

    base_value = DEFAULT_VNODES_PER_WEIGHT
    for key in ("virtual_nodes_per_weight", "vnodes_per_weight", "virtual_nodes_base"):
        if key in config_source and config_source[key] is not None:
            base_value = config_source[key]
            break
    base = _as_positive_int(
        base_value,
        "virtual_nodes_per_weight",
        {"record_type": "configuration"},
    )
    return {
        "hash_algorithm": hash_algorithm.lower(),
        "virtual_nodes_per_weight": base,
    }


def load_nodes(path: Path, config_path: Path | None = None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    document = read_json(path)
    config_document = read_json(config_path) if config_path is not None else None
    config = _extract_config(document, config_document)

    if isinstance(document, list):
        raw_nodes = document
    elif isinstance(document, dict) and isinstance(document.get("nodes"), list):
        raw_nodes = document["nodes"]
    else:
        raise SimulationInputError(
            "E_WEIGHT_INVALID",
            "nodes input must be a list or an object containing a nodes list",
            {"record_type": "configuration", "file": path.name},
        )

    if not raw_nodes:
        raise SimulationInputError(
            "E_WEIGHT_INVALID",
            "node list must not be empty",
            {"record_type": "configuration", "file": path.name},
        )

    nodes: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for index, raw_node in enumerate(raw_nodes):
        if not isinstance(raw_node, dict):
            raise SimulationInputError(
                "E_WEIGHT_INVALID",
                "each node must be a JSON object",
                {"record_type": "node", "node_index": index, "value": raw_node},
            )
        node_id = raw_node.get("node_id") or raw_node.get("id") or raw_node.get("name")
        if not isinstance(node_id, str) or not node_id:
            raise SimulationInputError(
                "E_WEIGHT_INVALID",
                "node_id must be a non-empty string",
                {"record_type": "node", "node_index": index, "node_id": node_id},
            )
        if node_id in seen_ids:
            raise SimulationInputError(
                "E_WEIGHT_INVALID",
                f"duplicate node_id: {node_id}",
                {
                    "record_type": "node",
                    "node_index": index,
                    "node_id": node_id,
                    "reason": "duplicate_node_id",
                },
            )
        seen_ids.add(node_id)

        region = raw_node.get("region", "default")
        if not isinstance(region, str) or not region:
            raise SimulationInputError(
                "E_WEIGHT_INVALID",
                "node region must be a non-empty string",
                {"record_type": "node", "node_index": index, "node_id": node_id},
            )
        weight_value = (
            raw_node.get("weight")
            if "weight" in raw_node
            else raw_node.get("weighted_capacity", raw_node.get("capacity_units"))
        )
        weight = _as_positive_int(
            weight_value,
            "weight",
            {"record_type": "node", "node_index": index, "node_id": node_id},
        )
        nodes.append({"node_id": node_id, "region": region, "weight": weight})

    nodes.sort(key=lambda item: item["node_id"])
    return config, nodes


def _parse_tile_fields(request_key: str) -> tuple[int | None, int | None, int | None]:
    parts = request_key.split("/")
    if len(parts) != 3:
        return None, None, None
    try:
        return int(parts[0]), int(parts[1]), int(parts[2])
    except ValueError:
        return None, None, None


def load_requests(path: Path) -> list[dict[str, Any]]:
    document = read_json(path)
    if isinstance(document, list):
        raw_requests = document
    elif isinstance(document, dict) and isinstance(document.get("requests"), list):
        raw_requests = document["requests"]
    else:
        raise SimulationInputError(
            "E_RING_MISMATCH",
            "requests input must be a list or an object containing a requests list",
            {"record_type": "request", "file": path.name},
        )

    requests: list[dict[str, Any]] = []
    for index, raw_request in enumerate(raw_requests):
        if not isinstance(raw_request, dict):
            raise SimulationInputError(
                "E_RING_MISMATCH",
                "each request must be a JSON object",
                {"record_type": "request", "request_index": index, "value": raw_request},
            )
        request_key = raw_request.get("request_key") or raw_request.get("tile_key")
        if not isinstance(request_key, str) or not request_key:
            tile = raw_request.get("tile")
            if isinstance(tile, dict):
                zoom_value = tile.get("z", tile.get("zoom"))
                x_value = tile.get("x")
                y_value = tile.get("y")
                if zoom_value is not None and x_value is not None and y_value is not None:
                    request_key = f"{zoom_value}/{x_value}/{y_value}"
        if not isinstance(request_key, str) or not request_key:
            raise SimulationInputError(
                "E_RING_MISMATCH",
                "request_key or tile coordinates are required",
                {"record_type": "request", "request_index": index},
            )

        parsed_zoom, parsed_x, parsed_y = _parse_tile_fields(request_key)
        zoom_value = raw_request.get("z", raw_request.get("zoom", parsed_zoom))
        x_value = raw_request.get("x", parsed_x)
        y_value = raw_request.get("y", parsed_y)
        try:
            zoom = int(zoom_value)
            x = int(x_value)
            y = int(y_value)
        except (TypeError, ValueError):
            raise SimulationInputError(
                "E_RING_MISMATCH",
                "request must expose integer z, x and y fields either directly or in zoom/x/y key",
                {
                    "record_type": "request",
                    "request_index": index,
                    "request_key": request_key,
                },
            )
        if zoom < 0 or x < 0 or y < 0:
            raise SimulationInputError(
                "E_RING_MISMATCH",
                "request zoom, x and y must be non-negative",
                {
                    "record_type": "request",
                    "request_index": index,
                    "request_key": request_key,
                },
            )

        region = raw_request.get("region", "unknown")
        if not isinstance(region, str) or not region:
            raise SimulationInputError(
                "E_RING_MISMATCH",
                "request region must be a non-empty string",
                {
                    "record_type": "request",
                    "request_index": index,
                    "request_key": request_key,
                },
            )

        bytes_value = raw_request.get(
            "bytes_estimate",
            raw_request.get("bytes", raw_request.get("size_bytes")),
        )
        if bytes_value is None:
            bytes_estimate = 16_384 + (int(sha256_text(f"bytes:{request_key}")[:12], 16) % 480_000)
            bytes_source = "derived_from_request_key"
        else:
            if isinstance(bytes_value, bool) or not isinstance(bytes_value, int) or bytes_value < 0:
                raise SimulationInputError(
                    "E_RING_MISMATCH",
                    "request bytes estimate must be a non-negative integer",
                    {
                        "record_type": "request",
                        "request_index": index,
                        "request_key": request_key,
                    },
                )
            bytes_estimate = bytes_value
            bytes_source = "provided"

        requests.append(
            {
                "request_index": index,
                "request_key": request_key,
                "z": zoom,
                "zoom": zoom,
                "x": x,
                "y": y,
                "region": region,
                "bytes_estimate": bytes_estimate,
                "bytes_source": bytes_source,
            }
        )
    return requests


def _normalize_op(raw_op: Any) -> str:
    if not isinstance(raw_op, str):
        raise SimulationInputError(
            "E_WEIGHT_INVALID",
            "event op must be a string",
            {"record_type": "event", "op": raw_op},
        )
    normalized = raw_op.strip().lower()
    aliases = {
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
    if normalized not in aliases:
        raise SimulationInputError(
            "E_WEIGHT_INVALID",
            f"unsupported event op: {raw_op!r}",
            {"record_type": "event", "op": raw_op},
        )
    return aliases[normalized]


def load_events(path: Path) -> list[dict[str, Any]]:
    document = read_json(path)
    if isinstance(document, list):
        raw_events = document
    elif isinstance(document, dict) and isinstance(document.get("events"), list):
        raw_events = document["events"]
    else:
        raise SimulationInputError(
            "E_WEIGHT_INVALID",
            "events input must be a list or an object containing an events list",
            {"record_type": "event", "file": path.name},
        )

    events: list[dict[str, Any]] = []
    seen_sequences: set[int] = set()
    previous_sequence = -1
    for index, raw_event in enumerate(raw_events):
        if not isinstance(raw_event, dict):
            raise SimulationInputError(
                "E_WEIGHT_INVALID",
                "each event must be a JSON object",
                {"record_type": "event", "event_index": index, "value": raw_event},
            )
        sequence_value = raw_event.get("event_seq", raw_event.get("seq"))
        if isinstance(sequence_value, bool) or not isinstance(sequence_value, int) or sequence_value <= 0:
            raise SimulationInputError(
                "E_WEIGHT_INVALID",
                "event_seq must be a positive integer",
                {"record_type": "event", "event_index": index, "event_seq": sequence_value},
            )
        if sequence_value in seen_sequences or sequence_value <= previous_sequence:
            raise SimulationInputError(
                "E_WEIGHT_INVALID",
                "event_seq values must be unique and strictly increasing",
                {
                    "record_type": "event",
                    "event_index": index,
                    "event_seq": sequence_value,
                },
            )
        seen_sequences.add(sequence_value)
        previous_sequence = sequence_value

        op = _normalize_op(raw_event.get("op", raw_event.get("type")))
        raw_node = raw_event.get("node") if isinstance(raw_event.get("node"), dict) else {}
        node_id = (
            raw_event.get("node_id")
            or raw_event.get("target_node_id")
            or raw_node.get("node_id")
            or raw_node.get("id")
        )
        if not isinstance(node_id, str) or not node_id:
            raise SimulationInputError(
                "E_WEIGHT_INVALID",
                "event node_id must be a non-empty string",
                {
                    "record_type": "event",
                    "event_index": index,
                    "event_seq": sequence_value,
                    "op": op,
                },
            )

        event: dict[str, Any] = {
            "event_seq": sequence_value,
            "op": op,
            "node_id": node_id,
        }
        if op == "add_node":
            region = raw_event.get("region", raw_node.get("region"))
            if not isinstance(region, str) or not region:
                raise SimulationInputError(
                    "E_WEIGHT_INVALID",
                    "add_node event requires a non-empty region",
                    {
                        "record_type": "event",
                        "event_index": index,
                        "event_seq": sequence_value,
                        "node_id": node_id,
                    },
                )
            weight_value = raw_event.get(
                "weight",
                raw_event.get("new_weight", raw_node.get("weight")),
            )
            weight = _as_positive_int(
                weight_value,
                "new_weight",
                {
                    "record_type": "event",
                    "event_index": index,
                    "event_seq": sequence_value,
                    "node_id": node_id,
                },
            )
            event.update({"region": region, "new_weight": weight})
        elif op == "weight_change":
            weight_value = raw_event.get(
                "new_weight",
                raw_event.get("weight", raw_event.get("target_weight")),
            )
            if weight_value is None and raw_event.get("delta") is not None:
                delta = raw_event.get("delta")
                if isinstance(delta, bool) or not isinstance(delta, int):
                    raise SimulationInputError(
                        "E_WEIGHT_INVALID",
                        "weight delta must be an integer",
                        {
                            "record_type": "event",
                            "event_index": index,
                            "event_seq": sequence_value,
                            "node_id": node_id,
                        },
                    )
                weight_value = {"__delta__": delta}
            if isinstance(weight_value, dict) and "__delta__" in weight_value:
                event["weight_delta"] = weight_value["__delta__"]
            else:
                event["new_weight"] = _as_positive_int(
                    weight_value,
                    "new_weight",
                    {
                        "record_type": "event",
                        "event_index": index,
                        "event_seq": sequence_value,
                        "node_id": node_id,
                    },
                )
        events.append(event)
    return events


def apply_events(
    base_nodes: list[dict[str, Any]],
    events: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    current = {node["node_id"]: dict(node) for node in base_nodes}
    states: list[dict[str, Any]] = [
        {
            "event_seq": 0,
            "state": "initial",
            "event": None,
            "nodes": [dict(current[node_id]) for node_id in sorted(current)],
        }
    ]
    for event in events:
        node_id = event["node_id"]
        op = event["op"]
        if op == "add_node":
            if node_id in current:
                raise SimulationInputError(
                    "E_WEIGHT_INVALID",
                    f"cannot add existing node: {node_id}",
                    {
                        "record_type": "event",
                        "event_seq": event["event_seq"],
                        "node_id": node_id,
                        "reason": "node_already_exists",
                    },
                )
            current[node_id] = {
                "node_id": node_id,
                "region": event["region"],
                "weight": event["new_weight"],
            }
        elif op == "remove_node":
            if node_id not in current:
                raise SimulationInputError(
                    "E_WEIGHT_INVALID",
                    f"cannot remove missing node: {node_id}",
                    {
                        "record_type": "event",
                        "event_seq": event["event_seq"],
                        "node_id": node_id,
                        "reason": "node_not_found",
                    },
                )
            del current[node_id]
        elif op == "weight_change":
            if node_id not in current:
                raise SimulationInputError(
                    "E_WEIGHT_INVALID",
                    f"cannot change missing node: {node_id}",
                    {
                        "record_type": "event",
                        "event_seq": event["event_seq"],
                        "node_id": node_id,
                        "reason": "node_not_found",
                    },
                )
            if "weight_delta" in event:
                new_weight = current[node_id]["weight"] + event["weight_delta"]
            else:
                new_weight = event["new_weight"]
            _as_positive_int(
                new_weight,
                "new_weight",
                {
                    "record_type": "event",
                    "event_seq": event["event_seq"],
                    "node_id": node_id,
                    "previous_weight": current[node_id]["weight"],
                },
            )
            current[node_id]["weight"] = new_weight
        else:  # pragma: no cover - guarded by load_events
            raise SimulationInputError(
                "E_WEIGHT_INVALID",
                f"unsupported op: {op}",
                {"record_type": "event", "event_seq": event["event_seq"]},
            )
        states.append(
            {
                "event_seq": event["event_seq"],
                "state": f"event_{event['event_seq']:03d}",
                "event": event,
                "nodes": [dict(current[node_id]) for node_id in sorted(current)],
            }
        )
    return states


def build_ring(
    nodes: list[dict[str, Any]],
    config: dict[str, Any],
    state: str,
    event_seq: int,
    event: dict[str, Any] | None,
) -> dict[str, Any]:
    hash_algorithm = config["hash_algorithm"]
    base = config["virtual_nodes_per_weight"]
    total_weight = sum(node["weight"] for node in nodes)
    if total_weight <= 0:
        raise SimulationInputError(
            "E_WEIGHT_INVALID",
            "total node weight must be positive",
            {"record_type": "configuration", "state": state},
        )

    virtual_nodes: list[dict[str, Any]] = []
    for node in sorted(nodes, key=lambda item: item["node_id"]):
        count = node["weight"] * base
        for sequence in range(count):
            vnode_key = f"{node['node_id']}#{sequence}"
            virtual_nodes.append(
                {
                    "digest": _hash_digest(vnode_key, hash_algorithm),
                    "node_id": node["node_id"],
                    "node_region": node["region"],
                    "weight": node["weight"],
                    "sequence": sequence,
                    "vnode_key": vnode_key,
                }
            )
    virtual_nodes.sort(key=lambda item: (item["digest"], item["node_id"], item["sequence"]))

    duplicates: list[dict[str, Any]] = []
    for index in range(1, len(virtual_nodes)):
        if virtual_nodes[index]["digest"] == virtual_nodes[index - 1]["digest"]:
            duplicates.append(
                {
                    "record_type": "virtual_node",
                    "state": state,
                    "event_seq": event_seq,
                    "digest": virtual_nodes[index]["digest"],
                    "node_id": virtual_nodes[index]["node_id"],
                    "sequence": virtual_nodes[index]["sequence"],
                }
            )
    if duplicates:
        first = duplicates[0]
        raise SimulationInputError(
            "E_RING_MISMATCH",
            "duplicate virtual-node digest detected",
            first,
        )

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
        vnode["expected_digest"] = _hash_digest(vnode["vnode_key"], hash_algorithm)

    ring_core = [
        {
            "digest": item["digest"],
            "node_id": item["node_id"],
            "sequence": item["sequence"],
        }
        for item in virtual_nodes
    ]
    ring_digest = sha256_text(canonical_json(ring_core))
    node_records = [
        {
            **node,
            "capacity_share": node["weight"] / total_weight,
            "virtual_node_count": node["weight"] * base,
        }
        for node in sorted(nodes, key=lambda item: item["node_id"])
    ]
    return {
        "schema_version": SCHEMA_VERSION,
        "state": state,
        "event_seq": event_seq,
        "event": event,
        "hash_algorithm": hash_algorithm,
        "hash_width_hex": len(virtual_nodes[0]["digest"]) if virtual_nodes else 0,
        "virtual_nodes_per_weight": base,
        "lookup_rule": "bisect_left_clockwise_successor",
        "interval_rule": "clockwisely own (previous_digest, current_digest]",
        "total_weight": total_weight,
        "total_virtual_nodes": len(virtual_nodes),
        "nodes": node_records,
        "ring_digest": ring_digest,
        "virtual_nodes": virtual_nodes,
    }


def locate_vnode(ring: dict[str, Any], request_digest: str) -> dict[str, Any]:
    virtual_nodes = ring["virtual_nodes"]
    digests = [item["digest"] for item in virtual_nodes]
    index = bisect.bisect_left(digests, request_digest)
    if index == len(virtual_nodes):
        index = 0
    return virtual_nodes[index]


def validate_ring_and_assignments(
    ring: dict[str, Any],
    requests: list[dict[str, Any]],
    request_digests: list[str],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    errors: list[dict[str, Any]] = []
    state = ring["state"]
    event_seq = ring["event_seq"]
    base = ring["virtual_nodes_per_weight"]
    virtual_nodes = ring["virtual_nodes"]

    expected_total = sum(node["weight"] * base for node in ring["nodes"])
    if expected_total != ring["total_virtual_nodes"] or expected_total != len(virtual_nodes):
        errors.append(
            {
                "business_code": "E_WEIGHT_INVALID",
                "record_type": "ring",
                "state": state,
                "event_seq": event_seq,
                "expected_virtual_node_count": expected_total,
                "actual_virtual_node_count": len(virtual_nodes),
                "message": "weighted total virtual-node count mismatch",
            }
        )

    counts = Counter(item["node_id"] for item in virtual_nodes)
    for node in ring["nodes"]:
        expected = node["weight"] * base
        actual = counts.get(node["node_id"], 0)
        if actual != expected:
            errors.append(
                {
                    "business_code": "E_WEIGHT_INVALID",
                    "record_type": "virtual_node_allocation",
                    "state": state,
                    "event_seq": event_seq,
                    "node_id": node["node_id"],
                    "weight": node["weight"],
                    "virtual_nodes_per_weight": base,
                    "expected_virtual_node_count": expected,
                    "actual_virtual_node_count": actual,
                    "message": "node virtual-node allocation mismatch",
                }
            )
        expected_sequences = list(range(expected))
        actual_sequences = sorted(
            item["sequence"] for item in virtual_nodes if item["node_id"] == node["node_id"]
        )
        if actual_sequences != expected_sequences:
            errors.append(
                {
                    "business_code": "E_WEIGHT_INVALID",
                    "record_type": "virtual_node_allocation",
                    "state": state,
                    "event_seq": event_seq,
                    "node_id": node["node_id"],
                    "reason": "sequence_set_mismatch",
                    "message": "virtual-node sequence set does not match 0..count-1",
                }
            )

    seen_digests: set[str] = set()
    previous_digest = ""
    for index, vnode in enumerate(virtual_nodes):
        digest = vnode["digest"]
        if digest in seen_digests:
            errors.append(
                {
                    "business_code": "E_RING_MISMATCH",
                    "record_type": "virtual_node",
                    "state": state,
                    "event_seq": event_seq,
                    "digest": digest,
                    "node_id": vnode["node_id"],
                    "sequence": vnode["sequence"],
                    "reason": "duplicate_digest",
                    "message": "ring digest is not unique",
                }
            )
        seen_digests.add(digest)
        if index and digest < previous_digest:
            errors.append(
                {
                    "business_code": "E_RING_MISMATCH",
                    "record_type": "virtual_node",
                    "state": state,
                    "event_seq": event_seq,
                    "digest": digest,
                    "node_id": vnode["node_id"],
                    "sequence": vnode["sequence"],
                    "reason": "ring_not_sorted",
                    "message": "ring virtual nodes are not sorted",
                }
            )
        previous_digest = digest
        if vnode.get("expected_digest") != digest:
            errors.append(
                {
                    "business_code": "E_RING_MISMATCH",
                    "record_type": "virtual_node",
                    "state": state,
                    "event_seq": event_seq,
                    "digest": digest,
                    "node_id": vnode["node_id"],
                    "sequence": vnode["sequence"],
                    "vnode_key": vnode["vnode_key"],
                    "expected_digest": vnode.get("expected_digest"),
                    "reason": "digest_hash_mismatch",
                    "message": "virtual-node digest does not match its key",
                }
            )

    digests = [item["digest"] for item in virtual_nodes]
    binary_matches = 0
    linear_matches = 0
    for request, digest in zip(requests, request_digests):
        binary_index = bisect.bisect_left(digests, digest)
        if binary_index == len(virtual_nodes):
            binary_index = 0
        binary_vnode = virtual_nodes[binary_index]

        linear_vnode = None
        for candidate in virtual_nodes:
            if candidate["digest"] >= digest:
                linear_vnode = candidate
                break
        if linear_vnode is None:
            linear_vnode = virtual_nodes[0]
        if binary_vnode["digest"] == linear_vnode["digest"]:
            binary_matches += 1
        else:
            errors.append(
                {
                    "business_code": "E_RING_MISMATCH",
                    "record_type": "request_lookup",
                    "state": state,
                    "event_seq": event_seq,
                    "request_index": request["request_index"],
                    "request_key": request["request_key"],
                    "request_digest": digest,
                    "binary_successor_vnode_digest": binary_vnode["digest"],
                    "linear_successor_vnode_digest": linear_vnode["digest"],
                    "message": "binary successor lookup differs from linear scan",
                }
            )
        if linear_vnode is not None:
            linear_matches += 1

    summary = {
        "state": state,
        "event_seq": event_seq,
        "nodes": len(ring["nodes"]),
        "total_weight": ring["total_weight"],
        "virtual_nodes": len(virtual_nodes),
        "unique_virtual_node_digests": len(seen_digests),
        "requests_checked": len(requests),
        "binary_lookup_matches_linear": binary_matches,
        "linear_lookup_completed": linear_matches,
        "error_count": len(errors),
    }
    return errors, summary


class IntervalIndex:
    """Inclusive-end, exclusive-start digest interval membership index."""

    def __init__(self, intervals: Iterable[dict[str, Any]], hash_width_hex: int):
        self.hash_width_hex = hash_width_hex
        self.max_digest = "f" * hash_width_hex
        ranges: list[tuple[str, str]] = []
        for interval in intervals:
            start = interval["interval_start_exclusive"]
            end = interval["interval_end_inclusive"]
            if start < end:
                ranges.append((start, end))
            else:
                ranges.append((start, self.max_digest))
                ranges.append((MIN_DIGEST, end))
        ranges.sort(key=lambda item: (item[0], item[1]))
        merged: list[tuple[str, str]] = []
        for start, end in ranges:
            if not merged or start > merged[-1][1]:
                merged.append([start, end])  # type: ignore[arg-type]
            elif end > merged[-1][1]:
                merged[-1][1] = end
        self.ranges = [(start, end) for start, end in merged]
        self.starts = [start for start, _ in self.ranges]

    def contains(self, digest: str) -> bool:
        index = bisect.bisect_left(self.starts, digest) - 1
        if index < 0:
            return False
        return digest <= self.ranges[index][1]

    def as_records(self) -> list[dict[str, Any]]:
        return [
            {"interval_start_exclusive": start, "interval_end_inclusive": end}
            for start, end in self.ranges
        ]


def derive_moved_intervals(
    old_ring: dict[str, Any],
    new_ring: dict[str, Any],
) -> tuple[list[dict[str, Any]], IntervalIndex, dict[str, Any]]:
    old_vnodes = old_ring["virtual_nodes"]
    new_vnodes = new_ring["virtual_nodes"]
    old_by_digest = {item["digest"]: item for item in old_vnodes}
    new_by_digest = {item["digest"]: item for item in new_vnodes}

    changed_vnodes: list[dict[str, Any]] = []
    for index, vnode in enumerate(old_vnodes):
        if vnode["digest"] not in new_by_digest:
            previous = old_vnodes[index - 1]
            changed_vnodes.append(
                {
                    "side": "old_removed_vnode",
                    "vnode_digest": vnode["digest"],
                    "vnode_node_id": vnode["node_id"],
                    "vnode_sequence": vnode["sequence"],
                    "owner_node_id": vnode["node_id"],
                    "previous_vnode_digest": previous["digest"],
                    "interval_start_exclusive": previous["digest"],
                    "interval_end_inclusive": vnode["digest"],
                    "interval_wraps_boundary": index == 0,
                }
            )
    for index, vnode in enumerate(new_vnodes):
        if vnode["digest"] not in old_by_digest:
            previous = new_vnodes[index - 1]
            changed_vnodes.append(
                {
                    "side": "new_added_vnode",
                    "vnode_digest": vnode["digest"],
                    "vnode_node_id": vnode["node_id"],
                    "vnode_sequence": vnode["sequence"],
                    "owner_node_id": vnode["node_id"],
                    "previous_vnode_digest": previous["digest"],
                    "interval_start_exclusive": previous["digest"],
                    "interval_end_inclusive": vnode["digest"],
                    "interval_wraps_boundary": index == 0,
                }
            )

    changed_vnodes.sort(
        key=lambda item: (
            item["interval_start_exclusive"],
            item["interval_end_inclusive"],
            item["side"],
            item["vnode_digest"],
        )
    )
    index = IntervalIndex(changed_vnodes, new_ring["hash_width_hex"])
    summary = {
        "old_virtual_nodes": len(old_vnodes),
        "new_virtual_nodes": len(new_vnodes),
        "removed_virtual_nodes": sum(
            1 for item in old_vnodes if item["digest"] not in new_by_digest
        ),
        "added_virtual_nodes": sum(
            1 for item in new_vnodes if item["digest"] not in old_by_digest
        ),
        "changed_vnode_interval_count": len(changed_vnodes),
        "effective_moved_range_count": len(index.ranges),
    }
    return changed_vnodes, index, summary


def _destination_node(ring: dict[str, Any], node_id: str) -> dict[str, Any]:
    for node in ring["nodes"]:
        if node["node_id"] == node_id:
            return node
    return {"node_id": node_id, "region": "unknown", "weight": 0}


def _mapping_reason(
    event: dict[str, Any] | None,
    previous_node: str | None,
    hit_node: str,
    affected_by_moved_interval: bool | None,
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
    if event["op"] == "weight_change":
        if changed:
            return "weight_change_interval_shift"
        if affected_by_moved_interval:
            return "weight_change_recalculated_same_node"
        return "unchanged_outside_weight_moved_intervals"
    return "unknown_event_mapping"


def build_assignment_record(
    request: dict[str, Any],
    ring: dict[str, Any],
    request_digest: str,
    previous_record: dict[str, Any] | None,
    event: dict[str, Any] | None,
    affected_by_moved_interval: bool | None,
    reuse_previous_successor: bool = False,
) -> dict[str, Any]:
    previous_node = previous_record["hit_node"] if previous_record is not None else None
    if reuse_previous_successor:
        if previous_record is None:
            raise ValueError("reuse_previous_successor requires a previous record")
        successor = {
            "digest": previous_record["successor_vnode_digest"],
            "node_id": previous_record["successor_vnode_node_id"],
            "sequence": previous_record["successor_vnode_sequence"],
        }
    else:
        successor = locate_vnode(ring, request_digest)

    hit_node = successor["node_id"]
    destination = _destination_node(ring, hit_node)
    changed = previous_node is not None and hit_node != previous_node
    reason = _mapping_reason(event, previous_node, hit_node, affected_by_moved_interval)
    return {
        "event_seq": ring["event_seq"],
        "ring_state": ring["state"],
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
        "destination_node_region": destination["region"],
        "lookup_method": "bisect_left_clockwise_successor",
        "previous_hit_node": previous_node,
        "changed": changed,
        "trigger_event_seq": ring["event_seq"] if changed else None,
        "mapping_reason": reason,
        "destination_region_matches_request": destination["region"] == request["region"],
        "mapped_to_non_affine_node": changed and destination["region"] != request["region"],
    }


def _rate(numerator: int, denominator: int) -> float:
    if denominator == 0:
        return 0.0
    return numerator / denominator


def compute_affinity_stats(
    states: list[dict[str, Any]],
    state_assignments: list[list[dict[str, Any]]],
    requests: list[dict[str, Any]],
) -> dict[str, Any]:
    group_keys = sorted({(request["region"], request["zoom"]) for request in requests})
    initial_by_index = {
        record["request_index"]: record for record in state_assignments[0]
    }
    groups: list[dict[str, Any]] = []
    for region, zoom in group_keys:
        group_events: list[dict[str, Any]] = []
        for state_index in range(1, len(states)):
            previous_records = state_assignments[state_index - 1]
            current_records = state_assignments[state_index]
            total = 0
            before_hits = 0
            after_hits = 0
            local_hits = 0
            for previous, current in zip(previous_records, current_records):
                if current["region"] != region or current["zoom"] != zoom:
                    continue
                total += 1
                initial = initial_by_index[current["request_index"]]
                if previous["hit_node"] == initial["hit_node"]:
                    before_hits += 1
                if current["hit_node"] == initial["hit_node"]:
                    after_hits += 1
                if previous["hit_node"] == current["hit_node"]:
                    local_hits += 1
            if total == 0:
                continue
            before_rate = _rate(before_hits, total)
            after_rate = _rate(after_hits, total)
            local_after_rate = _rate(local_hits, total)
            state = states[state_index]
            group_events.append(
                {
                    "event_seq": state["event_seq"],
                    "op": state["event"]["op"],
                    "total_requests": total,
                    "cumulative_vs_initial": {
                        "before_affinity_hits": before_hits,
                        "before_affinity_hit_rate": before_rate,
                        "before_origin_requests": total - before_hits,
                        "before_origin_amplification": _rate(total - before_hits, total),
                        "after_affinity_hits": after_hits,
                        "after_affinity_hit_rate": after_rate,
                        "after_origin_requests": total - after_hits,
                        "after_origin_amplification": _rate(total - after_hits, total),
                        "affinity_hit_rate_delta": after_rate - before_rate,
                        "origin_request_delta": (total - after_hits) - (total - before_hits),
                        "origin_amplification_delta": _rate(total - after_hits, total)
                        - _rate(total - before_hits, total),
                    },
                    "local_adjustment": {
                        "before_affinity_hits": total,
                        "before_affinity_hit_rate": 1.0,
                        "before_origin_requests": 0,
                        "before_origin_amplification": 0.0,
                        "after_affinity_hits": local_hits,
                        "after_affinity_hit_rate": local_after_rate,
                        "after_origin_requests": total - local_hits,
                        "after_origin_amplification": _rate(total - local_hits, total),
                        "affinity_hit_rate_delta": local_after_rate - 1.0,
                        "origin_request_delta": total - local_hits,
                        "origin_amplification_delta": _rate(total - local_hits, total),
                        "remapped_requests": total - local_hits,
                    },
                }
            )
        groups.append(
            {
                "region": region,
                "zoom": zoom,
                "total_requests": sum(
                    1 for request in requests if request["region"] == region and request["zoom"] == zoom
                ),
                "events": group_events,
            }
        )

    summary_by_event: list[dict[str, Any]] = []
    total_requests = len(requests)
    for state_index in range(1, len(states)):
        previous_records = state_assignments[state_index - 1]
        current_records = state_assignments[state_index]
        before_hits = 0
        after_hits = 0
        local_hits = 0
        for previous, current in zip(previous_records, current_records):
            initial = initial_by_index[current["request_index"]]
            if previous["hit_node"] == initial["hit_node"]:
                before_hits += 1
            if current["hit_node"] == initial["hit_node"]:
                after_hits += 1
            if previous["hit_node"] == current["hit_node"]:
                local_hits += 1
        state = states[state_index]
        summary_by_event.append(
            {
                "event_seq": state["event_seq"],
                "op": state["event"]["op"],
                "total_requests": total_requests,
                "before_affinity_hits": before_hits,
                "before_affinity_hit_rate": _rate(before_hits, total_requests),
                "after_affinity_hits": after_hits,
                "after_affinity_hit_rate": _rate(after_hits, total_requests),
                "affinity_hit_rate_delta": _rate(after_hits, total_requests)
                - _rate(before_hits, total_requests),
                "before_origin_requests": total_requests - before_hits,
                "after_origin_requests": total_requests - after_hits,
                "origin_request_delta": before_hits - after_hits,
                "before_origin_amplification": _rate(total_requests - before_hits, total_requests),
                "after_origin_amplification": _rate(total_requests - after_hits, total_requests),
                "origin_amplification_delta": _rate(total_requests - after_hits, total_requests)
                - _rate(total_requests - before_hits, total_requests),
                "event_local_affinity_hits": local_hits,
                "event_local_affinity_hit_rate": _rate(local_hits, total_requests),
                "event_local_remapped_requests": total_requests - local_hits,
            }
        )
    return {
        "schema_version": SCHEMA_VERSION,
        "baseline": "initial_ring",
        "denominator_policy": (
            "Each region+zoom group and each event summary uses the same fixed request "
            "denominator for before, after and local comparisons."
        ),
        "groups": groups,
        "summary_by_event": summary_by_event,
    }


def compute_ledger(
    states: list[dict[str, Any]],
    rings: list[dict[str, Any]],
    state_assignments: list[list[dict[str, Any]]],
) -> dict[str, Any]:
    ledger_states: list[dict[str, Any]] = []
    for state_index, state in enumerate(states):
        ring = rings[state_index]
        assignments = state_assignments[state_index]
        total_requests = len(assignments)
        total_bytes = sum(record["bytes_estimate"] for record in assignments)
        total_weight = ring["total_weight"]
        node_meta = {node["node_id"]: node for node in ring["nodes"]}
        node_counts = Counter(record["hit_node"] for record in assignments)
        node_bytes = defaultdict(int)
        for record in assignments:
            node_bytes[record["hit_node"]] += record["bytes_estimate"]

        overall_nodes: list[dict[str, Any]] = []
        for node_id in sorted(node_meta):
            node = node_meta[node_id]
            count = node_counts.get(node_id, 0)
            byte_count = node_bytes.get(node_id, 0)
            capacity_share = node["weight"] / total_weight
            request_share = _rate(count, total_requests)
            byte_share = _rate(byte_count, total_bytes)
            overall_nodes.append(
                {
                    "node_id": node_id,
                    "node_region": node["region"],
                    "weight": node["weight"],
                    "capacity_share": capacity_share,
                    "request_count": count,
                    "request_share": request_share,
                    "request_share_deviation_from_capacity": request_share - capacity_share,
                    "bytes_estimate": byte_count,
                    "byte_share": byte_share,
                    "byte_share_deviation_from_capacity": byte_share - capacity_share,
                }
            )

        grouped: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
        for record in assignments:
            grouped[(record["region"], record["zoom"])].append(record)
        groups: list[dict[str, Any]] = []
        for (region, zoom) in sorted(grouped):
            group_records = grouped[(region, zoom)]
            group_total = len(group_records)
            group_total_bytes = sum(record["bytes_estimate"] for record in group_records)
            group_node_counts = Counter(record["hit_node"] for record in group_records)
            group_node_bytes = defaultdict(int)
            for record in group_records:
                group_node_bytes[record["hit_node"]] += record["bytes_estimate"]
            rows: list[dict[str, Any]] = []
            for node_id in sorted(node_meta):
                node = node_meta[node_id]
                count = group_node_counts.get(node_id, 0)
                byte_count = group_node_bytes.get(node_id, 0)
                capacity_share = node["weight"] / total_weight
                request_share = _rate(count, group_total)
                byte_share = _rate(byte_count, group_total_bytes)
                rows.append(
                    {
                        "node_id": node_id,
                        "node_region": node["region"],
                        "weight": node["weight"],
                        "capacity_share": capacity_share,
                        "request_count": count,
                        "request_share": request_share,
                        "request_share_deviation_from_capacity": request_share - capacity_share,
                        "bytes_estimate": byte_count,
                        "byte_share": byte_share,
                        "byte_share_deviation_from_capacity": byte_share - capacity_share,
                    }
                )
            max_request_row = max(
                rows,
                key=lambda item: (
                    abs(item["request_share_deviation_from_capacity"]),
                    item["node_id"],
                ),
            )
            max_byte_row = max(
                rows,
                key=lambda item: (
                    abs(item["byte_share_deviation_from_capacity"]),
                    item["node_id"],
                ),
            )
            groups.append(
                {
                    "region": region,
                    "zoom": zoom,
                    "total_requests": group_total,
                    "total_bytes_estimate": group_total_bytes,
                    "nodes": rows,
                    "max_abs_request_share_deviation": {
                        **max_request_row,
                        "region": region,
                        "zoom": zoom,
                        "absolute_deviation": abs(
                            max_request_row["request_share_deviation_from_capacity"]
                        ),
                    },
                    "max_abs_byte_share_deviation": {
                        **max_byte_row,
                        "region": region,
                        "zoom": zoom,
                        "absolute_deviation": abs(
                            max_byte_row["byte_share_deviation_from_capacity"]
                        ),
                    },
                }
            )

        all_group_rows = [
            (group, row)
            for group in groups
            for row in group["nodes"]
        ]
        max_request_group_row = max(
            all_group_rows,
            key=lambda item: (
                abs(item[1]["request_share_deviation_from_capacity"]),
                item[1]["node_id"],
                item[0]["region"],
                item[0]["zoom"],
            ),
        )
        max_byte_group_row = max(
            all_group_rows,
            key=lambda item: (
                abs(item[1]["byte_share_deviation_from_capacity"]),
                item[1]["node_id"],
                item[0]["region"],
                item[0]["zoom"],
            ),
        )
        max_request_group, max_request_row = max_request_group_row
        max_byte_group, max_byte_row = max_byte_group_row
        ledger_states.append(
            {
                "event_seq": state["event_seq"],
                "ring_state": state["state"],
                "total_requests": total_requests,
                "total_bytes_estimate": total_bytes,
                "overall_nodes": overall_nodes,
                "groups": groups,
                "max_abs_request_share_deviation": {
                    **max_request_row,
                    "region": max_request_group["region"],
                    "zoom": max_request_group["zoom"],
                    "absolute_deviation": abs(
                        max_request_row["request_share_deviation_from_capacity"]
                    ),
                },
                "max_abs_byte_share_deviation": {
                    **max_byte_row,
                    "region": max_byte_group["region"],
                    "zoom": max_byte_group["zoom"],
                    "absolute_deviation": abs(
                        max_byte_row["byte_share_deviation_from_capacity"]
                    ),
                },
            }
        )
    return {
        "schema_version": SCHEMA_VERSION,
        "definitions": {
            "capacity_share": "node.weight / sum(active node weights) for the same ring state",
            "request_share": "node request count / group request count",
            "byte_share": "node estimated bytes / group estimated bytes",
            "deviation": "actual share minus capacity share",
            "max_deviation": "maximum absolute request-share deviation across all region+zoom groups",
        },
        "states": ledger_states,
        "final_max_abs_request_share_deviation": ledger_states[-1][
            "max_abs_request_share_deviation"
        ],
        "final_max_abs_byte_share_deviation": ledger_states[-1][
            "max_abs_byte_share_deviation"
        ],
    }


def compute_remaps(
    state_assignments: list[list[dict[str, Any]]],
    states: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    remaps: list[dict[str, Any]] = []
    summaries: list[dict[str, Any]] = []
    for state_index in range(1, len(states)):
        state = states[state_index]
        event = state["event"]
        previous_records = state_assignments[state_index - 1]
        current_records = state_assignments[state_index]
        by_reason: Counter[str] = Counter()
        by_transition: Counter[tuple[str, str]] = Counter()
        event_remaps: list[dict[str, Any]] = []
        deleted_source_count = 0
        added_absorbed_count = 0
        non_affine_count = 0
        for previous, current in zip(previous_records, current_records):
            if not current["changed"]:
                continue
            record = {
                "event_seq": state["event_seq"],
                "op": event["op"],
                "trigger_event_seq": state["event_seq"],
                "request_index": current["request_index"],
                "request_key": current["request_key"],
                "region": current["region"],
                "zoom": current["zoom"],
                "request_digest": current["request_digest"],
                "from_node": previous["hit_node"],
                "to_node": current["hit_node"],
                "from_vnode_digest": previous["successor_vnode_digest"],
                "to_vnode_digest": current["successor_vnode_digest"],
                "mapping_reason": current["mapping_reason"],
                "cache_affinity_preserved": False,
                "destination_node_region": current["destination_node_region"],
                "destination_region_matches_request": current[
                    "destination_region_matches_request"
                ],
                "mapped_to_non_affine_node": current["mapped_to_non_affine_node"],
            }
            event_remaps.append(record)
            remaps.append(record)
            by_reason[current["mapping_reason"]] += 1
            by_transition[(previous["hit_node"], current["hit_node"])] += 1
            if current["mapping_reason"] == "source_node_deleted":
                deleted_source_count += 1
            if current["mapping_reason"] == "added_node_absorbs_interval":
                added_absorbed_count += 1
            if current["mapped_to_non_affine_node"]:
                non_affine_count += 1

        deleted_expected = None
        deletion_accounting_ok = None
        if event["op"] == "remove_node":
            deleted_expected = sum(
                1 for record in previous_records if record["hit_node"] == event["node_id"]
            )
            deletion_accounting_ok = deleted_source_count == deleted_expected

        summaries.append(
            {
                "event_seq": state["event_seq"],
                "op": event["op"],
                "node_id": event["node_id"],
                "total_requests": len(current_records),
                "remapped_requests": len(event_remaps),
                "cache_affinity_hits": len(current_records) - len(event_remaps),
                "cache_affinity_loss_rate": _rate(len(event_remaps), len(current_records)),
                "mapped_to_non_affine_node_count": non_affine_count,
                "by_reason": dict(sorted(by_reason.items())),
                "top_transitions": [
                    {"from_node": source, "to_node": target, "request_count": count}
                    for (source, target), count in sorted(
                        by_transition.items(), key=lambda item: (-item[1], item[0])
                    )[:10]
                ],
                "deleted_node_id": event["node_id"] if event["op"] == "remove_node" else None,
                "deleted_node_request_count_before_event": deleted_expected,
                "deleted_node_transferred_count": deleted_source_count,
                "deleted_node_accounting_ok": deletion_accounting_ok,
                "added_node_id": event["node_id"] if event["op"] == "add_node" else None,
                "added_node_absorbed_requests": added_absorbed_count,
            }
        )
    summary = {
        "schema_version": SCHEMA_VERSION,
        "total_remapped_records": len(remaps),
        "by_event": summaries,
    }
    return remaps, summary


def _check_full_incremental_equality(
    full_records: list[dict[str, Any]],
    incremental_records: list[dict[str, Any]],
    event_seq: int,
) -> list[dict[str, Any]]:
    mismatches: list[dict[str, Any]] = []
    for full, incremental in zip(full_records, incremental_records):
        if full == incremental:
            continue
        differing_fields = sorted(
            key
            for key in set(full) | set(incremental)
            if full.get(key) != incremental.get(key)
        )
        mismatches.append(
            {
                "business_code": "E_INCREMENTAL_MISMATCH",
                "record_type": "request_assignment",
                "event_seq": event_seq,
                "request_index": full.get("request_index"),
                "request_key": full.get("request_key"),
                "differing_fields": differing_fields,
                "incremental": {key: incremental.get(key) for key in differing_fields},
                "full_rebuild": {key: full.get(key) for key in differing_fields},
            }
        )
    if len(full_records) != len(incremental_records):
        mismatches.append(
            {
                "business_code": "E_INCREMENTAL_MISMATCH",
                "record_type": "assignment_count",
                "event_seq": event_seq,
                "full_rebuild_count": len(full_records),
                "incremental_count": len(incremental_records),
            }
        )
    return mismatches


def run_simulation(
    nodes_path: Path,
    requests_path: Path,
    events_path: Path,
    output_dir: Path,
    config_path: Path | None = None,
) -> dict[str, Any]:
    prepare_output_dir(output_dir)
    try:
        config, base_nodes = load_nodes(nodes_path, config_path)
        requests = load_requests(requests_path)
        events = load_events(events_path)
        if not requests:
            raise SimulationInputError(
                "E_RING_MISMATCH",
                "request list must not be empty",
                {"record_type": "request"},
            )
        state_specs = apply_events(base_nodes, events)
        rings: list[dict[str, Any]] = []
        for state in state_specs:
            rings.append(
                build_ring(
                    state["nodes"],
                    config,
                    state["state"],
                    state["event_seq"],
                    state["event"],
                )
            )
    except SimulationInputError as exc:
        return _write_failed_run(
            output_dir,
            exc.business_code,
            exc.message,
            [{**exc.record, "business_code": exc.business_code, "message": exc.message}],
        )
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        return _write_failed_run(
            output_dir,
            "E_RING_MISMATCH",
            "unable to parse simulator inputs",
            [
                {
                    "business_code": "E_RING_MISMATCH",
                    "record_type": "input",
                    "message": str(exc),
                }
            ],
        )

    request_digests = [
        _hash_digest(request["request_key"], config["hash_algorithm"])
        for request in requests
    ]
    all_errors: list[dict[str, Any]] = []
    ring_checks: list[dict[str, Any]] = []
    for ring in rings:
        errors, summary = validate_ring_and_assignments(ring, requests, request_digests)
        ring_checks.append(summary)
        all_errors.extend(errors)
    if all_errors:
        business_code = next(
            (
                error["business_code"]
                for error in all_errors
                if error["business_code"] == "E_WEIGHT_INVALID"
            ),
            "E_RING_MISMATCH",
        )
        return _write_failed_run(
            output_dir,
            business_code,
            "ring or request self-check failed; downstream summaries were not generated",
            all_errors,
            ring_checks=ring_checks,
        )

    incremental_dir = output_dir / "incremental"
    incremental_dir.mkdir(parents=True, exist_ok=True)

    ring_files: list[str] = []
    state_assignments: list[list[dict[str, Any]]] = []
    assignment_files: list[str] = []
    incremental_checks: list[dict[str, Any]] = []
    incremental_files: list[str] = []

    initial_records = [
        build_assignment_record(
            request,
            rings[0],
            request_digests[index],
            previous_record=None,
            event=None,
            affected_by_moved_interval=None,
        )
        for index, request in enumerate(requests)
    ]
    state_assignments.append(initial_records)
    initial_ring_file = f"ring_{state_specs[0]['state']}.json"
    write_json(output_dir / initial_ring_file, rings[0])
    ring_files.append(initial_ring_file)
    initial_assignment_file = f"assignments_{state_specs[0]['state']}.jsonl"
    write_jsonl(output_dir / initial_assignment_file, initial_records)
    assignment_files.append(initial_assignment_file)

    for state_index in range(1, len(state_specs)):
        state = state_specs[state_index]
        ring = rings[state_index]
        previous_ring = rings[state_index - 1]
        previous_records = state_assignments[state_index - 1]
        event = state["event"]

        ring_file = f"ring_{state['state']}.json"
        write_json(output_dir / ring_file, ring)
        ring_files.append(ring_file)

        moved_intervals: list[dict[str, Any]] = []
        interval_index: IntervalIndex | None = None
        interval_summary: dict[str, Any] | None = None
        if event["op"] == "weight_change":
            moved_intervals, interval_index, interval_summary = derive_moved_intervals(
                previous_ring, ring
            )

        def affected_by_moved_interval(digest: str) -> bool | None:
            if interval_index is None:
                return None
            return interval_index.contains(digest)

        full_records = [
            build_assignment_record(
                request,
                ring,
                request_digests[index],
                previous_record=previous_records[index],
                event=event,
                affected_by_moved_interval=affected_by_moved_interval(request_digests[index]),
            )
            for index, request in enumerate(requests)
        ]

        if event["op"] == "weight_change":
            assert interval_index is not None
            assert interval_summary is not None
            affected_indices = [
                index
                for index, digest in enumerate(request_digests)
                if interval_index.contains(digest)
            ]
            incremental_records = [
                build_assignment_record(
                    request,
                    ring,
                    request_digests[index],
                    previous_record=previous_records[index],
                    event=event,
                    affected_by_moved_interval=interval_index.contains(request_digests[index]),
                    reuse_previous_successor=not interval_index.contains(request_digests[index]),
                )
                for index, request in enumerate(requests)
            ]
            mismatches = _check_full_incremental_equality(
                full_records, incremental_records, event["event_seq"]
            )
            if mismatches:
                return _write_failed_run(
                    output_dir,
                    "E_INCREMENTAL_MISMATCH",
                    "incremental remap differs from independent full rebuild",
                    mismatches,
                    ring_checks=ring_checks,
                )
            recalculated_file = f"incremental/event_{event['event_seq']:03d}_recalculated.jsonl"
            write_jsonl(
                output_dir / recalculated_file,
                [incremental_records[index] for index in affected_indices],
            )
            incremental_all_file = (
                f"incremental/event_{event['event_seq']:03d}_incremental_assignments.jsonl"
            )
            full_file = f"incremental/event_{event['event_seq']:03d}_full_assignments.jsonl"
            write_jsonl(output_dir / incremental_all_file, incremental_records)
            write_jsonl(output_dir / full_file, full_records)
            check_file = f"incremental/event_{event['event_seq']:03d}_check.json"
            check = {
                "schema_version": SCHEMA_VERSION,
                "event_seq": event["event_seq"],
                "op": event["op"],
                "node_id": event["node_id"],
                "strategy": "weight_delta_moved_interval_incremental",
                "total_request_count": len(requests),
                "covered_request_count": len(affected_indices),
                "uncovered_reused_request_count": len(requests) - len(affected_indices),
                "coverage_ratio": _rate(len(affected_indices), len(requests)),
                "moved_interval_summary": interval_summary,
                "moved_intervals": moved_intervals,
                "effective_moved_ranges": interval_index.as_records(),
                "full_rebuild_comparison": {
                    "requests_compared": len(full_records),
                    "equal_count": len(full_records) - len(mismatches),
                    "mismatch_count": len(mismatches),
                    "all_fields_equal": not mismatches,
                },
                "recalculated_assignment_file": recalculated_file,
                "incremental_assignment_file": incremental_all_file,
                "full_rebuild_assignment_file": full_file,
            }
            write_json(output_dir / check_file, check)
            incremental_files.extend(
                [recalculated_file, incremental_all_file, full_file, check_file]
            )
            incremental_checks.append(
                {
                    "event_seq": event["event_seq"],
                    "covered_request_count": len(affected_indices),
                    "total_request_count": len(requests),
                    "all_fields_equal": True,
                    "check_file": check_file,
                }
            )
            selected_records = incremental_records
        else:
            selected_records = full_records

        state_assignments.append(selected_records)
        assignment_file = f"assignments_{state['state']}.jsonl"
        write_jsonl(output_dir / assignment_file, selected_records)
        assignment_files.append(assignment_file)

    affinity_stats = compute_affinity_stats(state_specs, state_assignments, requests)
    ledger = compute_ledger(state_specs, rings, state_assignments)
    remaps, remap_summary = compute_remaps(state_assignments, state_specs)

    write_jsonl(output_dir / "remaps.jsonl", remaps)
    write_json(output_dir / "affinity_stats.json", affinity_stats)
    write_json(output_dir / "ledger.json", ledger)
    write_json(output_dir / "remap_summary.json", remap_summary)

    self_check = {
        "schema_version": SCHEMA_VERSION,
        "status": "ok",
        "business_code": None,
        "checks": {
            "ring_states_checked": len(ring_checks),
            "request_lookups_checked": sum(item["requests_checked"] for item in ring_checks),
            "all_weighted_virtual_node_counts_valid": True,
            "all_virtual_node_digests_unique": True,
            "all_binary_successors_match_linear_scan": True,
        },
        "ring_states": ring_checks,
        "errors": [],
    }
    write_json(output_dir / "self_check.json", self_check)

    total_remaps = len(remaps)
    final_ledger = ledger["states"][-1]
    run_summary = {
        "schema_version": SCHEMA_VERSION,
        "status": "ok",
        "hash_algorithm": config["hash_algorithm"],
        "virtual_nodes_per_weight": config["virtual_nodes_per_weight"],
        "base_node_count": len(base_nodes),
        "event_count": len(events),
        "request_count": len(requests),
        "ring_state_count": len(ring_files),
        "total_remapped_records": total_remaps,
        "incremental_checks": incremental_checks,
        "final_max_abs_request_share_deviation": final_ledger[
            "max_abs_request_share_deviation"
        ],
        "final_max_abs_byte_share_deviation": final_ledger[
            "max_abs_byte_share_deviation"
        ],
        "files": {
            "initial_ring": initial_ring_file,
            "initial_assignments": initial_assignment_file,
            "ring_files": ring_files,
            "assignment_files": assignment_files,
            "remaps": "remaps.jsonl",
            "affinity_stats": "affinity_stats.json",
            "ledger": "ledger.json",
            "self_check": "self_check.json",
            "incremental_files": incremental_files,
        },
    }
    write_json(output_dir / "run_summary.json", run_summary)

    states_manifest = [
        {
            "event_seq": state_specs[index]["event_seq"],
            "state": state_specs[index]["state"],
            "ring_file": ring_files[index],
            "assignment_file": assignment_files[index],
            "event": state_specs[index]["event"],
        }
        for index in range(len(state_specs))
    ]
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "status": "ok",
        "config": config,
        "counts": {
            "base_nodes": len(base_nodes),
            "events": len(events),
            "requests": len(requests),
            "ring_states": len(states_manifest),
            "remaps": total_remaps,
        },
        "states": states_manifest,
        "incremental_checks": incremental_checks,
        "files": {},
    }
    generated_files = sorted(
        set(
            ring_files
            + assignment_files
            + incremental_files
            + [
                "run_summary.json",
                "self_check.json",
                "affinity_stats.json",
                "ledger.json",
                "remaps.jsonl",
                "remap_summary.json",
            ]
        )
    )
    for relative in generated_files:
        manifest["files"][relative] = sha256_file(output_dir / relative)
    write_json(output_dir / "manifest.json", manifest)
    return manifest


def _write_failed_run(
    output_dir: Path,
    business_code: str,
    message: str,
    errors: list[dict[str, Any]],
    ring_checks: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    self_check = {
        "schema_version": SCHEMA_VERSION,
        "status": "failed",
        "business_code": business_code,
        "message": message,
        "checks": {
            "ring_states_checked": len(ring_checks or []),
            "request_lookups_checked": sum(
                item.get("requests_checked", 0) for item in (ring_checks or [])
            ),
        },
        "ring_states": ring_checks or [],
        "errors": errors,
    }
    write_json(output_dir / "self_check.json", self_check)
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "status": "failed",
        "business_code": business_code,
        "message": message,
        "self_check_file": "self_check.json",
        "error_count": len(errors),
        "files": {"self_check.json": sha256_file(output_dir / "self_check.json")},
    }
    write_json(output_dir / "manifest.json", manifest)
    return manifest


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Build a deterministic weighted consistent-hash ring and simulate tile request remapping."
    )
    parser.add_argument(
        "paths",
        nargs="*",
        metavar="PATH",
        help="Optional positional form: NODES REQUESTS EVENTS OUTPUT_DIR",
    )
    parser.add_argument("--nodes", type=Path, help="Node/capacity JSON input")
    parser.add_argument("--requests", type=Path, help="Tile request JSON input")
    parser.add_argument("--events", type=Path, help="Node add/remove/weight event JSON input")
    parser.add_argument("--config", type=Path, help="Optional ring configuration JSON")
    parser.add_argument("--output-dir", type=Path, help="Output directory")
    return parser


def _resolve_cli_paths(args: argparse.Namespace, parser: argparse.ArgumentParser) -> tuple[Path, Path, Path, Path]:
    nodes = args.nodes
    requests = args.requests
    events = args.events
    output_dir = args.output_dir
    if args.paths:
        if len(args.paths) != 4:
            parser.error("positional form requires exactly NODES REQUESTS EVENTS OUTPUT_DIR")
        positional_nodes, positional_requests, positional_events, positional_output = args.paths
        nodes = nodes or Path(positional_nodes)
        requests = requests or Path(positional_requests)
        events = events or Path(positional_events)
        output_dir = output_dir or Path(positional_output)
    missing = [
        name
        for name, value in (
            ("--nodes", nodes),
            ("--requests", requests),
            ("--events", events),
            ("--output-dir", output_dir),
        )
        if value is None
    ]
    if missing:
        parser.error("missing required arguments: " + ", ".join(missing))
    return nodes, requests, events, output_dir


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    nodes, requests, events, output_dir = _resolve_cli_paths(args, parser)
    manifest = run_simulation(
        nodes_path=nodes,
        requests_path=requests,
        events_path=events,
        output_dir=output_dir,
        config_path=args.config,
    )
    summary = {
        "status": manifest["status"],
        "output_dir": str(output_dir),
        "manifest": str(output_dir / "manifest.json"),
    }
    if manifest["status"] != "ok":
        summary["business_code"] = manifest.get("business_code")
        print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
        return 2
    summary["counts"] = manifest["counts"]
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
