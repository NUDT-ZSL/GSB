#!/usr/bin/env python3
"""Create deterministic chunk-size plans for the four acceptance arrival modes."""

from __future__ import annotations

import argparse
from pathlib import Path

MAGIC = b"INK1"


def write_plan(path: Path, sizes: list[int]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="ascii") as handle:
        for size in sizes:
            handle.write(f"{size}\n")


def plan_from_boundaries(length: int, boundaries: list[int]) -> list[int]:
    sizes: list[int] = []
    cursor = 0
    for boundary in sorted(set(boundaries)):
        boundary = min(max(boundary, cursor), length)
        if boundary > cursor:
            sizes.append(boundary - cursor)
            cursor = boundary
    return sizes


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("stream", type=Path)
    parser.add_argument("--out-dir", type=Path, default=Path("data/plans"))
    parser.add_argument("--utf8-every", type=int, default=97)
    args = parser.parse_args()

    data = args.stream.read_bytes()
    stem = args.stream.stem
    args.out_dir.mkdir(parents=True, exist_ok=True)

    marker_boundaries: list[int] = []
    start = 0
    while True:
        position = data.find(MAGIC, start)
        if position < 0:
            break
        marker_boundaries.extend([position + 1, position + 3])
        start = position + 1
    marker_plan = plan_from_boundaries(len(data), marker_boundaries)
    write_plan(args.out_dir / f"{stem}.marker-mid.plan", marker_plan)

    escape_boundaries: list[int] = []
    occurrences = 0
    index = 0
    while index < len(data):
        byte = data[index]
        boundary = False
        if byte == 0x5C:
            boundary = True
        elif 0xC0 <= byte <= 0xF7 and index + 1 < len(data):
            boundary = True
        if boundary:
            occurrences += 1
            if occurrences % args.utf8_every == 0:
                escape_boundaries.append(index + 1)
        index += 1
    escape_plan = plan_from_boundaries(len(data), escape_boundaries)
    write_plan(args.out_dir / f"{stem}.utf8-escape.plan", escape_plan)

    pattern = [1, 2, 3, 5, 257, 16384, 7, 8192, 65536, 11, 131072, 17]
    burst_plan: list[int] = []
    remaining = len(data)
    pattern_index = 0
    while remaining > 0:
        chunk = min(pattern[pattern_index % len(pattern)], remaining)
        burst_plan.append(chunk)
        remaining -= chunk
        pattern_index += 1
    write_plan(args.out_dir / f"{stem}.burst.plan", burst_plan)

    print(
        f"{stem}: marker_mid_chunks={len(marker_plan)} "
        f"utf8_escape_chunks={len(escape_plan)} burst_chunks={len(burst_plan)}"
    )


if __name__ == "__main__":
    main()
