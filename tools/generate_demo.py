#!/usr/bin/env python3
"""Generate a repeatable local rollout input set and optional high-rate peak."""

from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path


VERSIONS = [
    {
        "version_id": "legacy",
        "peak_memory_mib": 280,
        "init_ticks": 0,
        "aliases": ["old", "Handsign-V1"],
    },
    {
        "version_id": "candidate",
        "peak_memory_mib": 420,
        "init_ticks": 4,
        "aliases": ["new", "Handsign-V2"],
    },
    {
        "version_id": "stable",
        "peak_memory_mib": 300,
        "init_ticks": 2,
        "aliases": ["steady", "Handsign-Stable"],
    },
    {
        "version_id": "experimental",
        "peak_memory_mib": 500,
        "init_ticks": 6,
        "aliases": ["exp", "Handsign-Experimental"],
    },
]


def build_config(*, peak_multiplier: float, base_rate: int) -> dict:
    return {
        "memory_limit_mib": 700,
        "average_rate": base_rate,
        "initial_version": "legacy",
        "peaks": {
            "multiplier": peak_multiplier,
            "overlap_note": "peaks intentionally overlap switch windows and rollback",
        },
        "phases": [
            {
                "phase_id": "baseline",
                "start_tick": 0,
                "end_tick": 80,
                "target_ratios": {"legacy": 1.0},
            },
            {
                "phase_id": "canary",
                "start_tick": 80,
                "end_tick": 190,
                "window_end": 88,
                "target_ratios": {"legacy": 0.8, "candidate": 0.2},
            },
            {
                "phase_id": "half",
                "start_tick": 190,
                "end_tick": 300,
                "window_end": 198,
                "target_ratios": {"legacy": 0.5, "candidate": 0.5},
            },
            {
                "phase_id": "majority",
                "start_tick": 300,
                "end_tick": 410,
                "window_end": 310,
                "target_ratios": {"candidate": 0.75, "stable": 0.25},
            },
            {
                "phase_id": "broad",
                "start_tick": 410,
                "end_tick": 520,
                "window_end": 422,
                "target_ratios": {"candidate": 0.6, "stable": 0.4},
            },
            {
                "phase_id": "all-classes",
                "start_tick": 520,
                "end_tick": 620,
                "window_end": 530,
                "target_ratios": {
                    "candidate": 0.3,
                    "stable": 0.3,
                    "experimental": 0.4,
                },
            },
        ],
        "rollbacks": [
            {
                "rollback_id": "rollback-after-broad",
                "effective_tick": 560,
                "target_version": "legacy",
                "source_versions": ["candidate", "stable", "experimental"],
                "condition": "manual emergency rollback after teacher feedback",
            }
        ],
    }


def build_request_counts(total: int, peak_multiplier: float) -> list[int]:
    weights: list[float] = []
    peak_intervals = (
        (78, 96),
        (188, 206),
        (298, 318),
        (408, 430),
        (518, 540),
        (552, 568),
    )
    for tick in range(620):
        weight = 1.0
        if any(start <= tick < end for start, end in peak_intervals):
            weight = max(1.0, peak_multiplier)
        weights.append(weight)
    scale = total / sum(weights)
    raw = [weight * scale for weight in weights]
    counts = [int(value) for value in raw]
    remaining = total - sum(counts)
    remainder_order = sorted(
        range(len(raw)),
        key=lambda index: (-(raw[index] - counts[index]), index),
    )
    for index in remainder_order[:remaining]:
        counts[index] += 1
    return counts


def generate(out_dir: Path, total: int, peak_multiplier: float) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    counts = build_request_counts(total, peak_multiplier)
    base_rate = max(1, int(round(statistics.median(counts))))
    request_index = 0
    with (out_dir / "requests.jsonl").open("w", encoding="utf-8") as handle:
        for tick, count in enumerate(counts):
            for local in range(count):
                request = {
                    "request_id": f"req-{request_index:08d}",
                    "arrival_tick": tick,
                    "class_id": f"class-{local % 16:02d}",
                    "video_duration": 30 + local % 120,
                    "priority": local % 5,
                    "requested_version": "handsign-v1"
                    if local % 97 == 0
                    else None,
                }
                if request["requested_version"] is None:
                    request.pop("requested_version")
                handle.write(json.dumps(request, ensure_ascii=False) + "\n")
                request_index += 1
    (out_dir / "versions.json").write_text(
        json.dumps({"versions": VERSIONS}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    config = build_config(peak_multiplier=peak_multiplier, base_rate=base_rate)
    (out_dir / "config.json").write_text(
        json.dumps(config, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (out_dir / "manifest.json").write_text(
        json.dumps(
            {
                "request_count": request_index,
                "tick_count": len(counts),
                "peak_multiplier": peak_multiplier,
                "base_rate": base_rate,
                "files": ["requests.jsonl", "versions.json", "config.json"],
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="examples/demo")
    parser.add_argument("--requests", type=int, default=50_000)
    parser.add_argument("--peak-multiplier", type=float, default=5.0)
    args = parser.parse_args()
    generate(Path(args.out), args.requests, args.peak_multiplier)


if __name__ == "__main__":
    main()

