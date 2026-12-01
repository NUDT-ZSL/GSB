"""Deterministic sample generator for the pathology cache kernel.

The generator writes the four required inputs plus a truth manifest and the
small update/mutation fixtures used by the incremental recomputation check.
"""

from __future__ import annotations

import argparse
import random
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path

from .io_utils import ensure_dir, write_json, write_jsonl
from .policy import (
    HOT_TOP_N,
    SEED,
    SHARD_COUNT,
    WINDOW_SECONDS,
    CLASS_NODE_UNREACHABLE,
    CLASS_ORIGIN_TIMEOUT,
    ROUTE_HIT,
    ROUTE_ORIGIN,
    derive_route,
    format_timestamp,
    normalize_route,
)

MiB = 1024**2
HOUR = 3600


def generate_sample(data_dir: str | Path = "data", seed: int = SEED) -> dict:
    """Generate a complete deterministic local dataset and embedded truth."""
    data_path = Path(data_dir)
    input_dir = ensure_dir(data_path / "input")
    update_dir = ensure_dir(data_path / "updates")
    rng = random.Random(seed)

    t0 = datetime(2026, 11, 18, 0, 0, 0, tzinfo=timezone.utc).timestamp()
    duration = 12 * HOUR

    node_specs = [
        ("NODE-EDGE-01", "病理缓存节点-华东01", "Shanghai", 120, 128, 2 * 1024**4),
        ("NODE-EDGE-02", "病理缓存节点-华东02", "Hangzhou", 160, 160, 2 * 1024**4),
        ("NODE-EDGE-03", "病理缓存节点-华北01", "Beijing", 200, 192, 4 * 1024**4),
        ("NODE-EDGE-04", "病理缓存节点-华北02", "Tianjin", 100, 96, 1 * 1024**4),
        ("NODE-EDGE-05", "病理缓存节点-华南01", "Guangzhou", 300, 256, 4 * 1024**4),
        ("NODE-EDGE-06", "病理缓存节点-华南02", "Shenzhen", 240, 224, 4 * 1024**4),
        ("NODE-EDGE-07", "病理缓存节点-西南01", "Chengdu", 200, 192, 2 * 1024**4),
        ("NODE-EDGE-08", "病理缓存节点-西北01", "Xian", 400, 320, 8 * 1024**4),
    ]
    nodes: list[dict] = []
    for index, (node_id, name, region, capacity_mbps, max_reads, cache_bytes) in enumerate(
        node_specs, start=1
    ):
        nodes.append(
            {
                "node_id": node_id,
                "node_name": name,
                "region": region,
                "status": "ONLINE",
                "capacity_mbps": capacity_mbps,
                "max_concurrent_reads": max_reads,
                "cache_total_bytes": cache_bytes,
                "cache_used_bytes": int(cache_bytes * (0.56 + index * 0.035)),
                "last_heartbeat_at": format_timestamp(t0 + duration),
                "resource_ledger_version": f"ledger-{seed}-{index:02d}",
            }
        )

    hot_specs = [
        {"shard_id": "SHARD-0001", "size_bytes": 18 * MiB, "storage_layer": "OBJECT_STORAGE", "job_id": "JOB-HOT-01", "node_id": "NODE-EDGE-01", "regular_count": 220},
        {"shard_id": "SHARD-0002", "size_bytes": 24 * MiB, "storage_layer": "OBJECT_STORAGE", "job_id": "JOB-HOT-02", "node_id": "NODE-EDGE-01", "regular_count": 200},
        {"shard_id": "SHARD-0003", "size_bytes": 42 * MiB, "storage_layer": "EDGE_CACHE", "job_id": "JOB-HOT-03", "node_id": "NODE-EDGE-01", "regular_count": 180},
        {"shard_id": "SHARD-0004", "size_bytes": 16 * MiB, "storage_layer": "OBJECT_STORAGE", "job_id": "JOB-HOT-04", "node_id": "NODE-EDGE-01", "regular_count": 170},
        {"shard_id": "SHARD-0005", "size_bytes": 20 * MiB, "storage_layer": "OBJECT_STORAGE", "job_id": "JOB-HOT-05", "node_id": "NODE-EDGE-02", "regular_count": 210},
        {"shard_id": "SHARD-0006", "size_bytes": 48 * MiB, "storage_layer": "EDGE_CACHE", "job_id": "JOB-HOT-06", "node_id": "NODE-EDGE-02", "regular_count": 190},
        {"shard_id": "SHARD-0007", "size_bytes": 28 * MiB, "storage_layer": "OBJECT_STORAGE", "job_id": "JOB-HOT-07", "node_id": "NODE-EDGE-02", "regular_count": 170},
        {"shard_id": "SHARD-0008", "size_bytes": 14 * MiB, "storage_layer": "OBJECT_STORAGE", "job_id": "JOB-HOT-08", "node_id": "NODE-EDGE-02", "regular_count": 160},
        {"shard_id": "SHARD-0009", "size_bytes": 22 * MiB, "storage_layer": "OBJECT_STORAGE", "job_id": "JOB-HOT-09", "node_id": "NODE-EDGE-03", "regular_count": 150},
        {"shard_id": "SHARD-0010", "size_bytes": 36 * MiB, "storage_layer": "EDGE_CACHE", "job_id": "JOB-HOT-10", "node_id": "NODE-EDGE-03", "regular_count": 140},
    ]
    hot_ids = {spec["shard_id"] for spec in hot_specs}
    hot_by_id = {spec["shard_id"]: spec for spec in hot_specs}

    explicit_shards = {
        "SHARD-0201": ("SLICE-03", "EDGE_CACHE", 8 * MiB),
        "SHARD-0202": ("SLICE-03", "EDGE_CACHE", 12 * MiB),
        "SHARD-0301": ("SLICE-04", "OBJECT_STORAGE", 18 * MiB),
        "SHARD-0302": ("SLICE-04", "OBJECT_STORAGE", 26 * MiB),
    }

    shards: list[dict] = []
    shards_by_id: dict[str, dict] = {}
    for index in range(1, SHARD_COUNT + 1):
        shard_id = f"SHARD-{index:04d}"
        slice_id = f"SLICE-{(index - 1) // 100 + 1:02d}"
        if index <= len(hot_specs):
            spec = hot_specs[index - 1]
            storage_layer = spec["storage_layer"]
            size_bytes = spec["size_bytes"]
        elif shard_id in explicit_shards:
            slice_id, storage_layer, size_bytes = explicit_shards[shard_id]
        else:
            roll = rng.random()
            if roll < 0.82:
                storage_layer = "EDGE_CACHE"
                size_bytes = rng.randint(1, 30) * MiB
            elif roll < 0.92:
                storage_layer = "EDGE_CACHE"
                size_bytes = rng.randint(33, 64) * MiB
            else:
                storage_layer = "OBJECT_STORAGE"
                size_bytes = rng.randint(2, 42) * MiB

        shard = {
            "shard_id": shard_id,
            "shard_name": f"病理切片影像分片 {shard_id}",
            "slice_id": slice_id,
            "tile_index": index,
            "batch_id": "BATCH-2026-11-NEW",
            "storage_layer": storage_layer,
            "size_bytes": size_bytes,
            "created_at": format_timestamp(t0 - 7 * 24 * HOUR),
            "manifest_checksum": f"deterministic-{seed}-{index:04d}",
        }
        shards.append(shard)
        shards_by_id[shard_id] = shard

    jobs: list[dict] = []

    def add_job(**job: object) -> None:
        jobs.append(job)  # type: ignore[arg-type]

    for spec in hot_specs:
        shard_index = int(spec["shard_id"].split("-")[1])
        add_job(
            job_id=spec["job_id"],
            job_name=f"新批次病理切片读取作业 {spec['job_id']}",
            slice_id=f"SLICE-{(shard_index - 1) // 100 + 1:02d}",
            submitted_at=format_timestamp(t0 - 1800),
            started_at=format_timestamp(t0),
            finished_at=format_timestamp(t0 + duration + 3600),
            cache_node_id=spec["node_id"],
            status="COMPLETED",
            priority="HIGH",
            requested_shard_count=100,
        )

    add_job(
        job_id="JOB-REASSIGN-01",
        job_name="作业-节点重分配演示",
        slice_id="SLICE-03",
        submitted_at=format_timestamp(t0 - 900),
        started_at=format_timestamp(t0),
        finished_at=format_timestamp(t0 + duration),
        cache_node_id="NODE-EDGE-03",
        status="COMPLETED",
        priority="NORMAL",
        requested_shard_count=240,
    )
    add_job(
        job_id="JOB-OUTAGE-B1",
        job_name="节点失联场景作业-B1",
        slice_id="SLICE-04",
        submitted_at=format_timestamp(t0 - 900),
        started_at=format_timestamp(t0 + 4 * HOUR),
        finished_at=format_timestamp(t0 + 5 * HOUR),
        cache_node_id="NODE-EDGE-04",
        status="FAILED",
        priority="HIGH",
        requested_shard_count=100,
    )
    add_job(
        job_id="JOB-OUTAGE-B2",
        job_name="节点失联场景作业-B2",
        slice_id="SLICE-04",
        submitted_at=format_timestamp(t0 - 900),
        started_at=format_timestamp(t0 + 4 * HOUR),
        finished_at=format_timestamp(t0 + 5 * HOUR),
        cache_node_id="NODE-EDGE-04",
        status="FAILED",
        priority="HIGH",
        requested_shard_count=100,
    )
    add_job(
        job_id="JOB-BAD-NODE-01",
        job_name="已下线节点引用作业",
        slice_id="SLICE-03",
        submitted_at=format_timestamp(t0 - 900),
        started_at=format_timestamp(t0),
        finished_at=format_timestamp(t0 + duration),
        cache_node_id="NODE-RETIRED-07",
        status="DEGRADED",
        priority="NORMAL",
        requested_shard_count=80,
    )

    ordinary_job_ids: list[str] = []
    for job_index in range(1, 49):
        job_id = f"JOB-ORD-{job_index:03d}"
        ordinary_job_ids.append(job_id)
        add_job(
            job_id=job_id,
            job_name=f"常规病理切片读取作业 {job_index:03d}",
            slice_id=f"SLICE-{((job_index - 1) % 12) + 1:02d}",
            submitted_at=format_timestamp(t0 - 600),
            started_at=format_timestamp(t0 + (job_index % 12) * 1800),
            finished_at=format_timestamp(t0 + duration),
            cache_node_id=node_specs[(job_index - 1) % len(node_specs)][0],
            status="RUNNING" if job_index % 7 == 0 else "COMPLETED",
            priority="NORMAL",
            requested_shard_count=64,
        )

    events: list[dict] = []
    failure_truth: dict[str, str] = {}
    event_counter = 0

    def add_event(
        *,
        shard_id: str,
        job_id: str,
        epoch: float,
        outcome: str = "SUCCESS",
        reported_route: str | None = None,
        duration_ms: int | None = None,
        failure_epoch: float | None = None,
        event_id: str | None = None,
    ) -> dict:
        nonlocal event_counter
        if event_id is None:
            event_counter += 1
            event_id = f"EVT-{event_counter:06d}"
        derived = derive_route(shards_by_id[shard_id])
        if reported_route is None:
            reported_route = derived
        event = {
            "event_id": event_id,
            "timestamp": format_timestamp(epoch),
            "shard_id": shard_id,
            "job_id": job_id,
            "reported_route": reported_route,
            "outcome": outcome,
        }
        if duration_ms is not None:
            event["duration_ms"] = duration_ms
        if outcome == "FAILED":
            event["failure_time"] = format_timestamp(
                failure_epoch if failure_epoch is not None else epoch
            )
        events.append(event)
        return event

    # Concentrated hot-shard traffic: all ten profile shards are origin-derived.
    for spec in hot_specs:
        for _ in range(spec["regular_count"]):
            bucket = rng.randrange(24)
            epoch = t0 + bucket * WINDOW_SECONDS + rng.uniform(0, WINDOW_SECONDS)
            add_event(
                shard_id=spec["shard_id"],
                job_id=spec["job_id"],
                epoch=epoch,
                duration_ms=rng.randint(700, 5200),
            )

    # Every non-hot shard has baseline traffic, making per-shard comparison complete.
    for shard in shards:
        shard_id = shard["shard_id"]
        if shard_id in hot_ids:
            continue
        for _ in range(3):
            add_event(
                shard_id=shard_id,
                job_id=rng.choice(ordinary_job_ids),
                epoch=t0 + rng.uniform(0, duration),
                duration_ms=rng.randint(120, 2200),
            )

    # Additional traffic is weighted toward cache-eligible small edge tiles.
    non_hot_ids = [shard["shard_id"] for shard in shards if shard["shard_id"] not in hot_ids]
    weights = [
        10 if derive_route(shards_by_id[shard_id]) == ROUTE_HIT else 1
        for shard_id in non_hot_ids
    ]
    chosen_shard_ids = rng.choices(non_hot_ids, weights=weights, k=4200)
    for shard_id in chosen_shard_ids:
        add_event(
            shard_id=shard_id,
            job_id=rng.choice(ordinary_job_ids),
            epoch=t0 + rng.uniform(0, duration),
            duration_ms=rng.randint(100, 2600),
        )

    # Dedicated job reassignment fixture.
    for shard_id, count in (("SHARD-0201", 32), ("SHARD-0202", 18)):
        for _ in range(count):
            bucket = rng.randrange(24)
            epoch = t0 + bucket * WINDOW_SECONDS + rng.uniform(0, WINDOW_SECONDS)
            add_event(
                shard_id=shard_id,
                job_id="JOB-REASSIGN-01",
                epoch=epoch,
                duration_ms=rng.randint(80, 900),
            )

    # Background traffic for the second node-outage fixture.
    for shard_id, job_id in (("SHARD-0301", "JOB-OUTAGE-B1"), ("SHARD-0302", "JOB-OUTAGE-B2")):
        for _ in range(18):
            add_event(
                shard_id=shard_id,
                job_id=job_id,
                epoch=t0 + rng.uniform(0, duration),
                duration_ms=rng.randint(500, 3000),
            )

    # Isolated origin timeouts. Burst successes create node overload evidence
    # inside the same 60-second load interval as each failure.
    timeout_minutes = [35, 80, 125, 170, 215, 260, 305, 350, 395, 440, 485, 530, 575, 620, 665, 700]
    timeout_shard_plan = [
        "SHARD-0001", "SHARD-0003", "SHARD-0002", "SHARD-0004",
        "SHARD-0005", "SHARD-0006", "SHARD-0007", "SHARD-0008",
        "SHARD-0009", "SHARD-0010", "SHARD-0001", "SHARD-0002",
        "SHARD-0005", "SHARD-0006", "SHARD-0009", "SHARD-0010",
    ]
    overload_burst_counts = {
        "NODE-EDGE-01": 58,
        "NODE-EDGE-02": 72,
        "NODE-EDGE-03": 84,
    }
    timeout_scenarios: list[dict] = []
    for index, (minute, shard_id) in enumerate(zip(timeout_minutes, timeout_shard_plan)):
        spec = hot_by_id[shard_id]
        node_id = spec["node_id"]
        job_id = spec["job_id"]
        failure_epoch = t0 + minute * HOUR / 60
        burst_count = overload_burst_counts.get(node_id, 0)
        for _ in range(burst_count):
            burst_epoch = failure_epoch - rng.uniform(8, 52)
            add_event(
                shard_id=shard_id,
                job_id=job_id,
                epoch=burst_epoch,
                duration_ms=rng.randint(800, 5000),
            )
        failure_event = add_event(
            event_id=f"EVT-TIMEOUT-{index + 1:02d}",
            shard_id=shard_id,
            job_id=job_id,
            epoch=failure_epoch,
            outcome="FAILED",
            duration_ms=35_000 + (index % 5) * 4_500,
            failure_epoch=failure_epoch,
        )
        failure_truth[failure_event["event_id"]] = CLASS_ORIGIN_TIMEOUT
        timeout_scenarios.append(
            {
                "event_id": failure_event["event_id"],
                "shard_id": shard_id,
                "job_id": job_id,
                "node_id": node_id,
                "failure_time": format_timestamp(failure_epoch),
                "overload_burst_event_count": burst_count,
            }
        )

    # Continuous adjacent failure cluster on NODE-EDGE-02.
    outage_a_epoch = t0 + 135 * HOUR / 60
    outage_a_choices = [
        ("SHARD-0005", "JOB-HOT-05"),
        ("SHARD-0006", "JOB-HOT-06"),
        ("SHARD-0007", "JOB-HOT-07"),
        ("SHARD-0008", "JOB-HOT-08"),
    ]
    outage_a_ids: list[str] = []
    for index, offset_seconds in enumerate([0, 7, 16, 28, 43, 59]):
        shard_id, job_id = outage_a_choices[index % len(outage_a_choices)]
        failure_epoch = outage_a_epoch + offset_seconds
        failure_event = add_event(
            event_id=f"EVT-OUTA-{index + 1:02d}",
            shard_id=shard_id,
            job_id=job_id,
            epoch=failure_epoch,
            outcome="FAILED",
            duration_ms=900 + index * 210,
            failure_epoch=failure_epoch,
        )
        failure_truth[failure_event["event_id"]] = CLASS_NODE_UNREACHABLE
        outage_a_ids.append(failure_event["event_id"])

    # Second continuous adjacent failure cluster on NODE-EDGE-04.
    outage_b_epoch = t0 + 280 * HOUR / 60
    outage_b_choices = [
        ("SHARD-0301", "JOB-OUTAGE-B1"),
        ("SHARD-0302", "JOB-OUTAGE-B2"),
    ]
    outage_b_ids: list[str] = []
    for index, offset_seconds in enumerate([0, 11, 23, 37, 52]):
        shard_id, job_id = outage_b_choices[index % len(outage_b_choices)]
        failure_epoch = outage_b_epoch + offset_seconds
        failure_event = add_event(
            event_id=f"EVT-OUTB-{index + 1:02d}",
            shard_id=shard_id,
            job_id=job_id,
            epoch=failure_epoch,
            outcome="FAILED",
            duration_ms=1_100 + index * 180,
            failure_epoch=failure_epoch,
        )
        failure_truth[failure_event["event_id"]] = CLASS_NODE_UNREACHABLE
        outage_b_ids.append(failure_event["event_id"])

    # Attribution defects: events referencing jobs absent from the job ledger.
    missing_job_fixtures = [
        ("SHARD-0100", 50, False),
        ("SHARD-0137", 100, True),
        ("SHARD-0174", 150, False),
        ("SHARD-0211", 200, True),
        ("SHARD-0248", 250, False),
    ]
    for index, (shard_id, minute, failed) in enumerate(missing_job_fixtures, start=1):
        epoch = t0 + minute * HOUR / 60
        add_event(
            event_id=f"EVT-MISSJOB-{index:02d}",
            shard_id=shard_id,
            job_id="JOB-MISSING-001",
            epoch=epoch,
            outcome="FAILED" if failed else "SUCCESS",
            duration_ms=12_000 if failed else 900,
            failure_epoch=epoch if failed else None,
        )

    # Attribution defects: a real job record points at a node absent from ledger.
    bad_node_fixtures = [
        ("SHARD-0300", 60, False),
        ("SHARD-0329", 180, True),
        ("SHARD-0358", 300, False),
        ("SHARD-0387", 420, True),
    ]
    for index, (shard_id, minute, failed) in enumerate(bad_node_fixtures, start=1):
        epoch = t0 + minute * HOUR / 60
        add_event(
            event_id=f"EVT-BADNODE-{index:02d}",
            shard_id=shard_id,
            job_id="JOB-BAD-NODE-01",
            epoch=epoch,
            outcome="FAILED" if failed else "SUCCESS",
            duration_ms=18_000 if failed else 1_200,
            failure_epoch=epoch if failed else None,
        )

    # Deliberate marker conflicts, including twelve failure events.
    for event_id in list(failure_truth)[:12]:
        target = next(event for event in events if event["event_id"] == event_id)
        target["reported_route"] = ROUTE_HIT

    for conflict_index in rng.sample(range(len(events)), 150):
        target = events[conflict_index]
        derived = derive_route(shards_by_id[target["shard_id"]])
        target["reported_route"] = ROUTE_HIT if derived == ROUTE_ORIGIN else ROUTE_ORIGIN

    # Exact duplicate registrations of three already-created event rows.
    duplicate_groups: list[dict] = []
    for source_index in (10, 20, 30):
        source = events[source_index]
        duplicate_groups.append(
            {"event_id": source["event_id"], "source_list_index": source_index}
        )
        events.append(dict(source))

    # The stream is deliberately shuffled; source sequence is assigned by file order.
    rng.shuffle(events)

    marker_conflict_count = sum(
        1
        for event in events
        if normalize_route(event.get("reported_route"))
        != derive_route(shards_by_id[event["shard_id"]])
    )
    marker_conflict_event_ids = sorted(
        {
            event["event_id"]
            for event in events
            if normalize_route(event.get("reported_route"))
            != derive_route(shards_by_id[event["shard_id"]])
        }
    )

    write_json(
        input_dir / "shards.json",
        {
            "seed": seed,
            "generator": "pathology_kernel.generator",
            "shard_count": len(shards),
            "route_policy": (
                "EDGE_CACHE with size <= 32 MiB => HIT; otherwise ORIGIN"
            ),
            "shards": shards,
        },
    )
    write_json(
        input_dir / "jobs.json",
        {
            "seed": seed,
            "generator": "pathology_kernel.generator",
            "job_count": len(jobs),
            "jobs": jobs,
        },
    )
    write_json(
        input_dir / "nodes.json",
        {
            "seed": seed,
            "generator": "pathology_kernel.generator",
            "node_count": len(nodes),
            "nodes": nodes,
        },
    )
    write_jsonl(input_dir / "events.jsonl", events)

    # Deterministic new-event batch for append-only incremental recomputation.
    update_rng = random.Random(seed + 777)
    new_event_plan = [
        ("SHARD-0001", "JOB-HOT-01"),
        ("SHARD-0002", "JOB-HOT-02"),
        ("SHARD-0003", "JOB-HOT-03"),
        ("SHARD-0004", "JOB-HOT-04"),
        ("SHARD-0005", "JOB-HOT-05"),
        ("SHARD-0006", "JOB-HOT-06"),
        ("SHARD-0007", "JOB-HOT-07"),
        ("SHARD-0008", "JOB-HOT-08"),
        ("SHARD-0201", "JOB-REASSIGN-01"),
        ("SHARD-0202", "JOB-REASSIGN-01"),
    ]
    new_events: list[dict] = []
    for index in range(120):
        shard_id, job_id = new_event_plan[index % len(new_event_plan)]
        epoch = t0 + duration + update_rng.uniform(0, 2 * HOUR)
        derived = derive_route(shards_by_id[shard_id])
        reported = derived
        if index % 11 == 0:
            reported = ROUTE_HIT if derived == ROUTE_ORIGIN else ROUTE_ORIGIN
        new_events.append(
            {
                "event_id": f"EVT-NEW-{index + 1:04d}",
                "timestamp": format_timestamp(epoch),
                "shard_id": shard_id,
                "job_id": job_id,
                "reported_route": reported,
                "outcome": "SUCCESS",
                "duration_ms": update_rng.randint(200, 4000),
            }
        )
    write_jsonl(update_dir / "new_events_001.jsonl", new_events)

    capacity_affected = sorted(
        {item["shard_id"] for item in timeout_scenarios if item["node_id"] == "NODE-EDGE-01"}
    )
    capacity_mutation = {
        "scenario_id": "capacity-correction-node-01",
        "kind": "node_capacity_correction",
        "description": "运维修正 NODE-EDGE-01 台账容量：120 Mbps -> 960 Mbps。",
        "node_overlays": {
            "NODE-EDGE-01": {
                "capacity_mbps": 960,
                "capacity_correction_reason": "资源台账复核修正",
            }
        },
        "expected_affected_shard_ids": capacity_affected,
        "expected_changed_evidence_fields": [
            "evidence.node_capacity_bytes",
            "evidence.load_ratio",
            "evidence.overload",
        ],
    }
    job_mutation = {
        "scenario_id": "job-reassign-JOB-REASSIGN-01",
        "kind": "job_reassignment",
        "description": "JOB-REASSIGN-01 由 NODE-EDGE-03 重新分配到 NODE-EDGE-05。",
        "job_overlays": {
            "JOB-REASSIGN-01": {
                "cache_node_id": "NODE-EDGE-05",
                "reassignment_reason": "节点负载均衡",
            }
        },
        "expected_affected_shard_ids": ["SHARD-0201", "SHARD-0202"],
        "expected_changed_fields": [
            "normalized_events.node_id",
            "attribution_chain.node_id",
            "node_accounts",
        ],
    }
    write_json(update_dir / "mutation_capacity.json", capacity_mutation)
    write_json(update_dir / "mutation_job_reassign.json", job_mutation)

    expected_counts: dict[str, dict] = {}
    for event in events:
        shard_id = event["shard_id"]
        row = expected_counts.setdefault(
            shard_id,
            {
                "shard_id": shard_id,
                "access_count": 0,
                "origin_count": 0,
                "hit_count": 0,
                "marker_conflict_count": 0,
            },
        )
        derived = derive_route(shards_by_id[shard_id])
        row["access_count"] += 1
        if derived == ROUTE_ORIGIN:
            row["origin_count"] += 1
        else:
            row["hit_count"] += 1
        if normalize_route(event.get("reported_route")) != derived:
            row["marker_conflict_count"] += 1

    ranked_expected = sorted(
        expected_counts.values(),
        key=lambda row: (
            -Fraction(row["origin_count"], row["access_count"]),
            -row["access_count"],
            row["shard_id"],
        ),
    )
    expected_hot_ranking: list[dict] = []
    shard_truth: dict[str, dict] = {}
    for rank, row in enumerate(ranked_expected, start=1):
        ratio = Fraction(row["origin_count"], row["access_count"])
        row["rank"] = rank
        expected_hot_ranking.append(
            {
                "shard_id": row["shard_id"],
                "rank": rank,
                "access_count": row["access_count"],
                "origin_count": row["origin_count"],
                "hit_count": row["hit_count"],
                "origin_ratio_exact": f"{row['origin_count']}/{row['access_count']}",
                "origin_ratio": round(float(ratio), 6),
            }
        )
    for shard in shards:
        shard_id = shard["shard_id"]
        row = expected_counts[shard_id]
        shard_truth[shard_id] = {
            "is_hot": shard_id in hot_ids,
            "profile": "hot_concentration" if shard_id in hot_ids else "normal",
            "expected_rank": row["rank"],
            "expected_access_count": row["access_count"],
            "expected_origin_count": row["origin_count"],
        }

    truth = {
        "seed": seed,
        "generator": "pathology_kernel.generator",
        "description": "固定种子样本真值：热点、回源超时、节点失联、乱序与标记冲突。",
        "fixed_seed": seed,
        "hot_top_n": HOT_TOP_N,
        "hot_shard_ids": [spec["shard_id"] for spec in hot_specs],
        "shard_truth": shard_truth,
        "expected_shard_counts": expected_counts,
        "expected_hot_ranking": expected_hot_ranking,
        "expected_failure_classifications": failure_truth,
        "expected_marker_conflict_count": marker_conflict_count,
        "marker_conflict_event_ids": marker_conflict_event_ids,
        "expected_attribution_issue_count": 12,
        "expected_issue_counts": {
            "duplicate_event_registration": 3,
            "job_record_missing": 5,
            "node_ledger_missing": 4,
        },
        "duplicate_groups": duplicate_groups,
        "timeout_scenarios": timeout_scenarios,
        "outage_scenarios": [
            {
                "scenario_id": "NODE-OUTAGE-EDGE-02-0215",
                "node_id": "NODE-EDGE-02",
                "start_time": format_timestamp(outage_a_epoch),
                "event_ids": outage_a_ids,
                "expected_classification": CLASS_NODE_UNREACHABLE,
            },
            {
                "scenario_id": "NODE-OUTAGE-EDGE-04-0440",
                "node_id": "NODE-EDGE-04",
                "start_time": format_timestamp(outage_b_epoch),
                "event_ids": outage_b_ids,
                "expected_classification": CLASS_NODE_UNREACHABLE,
            },
        ],
        "update_events_file": "data/updates/new_events_001.jsonl",
        "mutation_files": [
            "data/updates/mutation_capacity.json",
            "data/updates/mutation_job_reassign.json",
        ],
    }
    write_json(data_path / "truth.json", truth)

    return {
        "data_dir": str(data_path),
        "seed": seed,
        "shard_count": len(shards),
        "job_count": len(jobs),
        "node_count": len(nodes),
        "event_record_count": len(events),
        "new_event_count": len(new_events),
        "marker_conflict_count": marker_conflict_count,
        "hot_shard_ids": truth["hot_shard_ids"],
        "failure_truth_count": len(failure_truth),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate deterministic kernel sample data.")
    parser.add_argument("--data-dir", default="data")
    parser.add_argument("--seed", type=int, default=SEED)
    args = parser.parse_args()
    summary = generate_sample(args.data_dir, args.seed)
    print(summary)


if __name__ == "__main__":
    main()
