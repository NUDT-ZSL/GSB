#!/usr/bin/env python3
"""Generate deterministic DFK masks, canonical references, and batch manifests."""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

import numpy as np

from dfk_common import (
    canonical_reference,
    deterministic_random_mask,
    write_mask,
    write_reference,
)

CLEARANCE_CELLS = 2


def category_grid(height: int, width: int, seed: int, obstacle: np.ndarray,
                  obstacle_code: int = 3) -> np.ndarray:
    rng = np.random.default_rng(seed)
    categories = rng.integers(0, 3, size=(height, width), dtype=np.int32)
    categories[obstacle] = obstacle_code
    return categories


def write_case(root: Path, suite: str, case_id: str, width: int, height: int,
               obstacle: np.ndarray, *, seed: int = 1, make_reference: bool = True,
               force_brute: bool = False) -> dict:
    obstacle = np.asarray(obstacle, dtype=bool).reshape(height, width)
    categories = category_grid(height, width, seed, obstacle)
    mask_path = root / suite / "masks" / f"{case_id}.mask"
    write_mask(mask_path, case_id, width, height, categories, obstacle)

    record = {
        "id": case_id,
        "mask": f"{suite}/masks/{case_id}.mask",
        "width": width,
        "height": height,
        "clearance_cells": CLEARANCE_CELLS,
        "obstacle_count": int(obstacle.sum()),
    }
    if make_reference:
        distance, owner_y, owner_x = canonical_reference(
            obstacle, force_brute=force_brute
        )
        ref_path = root / suite / "refs" / f"{case_id}.ref"
        write_reference(ref_path, case_id, width, height, distance, owner_y, owner_x)
        record["reference"] = f"{suite}/refs/{case_id}.ref"
    return record


def write_manifest(path: Path, batch_id: str, records: list[dict],
                   *, clearance_cells: int = CLEARANCE_CELLS) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema": "dfk.manifest/v1",
        "batch_id": batch_id,
        "clearance_cells": clearance_cells,
        "note": "Paths are relative to this manifest. Clearance is an integer cell radius.",
        "masks": records,
    }
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
                    encoding="utf-8")


def named_obstacles(width: int, height: int, points: list[tuple[int, int]]) -> np.ndarray:
    obstacle = np.zeros((height, width), dtype=bool)
    for y, x in points:
        obstacle[y, x] = True
    return obstacle


def ring_obstacle(height: int, width: int, thickness: int = 1) -> np.ndarray:
    obstacle = np.zeros((height, width), dtype=bool)
    obstacle[:thickness, :] = True
    obstacle[-thickness:, :] = True
    obstacle[:, :thickness] = True
    obstacle[:, -thickness:] = True
    return obstacle


def generate_correctness(root: Path) -> list[dict]:
    records: list[dict] = []

    all_obs = np.ones((64, 64), dtype=bool)
    records.append(write_case(root, "correctness", "shape_all_obstacle_64", 64, 64,
                              all_obs, seed=11, force_brute=True))

    empty = np.zeros((128, 128), dtype=bool)
    empty_cats = ((np.arange(128)[:, None] // 16 + np.arange(128)[None, :] // 16) % 2).astype(np.int32)
    mask_path = root / "correctness" / "masks" / "shape_empty_128.mask"
    write_mask(mask_path, "shape_empty_128", 128, 128, empty_cats, empty)
    d, oy, ox = canonical_reference(empty)
    write_reference(root / "correctness" / "refs" / "shape_empty_128.ref",
                    "shape_empty_128", 128, 128, d, oy, ox)
    records.append({
        "id": "shape_empty_128", "mask": "correctness/masks/shape_empty_128.mask",
        "reference": "correctness/refs/shape_empty_128.ref",
        "width": 128, "height": 128, "clearance_cells": CLEARANCE_CELLS,
        "obstacle_count": 0,
    })

    single = named_obstacles(64, 64, [(32, 32)])
    records.append(write_case(root, "correctness", "shape_single_64", 64, 64,
                              single, seed=12, force_brute=True))

    ring = ring_obstacle(128, 128, 1)
    records.append(write_case(root, "correctness", "shape_ring_128", 128, 128,
                              ring, seed=13, force_brute=True))

    band = ring_obstacle(256, 256, 4)
    records.append(write_case(root, "correctness", "shape_boundary_band_256", 256, 256,
                              band, seed=14))

    islands = deterministic_random_mask(256, 256, 0.03, 101, pattern="islands")
    records.append(write_case(root, "correctness", "shape_islands_256", 256, 256,
                              islands, seed=15))

    tie_two = named_obstacles(128, 96, [(48, 40), (48, 80)])
    records.append(write_case(root, "correctness", "tie_two_row_128", 128, 96,
                              tie_two, seed=21, force_brute=True))

    tie_four = named_obstacles(121, 121, [(30, 40), (30, 80), (70, 40), (70, 80)])
    records.append(write_case(root, "correctness", "tie_four_corners_121", 121, 121,
                              tie_four, seed=22, force_brute=True))

    tie_eight_points = [
        (48, 28), (48, 68), (28, 48), (68, 48),
        (36, 32), (36, 64), (60, 32), (60, 64),
    ]
    tie_eight = named_obstacles(96, 96, tie_eight_points)
    records.append(write_case(root, "correctness", "tie_eight_circle_96", 96, 96,
                              tie_eight, seed=23, force_brute=True))

    tie_diagonal = named_obstacles(100, 100, [(20, 20), (80, 80), (20, 80), (80, 20)])
    records.append(write_case(root, "correctness", "tie_diagonal_corners_100", 100, 100,
                              tie_diagonal, seed=24, force_brute=True))

    for index in range(8):
        obstacle = deterministic_random_mask(256, 256, 0.01, 200 + index)
        records.append(write_case(root, "correctness", f"random_sparse_256_{index:02d}",
                                  256, 256, obstacle, seed=2000 + index))

    for index in range(8):
        obstacle = deterministic_random_mask(128, 128, 0.60, 300 + index)
        records.append(write_case(root, "correctness", f"random_dense_128_{index:02d}",
                                  128, 128, obstacle, seed=3000 + index))

    extreme_islands = deterministic_random_mask(512, 512, 0.04, 401, pattern="islands")
    records.append(write_case(root, "correctness", "extreme_islands_512", 512, 512,
                              extreme_islands, seed=4001))

    extreme_edge = ring_obstacle(512, 512, 3)
    edge_rng = np.random.default_rng(402)
    edge_cells = edge_rng.choice(512, size=120, replace=False)
    extreme_edge[0, edge_cells[:60]] = True
    extreme_edge[-1, edge_cells[60:]] = True
    extreme_edge[edge_cells[:40], 0] = True
    extreme_edge[edge_cells[40:80], -1] = True
    records.append(write_case(root, "correctness", "extreme_edge_band_512", 512, 512,
                              extreme_edge, seed=4002))

    extreme_many = deterministic_random_mask(512, 512, 0.08, 403, pattern="islands")
    records.append(write_case(root, "correctness", "extreme_many_islands_512", 512, 512,
                              extreme_many, seed=4003))

    mixed = deterministic_random_mask(512, 512, 0.25, 501)
    records.append(write_case(root, "correctness", "mixed_random_512", 512, 512,
                              mixed, seed=5001))

    write_manifest(root / "correctness.json", "correctness-all-morphologies", records)
    return records


def generate_order_manifests(root: Path, correctness_records: list[dict]) -> None:
    selected_ids = [
        "shape_all_obstacle_64",
        "shape_empty_128",
        "shape_single_64",
        "shape_ring_128",
        "shape_boundary_band_256",
        "shape_islands_256",
        "tie_two_row_128",
        "tie_four_corners_121",
        "tie_eight_circle_96",
        "tie_diagonal_corners_100",
        "extreme_islands_512",
        "extreme_edge_band_512",
    ]
    by_id = {record["id"]: record for record in correctness_records}
    selected = [by_id[case_id] for case_id in selected_ids]

    def order_record(record: dict) -> dict:
        item = dict(record)
        return item

    write_manifest(root / "order_forward.json", "order-forward",
                   [order_record(item) for item in selected])
    write_manifest(root / "order_reverse.json", "order-reverse",
                   [order_record(item) for item in reversed(selected)])

    rng = np.random.default_rng(771)
    shuffled = selected.copy()
    rng.shuffle(shuffled)
    write_manifest(root / "order_shuffled.json", "order-shuffled-seed771",
                   [order_record(item) for item in shuffled])

    chunk_a_sizes = [2, 3, 7]
    cursor = 0
    for chunk_index, size in enumerate(chunk_a_sizes):
        part = selected[cursor:cursor + size]
        cursor += size
        write_manifest(root / f"order_chunk_a_{chunk_index}.json",
                       f"order-chunk-a-{chunk_index}", [order_record(item) for item in part])

    shuffled_b = selected.copy()
    rng = np.random.default_rng(913)
    rng.shuffle(shuffled_b)
    write_manifest(root / "order_chunk_b_0.json", "order-chunk-b-0",
                  [order_record(item) for item in shuffled_b[:6]])
    write_manifest(root / "order_chunk_b_1.json", "order-chunk-b-1",
                  [order_record(item) for item in shuffled_b[6:]])

    index = {
        "selected_ids": selected_ids,
        "manifests": [
            "order_forward.json", "order_reverse.json", "order_shuffled.json",
            "order_chunk_a_0.json", "order_chunk_a_1.json", "order_chunk_a_2.json",
            "order_chunk_b_0.json", "order_chunk_b_1.json",
        ],
    }
    (root / "order_index.json").write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8")


def generate_performance(root: Path) -> dict[str, list[dict]]:
    perf_records: list[dict] = []
    patterns = [
        ("random", 0.01), ("islands", 0.02), ("random", 0.15),
        ("islands", 0.05), ("random", 0.35), ("random", 0.60),
    ]
    for index in range(192):
        pattern, ratio = patterns[index % len(patterns)]
        obstacle = deterministic_random_mask(512, 512, ratio, 1000 + index, pattern=pattern)
        case_id = f"perf_mixed_{index:04d}"
        record = write_case(root, "perf", case_id, 512, 512, obstacle,
                            seed=10000 + index, make_reference=False)
        perf_records.append(record)
    write_manifest(root / "perf_mixed_512.json", "perf-mixed-512", perf_records)

    sparse_records: list[dict] = []
    for index in range(48):
        obstacle = deterministic_random_mask(512, 512, 0.01, 2000 + index)
        sparse_records.append(write_case(
            root, "sparse", f"sparse_512_{index:02d}", 512, 512, obstacle,
            seed=20000 + index))
    write_manifest(root / "sparse_512.json", "sparse-1pct-512", sparse_records)

    dense_records: list[dict] = []
    for index in range(48):
        obstacle = deterministic_random_mask(512, 512, 0.60, 3000 + index)
        dense_records.append(write_case(
            root, "dense", f"dense_512_{index:02d}", 512, 512, obstacle,
            seed=30000 + index))
    write_manifest(root / "dense_512.json", "dense-60pct-512", dense_records)

    extreme_records: list[dict] = []
    for index in range(96):
        kind = index % 3
        if kind == 0:
            obstacle = deterministic_random_mask(512, 512, 0.05, 4000 + index,
                                                  pattern="islands")
            case_id = f"extreme_batch_islands_{index:03d}"
        elif kind == 1:
            obstacle = ring_obstacle(512, 512, 3)
            rng = np.random.default_rng(4100 + index)
            positions = rng.integers(0, 512, size=40)
            obstacle[0, positions[:10]] = True
            obstacle[-1, positions[10:20]] = True
            obstacle[positions[20:30], 0] = True
            obstacle[positions[30:], -1] = True
            case_id = f"extreme_batch_edge_{index:03d}"
        else:
            obstacle = np.zeros((512, 512), dtype=bool)
            case_id = f"extreme_batch_empty_{index:03d}"
        extreme_records.append(write_case(
            root, "extreme", case_id, 512, 512, obstacle,
            seed=40000 + index))
    write_manifest(root / "extreme_512.json", "extreme-islands-edge-empty-512",
                    extreme_records)

    repeat_records = []
    for index in range(32):
        source = perf_records[index]
        repeat_records.append({
            "id": f"repeat_{index:02d}",
            "mask": source["mask"],
            "width": 512,
            "height": 512,
            "clearance_cells": CLEARANCE_CELLS,
            "obstacle_count": source["obstacle_count"],
        })
    write_manifest(root / "repeat_512.json", "repeat-fixed-512", repeat_records)

    mem_256 = deterministic_random_mask(256, 256, 0.60, 9001)
    mem_256_record = write_case(root, "memory", "mem_scale_256", 256, 256,
                                 mem_256, seed=90001, make_reference=False)
    write_manifest(root / "mem_256.json", "memory-scale-256", [mem_256_record])

    mem_2048 = deterministic_random_mask(2048, 2048, 0.60, 9001)
    mem_2048_record = write_case(root, "memory", "mem_scale_2048", 2048, 2048,
                                 mem_2048, seed=90002, make_reference=False)
    write_manifest(root / "mem_2048.json", "memory-scale-2048", [mem_2048_record])

    return {
        "perf_mixed_512": perf_records,
        "sparse_512": sparse_records,
        "dense_512": dense_records,
        "extreme_512": extreme_records,
        "repeat_512": repeat_records,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[1] / "workloads" / "generated"))
    parser.add_argument("--clean", action="store_true", help="remove generated tree first")
    args = parser.parse_args()
    root = Path(args.root)
    if args.clean and root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True, exist_ok=True)

    correctness = generate_correctness(root)
    generate_order_manifests(root, correctness)
    workloads = generate_performance(root)

    index = {
        "root": str(root),
        "correctness_masks": len(correctness),
        "performance_masks": {key: len(value) for key, value in workloads.items()},
        "clearance_cells": CLEARANCE_CELLS,
    }
    (root / "generation_index.json").write_text(
        json.dumps(index, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(index, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
