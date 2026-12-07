"""Deterministic scenario generation for regression and branch checks.

The generated timeline always contains:

* priority contention in one concentrated batch (high-priority writes win);
* a write that consumes the reserve margin exactly to zero;
* a later rejection at the exhausted boundary;
* a retention spike from a snapshot/clone;
* an incremental snapshot inserted before the last requests.

All capacities/sizes are expressed in MiB and the fixed-seed random stream only
chooses reproducible retention amounts, event kinds, write types and request
order inside the first batch.
"""

from __future__ import annotations

import random
from pathlib import Path

from .config import write_scenario
from .models import (
    PoolConfig,
    RetentionEvent,
    Scenario,
    VolumeConfig,
    WriteRequest,
    validate_scenario,
)

MIB = 1024 * 1024


def generate_scenario(seed: int = 20261208) -> Scenario:
    rng = random.Random(seed)
    physical = 256 * MIB

    volume_ids = ("VOL-A", "VOL-B", "VOL-C", "VOL-D")
    capacities_mib = (192, 128, 96, 64)
    priorities = (3, 2, 1, 0)
    volumes = tuple(
        VolumeConfig(volume_id, capacity_mib * MIB, priority)
        for volume_id, capacity_mib, priority in zip(
            volume_ids, capacities_mib, priorities, strict=True
        )
    )

    retention_a = rng.choice((8, 12, 16)) * MIB
    retention_b = rng.choice((4, 8)) * MIB
    events = [
        RetentionEvent(
            event_seq=1,
            batch_seq=0,
            volume_id="VOL-A",
            kind=rng.choice(("snapshot", "clone")),
            retained_bytes=retention_a,
        ),
        RetentionEvent(
            event_seq=2,
            batch_seq=0,
            volume_id="VOL-B",
            kind=rng.choice(("snapshot", "clone")),
            retained_bytes=retention_b,
        ),
    ]

    write_types = ("long_term_copy", "archive_replica", "cold_backup")
    first_batch_specs = [
        ("VOL-A", 72 * MIB),
        ("VOL-B", 96 * MIB),
        ("VOL-C", 40 * MIB),
        ("VOL-D", 64 * MIB),
    ]
    rng.shuffle(first_batch_specs)
    requests: list[WriteRequest] = []
    request_seq = 1
    for volume_id, bytes_value in first_batch_specs:
        requests.append(
            WriteRequest(
                request_seq=request_seq,
                batch_seq=1,
                batch_label="B1",
                volume_id=volume_id,
                bytes=bytes_value,
                write_type=rng.choice(write_types),
            )
        )
        request_seq += 1

    margin_after_batch_one = (
        physical - retention_a - retention_b - (72 + 96 + 40) * MIB
    )
    exact_boundary_bytes = margin_after_batch_one
    requests.append(
        WriteRequest(
            request_seq=request_seq,
            batch_seq=2,
            batch_label="B2",
            volume_id="VOL-D",
            bytes=exact_boundary_bytes,
            write_type=rng.choice(write_types),
        )
    )
    request_seq += 1

    requests.append(
        WriteRequest(
            request_seq=request_seq,
            batch_seq=3,
            batch_label="B3",
            volume_id="VOL-C",
            bytes=8 * MIB,
            write_type=rng.choice(write_types),
        )
    )
    request_seq += 1

    events.append(
        RetentionEvent(
            event_seq=3,
            batch_seq=4,
            volume_id="VOL-A",
            kind=rng.choice(("snapshot", "clone")),
            retained_bytes=40 * MIB,
        )
    )

    last_batch_specs = [("VOL-B", 16 * MIB), ("VOL-A", 8 * MIB)]
    rng.shuffle(last_batch_specs)
    for volume_id, bytes_value in last_batch_specs:
        requests.append(
            WriteRequest(
                request_seq=request_seq,
                batch_seq=5,
                batch_label="B5",
                volume_id=volume_id,
                bytes=bytes_value,
                write_type=rng.choice(write_types),
            )
        )
        request_seq += 1

    incremental_snapshot = RetentionEvent(
        event_seq=99,
        batch_seq=3,
        volume_id="VOL-C",
        kind="clone",
        retained_bytes=rng.choice((4, 6, 8)) * MIB,
    )

    scenario = Scenario(
        seed=seed,
        description=(
            "fixed-seed germplasm thin-pool scenario with priority contention, "
            "exact exhaustion, retention spike and incremental snapshot"
        ),
        pool=PoolConfig(
            physical_capacity_bytes=physical,
            exhaustion_threshold_bytes=0,
        ),
        volumes=volumes,
        retention_events=tuple(events),
        write_requests=tuple(requests),
        incremental_snapshot=incremental_snapshot,
    )
    validate_scenario(scenario)
    return scenario


def write_generated_scenario(
    path: str | Path,
    seed: int = 20261208,
) -> Scenario:
    scenario = generate_scenario(seed)
    write_scenario(path, scenario)
    return scenario
