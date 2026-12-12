#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import random
from pathlib import Path


def write_jsonl(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")))
            handle.write("\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate a peak-swap inspection batch.")
    parser.add_argument("--out", default="sample_data")
    parser.add_argument("--requests", type=int, default=100_000)
    parser.add_argument("--replicas", type=int, default=8)
    parser.add_argument("--seed", type=int, default=20261212)
    parser.add_argument("--invalid-artifact", action="store_true")
    args = parser.parse_args()

    if not 3 <= args.replicas <= 8:
        raise SystemExit("--replicas must be between 3 and 8")
    if not 30_000 <= args.requests <= 100_000:
        raise SystemExit("--requests must be between 30000 and 100000")

    random.seed(args.seed)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    replicas = [
        {
            "replica_id": f"replica-{index + 1}",
            "resource_pool": f"pool-{index % 2 + 1}",
            "vram_budget_mb": 8192,
            "max_concurrency": 8,
        }
        for index in range(args.replicas)
    ]
    artifacts = []
    for index in range(3):
        available = 16
        checksum = f"sha256:model-v{index}-ok"
        if args.invalid_artifact and index == 2:
            available = 14
        artifacts.append({
            "artifact_id": f"artifact-v{index}",
            "version": f"v{index}",
            "size_bytes": int((1.8 + index * 0.2) * 1024**3),
            "resident_vram_mb": 2200 + index * 300,
            "load_time_p50_ms": 180 + index * 40,
            "load_time_p95_ms": 420 + index * 80,
            "shard_count": 16,
            "available_shards": available,
            "checksum": checksum,
            "checksum_actual": checksum if available == 16 else f"sha256:model-v{index}-bad",
            "initial": index == 0,
        })

    requests = []
    start = 1_786_000_000.0
    first_peak = start + 180
    second_peak = start + 420
    for index in range(args.requests):
        if index < args.requests * 0.45:
            arrival = random.uniform(start, first_peak + 2)
        elif index < args.requests * 0.72:
            arrival = random.uniform(first_peak, first_peak + 8)
        else:
            arrival = random.uniform(first_peak + 8, start + 900)
        requests.append({
            "request_id": f"req-{index:06d}",
            "segment_id": f"segment-{index % 600:04d}",
            "terminal_id": f"terminal-{index % 48:03d}",
            "size_bytes": random.randint(800_000, 32_000_000),
            "arrival": round(arrival, 6),
            "deadline_s": random.choice([1.0, 1.5, 2.0, 3.0]),
        })
    requests.sort(key=lambda item: item["arrival"])

    first_wave = max(2, min(args.replicas, 4))
    second_wave = max(0, min(6 - first_wave, args.replicas - first_wave))
    if first_wave + second_wave < 2:
        second_wave = 1
    events = []
    for replica_index in range(first_wave):
        replica_id = f"replica-{replica_index + 1}"
        events.extend([
            {
                "replica_id": replica_id,
                "event_type": "swap_start",
                "time": first_peak,
                "from_artifact": "artifact-v0",
                "to_artifact": "artifact-v1",
            },
            {
                "replica_id": replica_id,
                "event_type": "swap_end",
                "time": first_peak + 4.0,
                "from_artifact": "artifact-v0",
                "to_artifact": "artifact-v1",
                "status": "success",
            },
        ])
    for replica_index in range(first_wave, first_wave + second_wave):
        replica_id = f"replica-{replica_index + 1}"
        events.extend([
            {
                "replica_id": replica_id,
                "event_type": "swap_start",
                "time": second_peak,
                "from_artifact": "artifact-v1",
                "to_artifact": "artifact-v2",
            },
            {
                "replica_id": replica_id,
                "event_type": "swap_end",
                "time": second_peak + 3.0,
                "from_artifact": "artifact-v1",
                "to_artifact": "artifact-v2",
                "status": "success" if not args.invalid_artifact else "failed",
                "reason": "" if not args.invalid_artifact else "artifact shards missing",
            },
        ])

    (out / "replicas.json").write_text(
        json.dumps(replicas, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (out / "artifacts.json").write_text(
        json.dumps(artifacts, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    write_jsonl(out / "requests.ndjson", requests)
    write_jsonl(out / "events.ndjson", events)
    print(f"generated {args.requests} requests, {args.replicas} replicas, {len(events)//2} swaps in {out}")


if __name__ == "__main__":
    main()
