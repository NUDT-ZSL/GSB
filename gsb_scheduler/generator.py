from __future__ import annotations

import random
from typing import Any

from .util import stable_hash

GROUPS = ("group-A", "group-B", "group-C")
NODE_SPECS = (
    ("node-01", 32, 65536, ["group-A", "cpu"]),
    ("node-02", 96, 196608, ["group-A", "gpu"]),
    ("node-03", 48, 98304, ["group-B", "gpu"]),
    ("node-04", 32, 65536, ["group-B", "cpu"]),
    ("node-05", 64, 131072, ["group-C", "gpu", "fastnet"]),
    ("node-06", 24, 49152, []),
    ("node-07", 48, 65536, ["group-D", "cpu"]),
)
WORKLOAD_TAGS = ("cpu", "gpu", "fastnet")


def _history(cpu: int, mem: int, count: int, rng: random.Random | None = None) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for index in range(count):
        cpu_jitter = 0
        mem_jitter = 0
        if rng is not None:
            cpu_jitter = rng.choice((-1, 0, 0, 1))
            mem_jitter = rng.choice((-512, 0, 0, 512))
        records.append(
            {
                "record_index": index,
                "cpu_used": max(1, cpu + cpu_jitter),
                "mem_used_mb": max(512, mem + mem_jitter),
            }
        )
    return records


def _job(
    job_id: str,
    submit_time: int,
    declared_cpu: int,
    declared_mem_mb: int,
    priority: int,
    preemptible: bool,
    group: str,
    affinity_tags: list[str],
    history: list[dict[str, Any]],
    scenario_tag: str = "regular",
) -> dict[str, Any]:
    return {
        "job_id": job_id,
        "submit_time": submit_time,
        "declared_cpu": declared_cpu,
        "declared_mem_mb": declared_mem_mb,
        "priority": priority,
        "preemptible": preemptible,
        "group": group,
        "affinity_tags": affinity_tags,
        "history": history,
        "scenario_tag": scenario_tag,
    }


def generate_dataset(seed: int) -> dict[str, Any]:
    """Build the complete deterministic workload and event timeline."""

    if not isinstance(seed, int):
        raise TypeError("seed must be an integer")
    rng = random.Random(seed)

    nodes: list[dict[str, Any]] = []
    for node_id, cpu_slots, mem_limit_mb, labels in NODE_SPECS:
        initial_cpu = rng.randint(0, max(1, int(cpu_slots * 0.08)))
        initial_mem = rng.randint(0, max(1, int(mem_limit_mb * 0.08)))
        nodes.append(
            {
                "node_id": node_id,
                "cpu_slots": cpu_slots,
                "mem_limit_mb": mem_limit_mb,
                "affinity_labels": list(labels),
                "initial_sample": {
                    "sample_time": 0,
                    "cpu_used": initial_cpu,
                    "mem_used_mb": initial_mem,
                    "status": "available",
                    "reason": None,
                },
            }
        )

    jobs: list[dict[str, Any]] = []
    jobs.append(
        _job(
            "job-pre-01",
            1,
            21,
            21504,
            2,
            True,
            "group-A",
            ["group-A"],
            _history(21, 21504, 3),
            "preemption_filler",
        )
    )
    jobs.append(
        _job(
            "job-pre-02",
            2,
            21,
            21504,
            2,
            True,
            "group-A",
            ["group-A"],
            _history(21, 21504, 3),
            "preemption_filler",
        )
    )
    jobs.append(
        _job(
            "job-aff-01",
            4,
            12,
            16384,
            3,
            True,
            "group-A",
            ["group-A", "archive"],
            _history(10, 12288, 4, rng),
            "missing_affinity",
        )
    )
    jobs.append(
        _job(
            "job-hp-01",
            9,
            63,
            49152,
            5,
            False,
            "group-A",
            ["group-A", "gpu"],
            _history(63, 49152, 3),
            "high_priority_arrival",
        )
    )
    jobs.append(
        _job(
            "job-over-01",
            10,
            64,
            98304,
            2,
            True,
            "group-B",
            ["group-B", "cpu"],
            _history(16, 24576, 4, rng),
            "overdeclared",
        )
    )
    jobs.append(
        _job(
            "job-over-02",
            11,
            96,
            131072,
            3,
            True,
            "group-C",
            ["group-C", "gpu"],
            _history(24, 32768, 3, rng),
            "overdeclared",
        )
    )
    jobs.append(
        _job(
            "job-quota-01",
            12,
            80,
            98304,
            4,
            True,
            "group-C",
            ["group-C", "gpu"],
            _history(78, 90000, 3, rng),
            "oversized_request",
        )
    )
    jobs.append(
        _job(
            "job-decl-01",
            13,
            80,
            150000,
            3,
            True,
            "group-B",
            ["group-B", "cpu"],
            [],
            "declaration_change",
        )
    )
    for index in range(3):
        jobs.append(
            _job(
                f"job-gd-{index + 1:02d}",
                15 + index,
                10,
                10240,
                1,
                True,
                "group-D",
                ["group-D", "cpu"],
                _history(10, 10240, 3),
                "guarantee_boundary",
            )
        )
    jobs.append(
        _job(
            "job-hp-protected",
            18,
            26,
            24576,
            5,
            False,
            "group-D",
            ["group-D", "cpu"],
            _history(26, 24576, 3),
            "guarantee_protected_high_priority",
        )
    )

    priority_pool = (1, 2, 2, 3, 3, 3, 4)
    for index in range(18):
        group = GROUPS[rng.randrange(len(GROUPS))]
        submit_time = rng.randint(10, 25)
        if rng.random() < 0.45:
            tags = [group]
        else:
            tags = [group, rng.choice(WORKLOAD_TAGS)]
        declared_cpu = rng.choice((8, 12, 16, 20, 24, 32, 40))
        declared_mem = rng.choice((8192, 12288, 16384, 24576, 32768, 49152))
        priority = rng.choice(priority_pool)
        preemptible = priority <= 3 or rng.random() < 0.45
        actual_cpu = max(1, int(round(declared_cpu * rng.uniform(0.45, 0.95))))
        actual_mem = max(1024, int(round(declared_mem * rng.uniform(0.45, 0.92) / 256.0) * 256))
        history_count = rng.randint(3, 5)
        jobs.append(
            _job(
                f"job-r-{index + 1:03d}",
                submit_time,
                declared_cpu,
                declared_mem,
                priority,
                preemptible,
                group,
                tags,
                _history(actual_cpu, actual_mem, history_count, rng),
                "bulk_simulation",
            )
        )

    events: list[dict[str, Any]] = []
    sequence = 0
    for job in jobs:
        events.append(
            {
                "time": job["submit_time"],
                "type": "submit",
                "job_id": job["job_id"],
                "_seq": sequence,
            }
        )
        sequence += 1

    completion_times = {
        "job-pre-01": 26,
        "job-pre-02": 27,
        "job-hp-01": 33,
    }
    regular_index = 0
    for job in jobs:
        if job["job_id"] in completion_times:
            completion_time = completion_times[job["job_id"]]
        elif job["scenario_tag"] == "bulk_simulation":
            completion_time = job["submit_time"] + rng.randint(8, 24)
            if regular_index % 2 == 1:
                regular_index += 1
                continue
            regular_index += 1
        else:
            continue
        events.append(
            {
                "time": completion_time,
                "type": "completion",
                "job_id": job["job_id"],
                "_seq": sequence,
            }
        )
        sequence += 1

    load_events = (
        (5, "node-03", 5, 32000, "unavailable", "maintenance_sampling_window"),
        (6, "node-01", 4, 3072, "available", None),
        (8, "node-02", 2, 5120, "available", None),
        (13, "node-06", 3, 2048, "available", None),
        (17, "node-04", 2, 3072, "available", None),
        (22, "node-05", 8, 24000, "unavailable", "network_probe_missing"),
        (28, "node-03", 5, 9216, "available", None),
    )
    for time, node_id, cpu_used, mem_used, status, reason in load_events:
        events.append(
            {
                "time": time,
                "type": "load",
                "node_id": node_id,
                "sample": {
                    "sample_time": time,
                    "cpu_used": cpu_used,
                    "mem_used_mb": mem_used,
                    "status": status,
                    "reason": reason,
                },
                "_seq": sequence,
            }
        )
        sequence += 1

    events.append(
        {
            "time": 14,
            "type": "declaration",
            "job_id": "job-decl-01",
            "declared_cpu": 16,
            "declared_mem_mb": 24000,
            "reason": "quota_reestimate_after_profile_review",
            "_seq": sequence,
        }
    )

    events.sort(key=lambda event: (event["time"], event["_seq"]))
    for index, event in enumerate(events):
        event["event_id"] = f"evt-{index + 1:04d}"
        event.pop("_seq", None)

    dataset: dict[str, Any] = {
        "format_version": 1,
        "seed": seed,
        "generator": "gsb_scheduler.generator.generate_dataset",
        "logical_clock": "integer_tick",
        "groups": list(GROUPS) + ["group-D"],
        "nodes": nodes,
        "jobs": jobs,
        "group_guarantees": {
            "group-A": {"cpu": 20, "mem_mb": 20000},
            "group-B": {"cpu": 16, "mem_mb": 16384},
            "group-C": {"cpu": 24, "mem_mb": 32768},
            "group-D": {"cpu": 25, "mem_mb": 25000},
        },
        "events": events,
        "notes": {
            "preemptible_rule": "only jobs with preemptible=true and above group guarantee may be victims",
            "placement_rule": "all required affinity tags must be present; quota uses estimated demand",
            "score_rule": "integer quota+affinity+load factors; tie by node_id ascending",
        },
    }
    dataset["dataset_hash"] = stable_hash(dataset)
    return dataset
