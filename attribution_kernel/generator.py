"""Deterministic sample-data generator (standard library only)."""

from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .common import clamp, sha256_file, write_json, write_jsonl
from .topology import (
    ROLE_FORWARD_PROXY,
    ROLE_JOB_QUEUE,
    ROLE_REVERSE_PROXY,
    ROLE_TEACHER,
    parse_topology,
    build_path_mapping,
)

DEFAULT_SEED = 20261203
DEFAULT_REQUEST_COUNT = 32
DEFAULT_TEACHER_COUNT = 6
HORIZON_MS = 84000
HEALTH_INTERVAL_MS = 1000

POLICY_FILENAME = "policy.json"
TOPOLOGY_FILENAME = "topology.json"
REQUESTS_FILENAME = "requests.jsonl"
EVENTS_FILENAME = "connection_events.jsonl"
HEALTH_FILENAME = "health_samples.jsonl"
INTERRUPTIONS_FILENAME = "interruptions.jsonl"
MANIFEST_FILENAME = "manifest.json"


def default_policy(seed: int = DEFAULT_SEED, request_count: int = DEFAULT_REQUEST_COUNT) -> dict[str, Any]:
    return {
        "schema": "reading-platform-attribution-policy/v1",
        "policy_version": "policy-seed-20261203-v1",
        "seed": seed,
        "request_count": request_count,
        "time_unit": "logical_millisecond",
        "window_ms": 4000,
        "window_step_ms": 1000,
        "health_threshold": 0.75,
        "min_degraded_duration_ms": 1000,
        "overlap_weight": 0.6,
        "drop_weight": 0.4,
        "health_sample_interval_ms": HEALTH_INTERVAL_MS,
        "slow_latency_threshold_ms": 1800,
        "history_retention": {
            "mode": "append_only",
            "keep_all_run_records": True,
            "snapshot_per_run": True,
            "overwrite_history": False,
            "trace_pre_interruption_state": True,
        },
        "directions": ["uplink", "downlink"],
    }


def build_sample_topology(seed: int, teacher_count: int = DEFAULT_TEACHER_COUNT) -> dict[str, Any]:
    rng = random.Random(seed + 101)
    nodes: list[dict[str, Any]] = [
        {
            "id": "forward-proxy-a",
            "role": ROLE_FORWARD_PROXY,
            "name": "正向代理 A（晚间主出口）",
            "address": "10.20.1.10",
            "port": 8080,
        },
        {
            "id": "reverse-proxy-a",
            "role": ROLE_REVERSE_PROXY,
            "name": "反向代理 A（服务入口）",
            "address": "10.20.2.20",
            "port": 8443,
        },
        {
            "id": "job-queue-primary",
            "role": ROLE_JOB_QUEUE,
            "name": "朗读作业队列主节点",
            "address": "10.20.3.30",
            "port": 6379,
        },
    ]
    for index in range(1, teacher_count + 1):
        teacher_id = f"T{index:02d}"
        nodes.append(
            {
                "id": f"teacher-{teacher_id}",
                "role": ROLE_TEACHER,
                "name": f"教师端 {teacher_id}",
                "address": f"10.20.0.{10 + index}",
                "port": 40000 + index * 13,
            }
        )

    edges: list[dict[str, Any]] = []
    for index in range(1, teacher_count + 1):
        teacher_id = f"T{index:02d}"
        edges.append(
            {
                "id": f"e-up-{teacher_id}-fp",
                "source": f"teacher-{teacher_id}",
                "target": "forward-proxy-a",
                "direction": "uplink",
                "base_latency_ms": rng.randint(6, 14),
                "bandwidth_mbps": 100,
                "segment_role": "teacher_to_forward_proxy",
            }
        )
        edges.append(
            {
                "id": f"e-down-fp-{teacher_id}",
                "source": "forward-proxy-a",
                "target": f"teacher-{teacher_id}",
                "direction": "downlink",
                "base_latency_ms": rng.randint(6, 14),
                "bandwidth_mbps": 100,
                "segment_role": "forward_proxy_to_teacher",
            }
        )

    edges.extend(
        [
            {
                "id": "e-up-fp-rp",
                "source": "forward-proxy-a",
                "target": "reverse-proxy-a",
                "direction": "uplink",
                "base_latency_ms": 12,
                "bandwidth_mbps": 200,
                "segment_role": "forward_proxy_egress",
                "operational_name": "正向代理出口→反向代理入口",
            },
            {
                "id": "e-up-rp-q",
                "source": "reverse-proxy-a",
                "target": "job-queue-primary",
                "direction": "uplink",
                "base_latency_ms": 18,
                "bandwidth_mbps": 100,
                "segment_role": "reverse_proxy_to_queue_write",
                "operational_name": "反向代理→作业队列写入段",
            },
            {
                "id": "e-down-q-rp",
                "source": "job-queue-primary",
                "target": "reverse-proxy-a",
                "direction": "downlink",
                "base_latency_ms": 18,
                "bandwidth_mbps": 100,
                "segment_role": "queue_answer_to_reverse_proxy",
                "operational_name": "作业队列应答→反向代理",
            },
            {
                "id": "e-down-rp-fp",
                "source": "reverse-proxy-a",
                "target": "forward-proxy-a",
                "direction": "downlink",
                "base_latency_ms": 12,
                "bandwidth_mbps": 200,
                "segment_role": "reverse_proxy_answer_egress",
                "operational_name": "反向代理应答→正向代理",
            },
        ]
    )

    return {
        "schema": "reading-platform-topology/v1",
        "topology_version": f"GSB-TOPO-{seed}-v1",
        "generator": KERNEL_GENERATOR,
        "seed": seed,
        "description": "确定性朗读上传两级代理与作业队列拓扑",
        "nodes": nodes,
        "edges": edges,
    }


KERNEL_GENERATOR = "reading-upload-attribution-kernel.generator/v1"


DEGRADED_BURSTS = [
    {
        "edge_id": "e-up-fp-rp",
        "start_ms": 12000,
        "end_ms": 21000,
        "health": 0.46,
        "loss_rate": 0.14,
        "label": "正向代理出口突发拥塞/丢弃",
    },
    {
        "edge_id": "e-down-rp-fp",
        "start_ms": 35000,
        "end_ms": 44000,
        "health": 0.52,
        "loss_rate": 0.10,
        "label": "反向代理下行应答受阻",
    },
    {
        "edge_id": "e-up-rp-q",
        "start_ms": 60000,
        "end_ms": 66000,
        "health": 0.66,
        "loss_rate": 0.07,
        "label": "队列写入段健康劣化",
    },
]


def _build_health_samples(topology: dict[str, Any], seed: int) -> list[dict[str, Any]]:
    rng = random.Random(seed + 202)
    samples: list[dict[str, Any]] = []
    edge_ids = sorted(edge["id"] for edge in topology["edges"])
    for edge_index, edge_id in enumerate(edge_ids):
        bursts = [burst for burst in DEGRADED_BURSTS if burst["edge_id"] == edge_id]
        for time_ms in range(0, HORIZON_MS + 1, HEALTH_INTERVAL_MS):
            active = next(
                (burst for burst in bursts if burst["start_ms"] <= time_ms <= burst["end_ms"]),
                None,
            )
            if active is not None:
                health = clamp(active["health"] + rng.uniform(-0.04, 0.04), 0.25, 0.74)
                loss_rate = clamp(
                    active["loss_rate"] + rng.uniform(-0.015, 0.025), 0.02, 0.35
                )
                sample_kind = "burst"
            else:
                health = clamp(0.965 + rng.uniform(-0.018, 0.018), 0.92, 0.995)
                loss_rate = clamp(rng.uniform(0.0, 0.003), 0.0, 0.01)
                sample_kind = "normal"
            samples.append(
                {
                    "sample_id": f"HS-{edge_index + 1:02d}-{time_ms:06d}",
                    "edge_id": edge_id,
                    "time_ms": time_ms,
                    "health": round(health, 6),
                    "loss_rate": round(loss_rate, 6),
                    "sample_kind": sample_kind,
                }
            )
    samples.sort(key=lambda row: (row["edge_id"], int(row["time_ms"]), row["sample_id"]))
    return samples


def _health_at(
    health_by_edge: dict[str, list[dict[str, Any]]], edge_id: str, time_ms: int
) -> dict[str, Any]:
    samples = health_by_edge.get(edge_id, [])
    if not samples:
        return {"health": 0.98, "loss_rate": 0.0}
    current = samples[0]
    for sample in samples:
        if int(sample["time_ms"]) <= time_ms:
            current = sample
        else:
            break
    return current


def _owner_node(edge: dict[str, Any], topology_obj: Any) -> str:
    for candidate in (edge["source"], edge["target"]):
        role = topology_obj.nodes[candidate]["role"]
        if role in {ROLE_FORWARD_PROXY, ROLE_REVERSE_PROXY}:
            return str(candidate)
    return str(edge["source"])


def _build_requests(seed: int, request_count: int, teacher_count: int) -> list[dict[str, Any]]:
    rng = random.Random(seed + 1)
    base_clock = datetime(2026, 12, 3, 18, 0, 0, tzinfo=timezone(timedelta(hours=8)))
    requests: list[dict[str, Any]] = []
    for index in range(request_count):
        teacher_number = (index % teacher_count) + 1
        teacher_id = f"T{teacher_number:02d}"
        arrival_ms = 1200 + index * 2200 + rng.randint(-250, 350)
        arrival_clock = base_clock + timedelta(milliseconds=arrival_ms)
        request_id = f"REQ-{index + 1:04d}"
        requests.append(
            {
                "request_id": request_id,
                "teacher_id": teacher_id,
                "teacher_node_id": f"teacher-{teacher_id}",
                "file_name": f"recording-{request_id.lower()}.m4a",
                "file_size_bytes": rng.randint(2_000_000, 7_500_000),
                "response_bytes": rng.randint(512, 4096),
                "arrival_ms": arrival_ms,
                "arrival_time_iso": arrival_clock.isoformat(timespec="milliseconds"),
            }
        )
    requests.sort(key=lambda row: (int(row["arrival_ms"]), row["request_id"]))
    for index, request in enumerate(requests, start=1):
        request["request_id"] = f"REQ-{index:04d}"
    return requests


def _build_events(
    topology_dict: dict[str, Any],
    requests: list[dict[str, Any]],
    health_samples: list[dict[str, Any]],
    seed: int,
) -> list[dict[str, Any]]:
    topology_obj = parse_topology(topology_dict)
    path_mappings = build_path_mapping(topology_obj, requests)
    health_by_edge: dict[str, list[dict[str, Any]]] = {}
    for sample in health_samples:
        health_by_edge.setdefault(sample["edge_id"], []).append(sample)

    event_rng = random.Random(f"{seed}:connection-event-timeline")
    interruption_plan = {
        4: ("setup", 0),
        9: ("forward", 1),
        15: ("forward", 4),
        27: ("forward", 2),
    }
    events: list[dict[str, Any]] = []
    interruptions: list[dict[str, Any]] = []

    for request_index, request in enumerate(requests):
        request_id = str(request["request_id"])
        path = path_mappings[request_index]
        cursor = int(request["arrival_ms"])
        seq = 0
        request_events: list[dict[str, Any]] = []
        segment_timings: dict[int, dict[str, int]] = {}

        def add_event(
            time_ms: int,
            event_type: str,
            edge_id: str,
            direction: str,
            phase: str,
            payload_bytes: int | None = None,
            reason: str | None = None,
        ) -> dict[str, Any]:
            nonlocal seq
            seq += 1
            edge = topology_obj.edge(edge_id)
            owner_node_id = _owner_node(edge, topology_obj)
            event: dict[str, Any] = {
                "event_id": f"EVT-{request_index + 1:04d}-{seq:03d}",
                "request_id": request_id,
                "seq": seq,
                "time_ms": int(time_ms),
                "event_type": event_type,
                "node_id": owner_node_id,
                "proxy_role": topology_obj.nodes[owner_node_id]["role"],
                "edge_id": edge_id,
                "direction": direction,
                "phase": phase,
            }
            if payload_bytes is not None:
                event["payload_bytes"] = int(payload_bytes)
            if reason is not None:
                event["reason"] = reason
            request_events.append(event)
            return event

        for segment in path["segments"]:
            edge_id = str(segment["edge_id"])
            edge = topology_obj.edge(edge_id)
            direction = str(segment["direction"])
            base_latency = float(edge.get("base_latency_ms", 10))
            health = _health_at(health_by_edge, edge_id, cursor)
            health_value = float(health.get("health", 0.98))
            congestion_ms = max(0.0, 0.88 - health_value) * 1400.0

            if direction == "uplink":
                payload_bytes = int(request["file_size_bytes"])
                setup_ms = max(
                    1,
                    int(
                        round(
                            base_latency * event_rng.uniform(0.7, 1.5)
                            + congestion_ms * 0.18
                            + event_rng.randint(0, 3)
                        )
                    ),
                )
                phase_transfer = "upload_transfer"
            else:
                payload_bytes = int(request.get("response_bytes", 1024))
                setup_ms = 0
                phase_transfer = "answer_transfer"

            bandwidth_mbps = float(edge.get("bandwidth_mbps", 100))
            serialization_ms = payload_bytes * 8.0 / (bandwidth_mbps * 1_000_000.0) * 1000.0
            transfer_ms = max(
                1,
                int(
                    round(
                        serialization_ms
                        + base_latency * event_rng.uniform(0.3, 1.1)
                        + congestion_ms * event_rng.uniform(0.55, 0.9)
                        + event_rng.randint(0, 4)
                    )
                ),
            )

            begin_time = cursor
            established_time = begin_time + setup_ms
            start_time = established_time
            complete_time = start_time + transfer_ms
            close_time = complete_time

            add_event(
                begin_time, EVENT_CONNECT_BEGIN, edge_id, direction, "connection_setup"
            )
            add_event(
                established_time,
                EVENT_ESTABLISHED,
                edge_id,
                direction,
                "connection_setup",
            )
            add_event(
                start_time,
                EVENT_FORWARD_START,
                edge_id,
                direction,
                phase_transfer,
                payload_bytes=payload_bytes,
            )
            add_event(
                complete_time,
                EVENT_FORWARD_COMPLETE,
                edge_id,
                direction,
                phase_transfer,
                payload_bytes=payload_bytes,
            )
            add_event(
                close_time,
                EVENT_CLOSED,
                edge_id,
                direction,
                "connection_close",
            )
            segment_timings[segment["order"] - 1] = {
                "begin": begin_time,
                "established": established_time,
                "start": start_time,
                "complete": complete_time,
                "setup_ms": setup_ms,
                "transfer_ms": transfer_ms,
                "payload_bytes": payload_bytes,
            }
            cursor = complete_time

        plan = interruption_plan.get(request_index)
        if plan is not None:
            stage, segment_index = plan
            timing = segment_timings[segment_index]
            edge_id = path["segments"][segment_index]["edge_id"]
            direction = path["segments"][segment_index]["direction"]
            if stage == "setup":
                interrupt_time = timing["begin"] + max(1, timing["setup_ms"] // 2)
                phase = "connection_setup"
                reason = "deterministic_setup_connection_reset"
            else:
                interrupt_time = timing["start"] + max(1, timing["transfer_ms"] // 2)
                phase = "transmission"
                reason = "deterministic_forwarding_link_interruption"
            interruption = add_event(
                interrupt_time,
                EVENT_INTERRUPTED,
                edge_id,
                direction,
                phase,
                reason=reason,
            )
            interruptions.append(dict(interruption))

        events.extend(request_events)

    events.sort(key=lambda row: (str(row["request_id"]), int(row["time_ms"]), int(row["seq"])))
    interruptions.sort(
        key=lambda row: (str(row["request_id"]), int(row["time_ms"]), int(row["seq"]))
    )
    return events, interruptions


# Event type constants duplicated here to keep generator importable without engine side effects.
EVENT_CONNECT_BEGIN = "connect_begin"
EVENT_ESTABLISHED = "connection_established"
EVENT_FORWARD_START = "forward_start"
EVENT_FORWARD_COMPLETE = "forward_complete"
EVENT_CLOSED = "connection_closed"
EVENT_INTERRUPTED = "link_interrupted"


def generate_dataset(
    output_dir: Path | str,
    seed: int = DEFAULT_SEED,
    request_count: int = DEFAULT_REQUEST_COUNT,
    teacher_count: int = DEFAULT_TEACHER_COUNT,
) -> dict[str, Path]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    policy = default_policy(seed=seed, request_count=request_count)
    topology = build_sample_topology(seed, teacher_count)
    requests = _build_requests(seed, request_count, teacher_count)
    health_samples = _build_health_samples(topology, seed)
    events, interruption_rows = _build_events(topology, requests, health_samples, seed)

    paths = {
        "policy": write_json(output / POLICY_FILENAME, policy),
        "topology": write_json(output / TOPOLOGY_FILENAME, topology),
        "requests": write_jsonl(output / REQUESTS_FILENAME, requests),
        "events": write_jsonl(output / EVENTS_FILENAME, events),
        "health": write_jsonl(output / HEALTH_FILENAME, health_samples),
        "interruptions": write_jsonl(output / INTERRUPTIONS_FILENAME, interruption_rows),
    }

    manifest_files = {}
    for key, path in paths.items():
        manifest_files[key] = {
            "filename": path.name,
            "sha256": sha256_file(path),
            "bytes": path.stat().st_size,
        }
    manifest = {
        "schema": "generator-manifest/v1",
        "generator": KERNEL_GENERATOR,
        "seed": seed,
        "request_count": request_count,
        "teacher_count": teacher_count,
        "determinism": "canonical JSON/JSONL serialization and sorted logical records",
        "files": manifest_files,
    }
    paths["manifest"] = write_json(output / MANIFEST_FILENAME, manifest)
    return paths
