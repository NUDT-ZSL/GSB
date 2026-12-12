from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import numpy as np


DEFAULT_CAPACITY: dict[str, Any] = {
    "schema_version": "shardflow.capacity/1.0",
    "entry_id": "core-archive-hub-01",
    "night_window": {
        "start": "2026-12-12T22:00:00+08:00",
        "deadline": "2026-12-13T08:00:00+08:00",
        "deadline_offset_s": 36000,
    },
    "queue_capacity": 200000,
    "admission": {"max_rate_per_s": 1000.0, "max_burst": 5000},
    "concurrency_levels": [8, 12, 16, 24, 32, 48, 64, 96, 128, 160, 192],
    "max_concurrency": 192,
    "service_time": {
        "size_curve": [
            {"bytes": 1048576, "seconds": 0.045},
            {"bytes": 8388608, "seconds": 0.360},
            {"bytes": 33554432, "seconds": 1.440},
        ],
        "concurrency_curve": [
            {"concurrency": 8, "multiplier": 1.00},
            {"concurrency": 12, "multiplier": 1.05},
            {"concurrency": 16, "multiplier": 1.10},
            {"concurrency": 24, "multiplier": 1.20},
            {"concurrency": 32, "multiplier": 1.28},
            {"concurrency": 48, "multiplier": 1.38},
            {"concurrency": 64, "multiplier": 1.45},
            {"concurrency": 96, "multiplier": 1.54},
            {"concurrency": 128, "multiplier": 1.61},
            {"concurrency": 160, "multiplier": 1.66},
            {"concurrency": 192, "multiplier": 1.70},
        ],
        "jitter": 0.08,
    },
    "bucket_s": 60,
    "stages": [
        {"name": "ingress_network", "capacity": 30000.0, "unit": "Mbit/s"},
        {"name": "commit_disk", "capacity": 4000.0, "unit": "MiB/s"},
        {"name": "cpu_slots", "capacity": 192.0, "unit": "workers"},
    ],
}


def _component_counts(n: int) -> list[int]:
    fractions = [0.7500, 0.1000, 0.0800, 0.0675, 0.0025]
    counts = [int(n * f) for f in fractions]
    counts[-1] += n - sum(counts)
    return counts


def generate_dataset(
    out_dir: Path,
    n_shards: int,
    n_cores: int,
    seed: int,
    span_s: float = 36000.0,
    retransmit_fraction: float = 0.08,
) -> dict[str, Any]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(seed)
    n_shards = int(n_shards)
    n_cores = int(n_cores)
    hot_cores = min(4, n_cores)
    hot_ids = rng.choice(n_cores, size=hot_cores, replace=False)

    counts = _component_counts(n_shards)
    ranges = [
        (0.0, span_s),
        (0.40 * span_s, 0.425 * span_s),
        (0.62 * span_s, 0.67 * span_s),
        (0.75 * span_s, 0.80 * span_s),
        (span_s - 40.0, span_s - 1.0),
    ]
    times_parts: list[np.ndarray] = []
    core_parts: list[np.ndarray] = []
    for comp, (count, (lo, hi)) in enumerate(zip(counts, ranges)):
        times = rng.uniform(lo, hi, size=count)
        if comp == 0:
            cores = rng.integers(0, n_cores, size=count, dtype=np.int32)
        elif comp == 1:
            # Main peak: a small set of camps dominates the hot tail.
            hot_mask = rng.random(count) < 0.45
            cores = rng.integers(0, n_cores, size=count, dtype=np.int32)
            cores[hot_mask] = hot_ids[rng.integers(0, hot_cores, size=int(hot_mask.sum()))]
        elif comp == 2:
            hot_mask = rng.random(count) < 0.30
            cores = rng.integers(0, n_cores, size=count, dtype=np.int32)
            cores[hot_mask] = hot_ids[rng.integers(0, hot_cores, size=int(hot_mask.sum()))]
        elif comp == 3:
            hot_mask = rng.random(count) < 0.65
            cores = rng.integers(0, n_cores, size=count, dtype=np.int32)
            cores[hot_mask] = hot_ids[rng.integers(0, hot_cores, size=int(hot_mask.sum()))]
        else:
            # Tail shards all belong to four named cores, producing an
            # auditable concentration of deadline gaps.
            cores = hot_ids[rng.integers(0, hot_cores, size=count)].astype(np.int32)
        times_parts.append(times)
        core_parts.append(cores.astype(np.int32))
    times = np.concatenate(times_parts)
    core_code = np.concatenate(core_parts)
    order = np.argsort(times, kind="stable")
    times = times[order]
    core_code = core_code[order]

    # Unique shard number within each core.
    counts_per_core = np.bincount(core_code, minlength=n_cores).astype(np.int64)
    starts_per_core = np.r_[0, np.cumsum(counts_per_core)[:-1]].astype(np.int64)
    core_order = np.argsort(core_code, kind="stable")
    sorted_core = core_code[core_order]
    shard_no = np.empty(n_shards, dtype=np.int64)
    shard_no[core_order] = (
        np.arange(n_shards, dtype=np.int64) - starts_per_core[sorted_core] + 1
    )

    # Lognormal shard sizes around 8 MiB, clipped to the declared useful range.
    sizes = rng.lognormal(mean=np.log(8.0 * 1024.0 * 1024.0), sigma=0.55, size=n_shards)
    sizes = np.clip(sizes, 1.0 * 1024.0 * 1024.0, 32.0 * 1024.0 * 1024.0).astype(np.int64)

    n_terminals = min(30, max(8, n_cores // 12))
    terminal_code = (core_code % n_terminals).astype(np.int32)
    core_ids = [f"CORE-{i + 1:04d}" for i in range(n_cores)]
    terminal_ids = [f"CAMP-{i + 1:02d}" for i in range(n_terminals)]

    n_retrans = int(round(n_shards * retransmit_fraction))
    retrans_idx = rng.choice(n_shards, size=n_retrans, replace=False)
    retrans_times = np.minimum(
        times[retrans_idx] + rng.uniform(3.0, 180.0, size=n_retrans),
        span_s - 0.5,
    )
    n_exact = max(1, int(round(n_shards * 0.004)))
    exact_idx = rng.choice(n_shards, size=n_exact, replace=False)

    total_reports = n_shards + n_retrans + n_exact
    core_rep = np.empty(total_reports, dtype=np.int32)
    shard_rep = np.empty(total_reports, dtype=np.int64)
    size_rep = np.empty(total_reports, dtype=np.int64)
    time_rep = np.empty(total_reports, dtype=np.float64)
    terminal_rep = np.empty(total_reports, dtype=np.int32)
    retrans_rep = np.empty(total_reports, dtype=np.int8)
    core_rep[:n_shards] = core_code
    shard_rep[:n_shards] = shard_no
    size_rep[:n_shards] = sizes
    time_rep[:n_shards] = times
    terminal_rep[:n_shards] = terminal_code
    retrans_rep[:n_shards] = 0
    core_rep[n_shards : n_shards + n_retrans] = core_code[retrans_idx]
    shard_rep[n_shards : n_shards + n_retrans] = shard_no[retrans_idx]
    size_rep[n_shards : n_shards + n_retrans] = sizes[retrans_idx]
    time_rep[n_shards : n_shards + n_retrans] = retrans_times
    terminal_rep[n_shards : n_shards + n_retrans] = terminal_code[retrans_idx]
    retrans_rep[n_shards : n_shards + n_retrans] = 1
    core_rep[n_shards + n_retrans :] = core_code[exact_idx]
    shard_rep[n_shards + n_retrans :] = shard_no[exact_idx]
    size_rep[n_shards + n_retrans :] = sizes[exact_idx]
    time_rep[n_shards + n_retrans :] = times[exact_idx]
    terminal_rep[n_shards + n_retrans :] = terminal_code[exact_idx]
    retrans_rep[n_shards + n_retrans :] = 1

    shuffle = rng.permutation(total_reports)
    shard_path = out_dir / "shards.csv"
    with shard_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "core_id",
                "shard_no",
                "shard_bytes",
                "upload_time_s",
                "terminal_location",
                "retransmit",
            ]
        )
        for i in shuffle:
            writer.writerow(
                [
                    core_ids[int(core_rep[i])],
                    int(shard_rep[i]),
                    int(size_rep[i]),
                    f"{float(time_rep[i]):.6f}",
                    terminal_ids[int(terminal_rep[i])],
                    int(retrans_rep[i]),
                ]
            )

    capacity = json.loads(json.dumps(DEFAULT_CAPACITY))
    capacity["night_window"]["deadline_offset_s"] = span_s
    capacity["generated_scale"] = {
        "target_shards": n_shards,
        "cores": n_cores,
        "reports": total_reports,
        "span_s": span_s,
        "seed": seed,
    }
    capacity_path = out_dir / "capacity.json"
    capacity_path.write_text(json.dumps(capacity, ensure_ascii=False, indent=2), encoding="utf-8")
    manifest = {
        "dataset_id": f"{n_shards}-shards",
        "shards": shard_path.name,
        "capacity": capacity_path.name,
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "dataset": str(out_dir),
        "shards": n_shards,
        "cores": n_cores,
        "reports": total_reports,
        "retransmit_reports": n_retrans,
        "exact_duplicate_reports": n_exact,
        "span_s": span_s,
        "shard_file_bytes": shard_path.stat().st_size,
    }
