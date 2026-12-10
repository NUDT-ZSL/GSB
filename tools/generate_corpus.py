#!/usr/bin/env python3
"""Generate deterministic NightPatrol acceptance corpora and independent references."""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import oracle  # noqa: E402


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def clock(minutes: int) -> str:
    minutes %= 1440
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def random_atom(rng: random.Random, category: int | None = None) -> str:
    category = rng.randrange(5) if category is None else category % 5
    if category == 0:
        return f"brightness >= {rng.randint(60, 159)}"
    if category == 1:
        start = rng.randrange(360)
        end = (start + rng.randint(60, 299)) % 360
        return f"azimuth BETWEEN {start} AND {end}"
    if category == 2:
        low = rng.randrange(60)
        high = low + rng.randint(20, 99)
        return f"altitude BETWEEN {low} AND {high}"
    if category == 3:
        start = rng.randrange(1440)
        end = (start + rng.randint(30, 329)) % 1440
        return f'time BETWEEN "{clock(start)}" AND "{clock(end)}"'
    mask = 1 << rng.randrange(4)
    return f"(marker & {mask}) != 0"


def random_expression(rng: random.Random, depth: int = 5) -> str:
    kind = rng.randrange(10)
    if depth <= 0 or kind < 4:
        return random_atom(rng)
    if kind < 6:
        return f"(NOT {random_expression(rng, depth - 1)})"
    style = rng.randrange(3)
    conjunction = kind % 2 == 0
    operator = (" AND ", " && ", " 与 ")[style] if conjunction else (" OR ", " || ", " 或 ")[style]
    return f"({random_expression(rng, depth - 1)}{operator}{random_expression(rng, depth - 1)})"


def dense_expression(rng: random.Random) -> str:
    start = rng.randrange(360)
    span = rng.randint(330, 350)
    end = (start + span) % 360
    first = ("((brightness >= 70) AND (altitude BETWEEN 0 AND 120)) AND "
             '(time BETWEEN "20:00" AND "05:00")')
    with_marker = f"(({first}) AND (marker & 1))"
    return f"(({with_marker}) AND (azimuth BETWEEN {start} AND {end}))"


def make_target(rng: random.Random, index: int, dense: bool = False,
                ideal: bool = False) -> dict[str, object]:
    if ideal:
        return {"id": f"T-{index:06d}", "brightness": 120.0, "azimuth": 180.0,
                "altitude": 60.0, "time": "22:00", "marker": 15}
    if dense:
        time_minute = rng.randrange(1200, 1440) if rng.randrange(2) == 0 else rng.randrange(0, 301)
        return {"id": f"T-{index:06d}", "brightness": float(rng.randint(100, 150)),
                "azimuth": rng.random() * 360.0, "altitude": float(rng.randint(10, 110)),
                "time": clock(time_minute), "marker": 1 | (rng.randrange(16) & 14)}
    return {"id": f"T-{index:06d}", "brightness": rng.random() * 200.0,
            "azimuth": rng.random() * 360.0, "altitude": rng.random() * 120.0,
            "time": clock(rng.randrange(1440)), "marker": rng.randrange(16)}


def make_random_batch(name: str, target_count: int, view_count: int, seed: int,
                     dense: bool = False, depth: int = 5) -> dict[str, object]:
    rng = random.Random(seed)
    targets = [make_target(rng, i, dense=dense) for i in range(target_count)]
    views = []
    for v in range(view_count):
        expression = dense_expression(rng) if dense else random_expression(rng, depth)
        views.append({"id": f"V-{v:04d}", "entry_index": v, "expression": expression})
    return {"schema": "nightpatrol-batch/v1", "batch_id": name, "seed": seed,
            "target_count": target_count, "view_count": view_count,
            "targets": targets, "views": views}


def write_dataset(corpus: Path, name: str, batch: dict[str, object]) -> dict[str, object]:
    directory = corpus / name
    write_json(directory / "batch.json", batch)
    reference = oracle.reference_document(batch)
    write_json(directory / "reference.json", reference)
    write_json(directory / "oracle-result.json", oracle.evaluate_batch(batch))
    return {
        "name": name,
        "batch": str((directory / "batch.json").relative_to(corpus)),
        "reference": str((directory / "reference.json").relative_to(corpus)),
        "targets": batch.get("target_count", len(batch.get("targets", []))),
        "views": batch.get("view_count", len(batch.get("views", []))),
    }


def build_edge_batches() -> dict[str, dict[str, object]]:
    empty = {"schema": "nightpatrol-batch/v1", "batch_id": "EDGE-EMPTY", "targets": [],
             "views": [{"id": "EMPTY-TRUE", "expression": "TRUE"},
                       {"id": "EMPTY-FALSE", "expression": "FALSE"},
                       {"id": "EMPTY-NESTED",
                        "expression": "((NOT FALSE) AND (brightness >= 0) OR TRUE)"}]}

    solo_target = {"id": "T-SOLO", "brightness": 100.0, "azimuth": 0.0, "altitude": 0.0,
                   "time": "00:00", "marker": 1}
    single = {"schema": "nightpatrol-batch/v1", "batch_id": "EDGE-SINGLE",
              "targets": [solo_target],
              "views": [
                  {"id": "SOLO-GE", "expression": "brightness >= 100"},
                  {"id": "SOLO-GT", "expression": "brightness > 100"},
                  {"id": "SOLO-AZ-ZERO", "expression": "azimuth BETWEEN 0 AND 0"},
                  {"id": "SOLO-AZ-WRAP", "expression": "azimuth BETWEEN 350 AND 10"},
                  {"id": "SOLO-ALT", "expression": "altitude BETWEEN 0 AND 0"},
                  {"id": "SOLO-TIME", "expression": 'time BETWEEN "00:00" AND "00:00"'},
                  {"id": "SOLO-MARK", "expression": "(marker & 1) != 0"},
                  {"id": "SOLO-DEEP",
                   "expression": "((((brightness >= 100) AND (azimuth BETWEEN 350 AND 10)) "
                                 "AND (time BETWEEN \"00:00\" AND \"01:00\")) AND (marker & 1))"},
              ]}

    constant_targets = [make_target(random.Random(100 + i), i) for i in range(6)]
    constants = {"schema": "nightpatrol-batch/v1", "batch_id": "EDGE-CONSTANTS",
                 "targets": constant_targets,
                 "views": [
                     {"id": "ALWAYS-TRUE", "expression": "TRUE"},
                     {"id": "ALWAYS-FALSE", "expression": "FALSE"},
                     {"id": "NOT-TRUE", "expression": "NOT TRUE"},
                     {"id": "NESTED-CONST",
                      "expression": "((TRUE AND (TRUE OR FALSE)) AND NOT FALSE)"},
                     {"id": "SYMBOL-CONST", "expression": "true && !false"},
                 ]}

    repeat_rng = random.Random(777)
    repeat_targets = [make_target(repeat_rng, 0, ideal=True)]
    repeat_targets.extend(make_target(repeat_rng, i, dense=True) for i in range(1, 12))
    repeat = {"schema": "nightpatrol-batch/v1", "batch_id": "EDGE-REPEAT",
              "targets": repeat_targets,
              "views": [
                  {"id": "REP-BRIGHT", "expression": "brightness >= 50"},
                  {"id": "REP-AZ", "expression": "azimuth BETWEEN 0 AND 359"},
                  {"id": "REP-ALT", "expression": "altitude BETWEEN -10 AND 130"},
                  {"id": "REP-TIME", 'expression': 'time BETWEEN "20:00" AND "05:00"'},
                  {"id": "REP-MARK1", "expression": "(marker & 1) != 0"},
                  {"id": "REP-MARK2", "expression": "(marker & 2) != 0"},
                  {"id": "REP-NESTED",
                   "expression": "((brightness >= 80 AND altitude BETWEEN 0 AND 120) OR "
                                 "(marker & 1)) AND (azimuth BETWEEN 0 AND 360)"},
                  {"id": "REP-CHINESE", "expression": "亮度 >= 50 与 方位 >= 0"},
              ]}
    return {"empty": empty, "single": single, "constants": constants, "repeat": repeat}


def build_nested_batch() -> dict[str, object]:
    rng = random.Random(20261211)
    targets = [make_target(rng, i) for i in range(48)]
    handcrafted = [
        "((((brightness >= 0) AND (azimuth BETWEEN 0 AND 360)) AND (altitude BETWEEN -10 AND 200)) "
        'AND (time BETWEEN "00:00" AND "23:59")) AND (marker & 1)',
        "NOT ((brightness < 0) OR (azimuth < 0) OR (altitude < -100))",
        "((azimuth BETWEEN 350 AND 10) OR (azimuth BETWEEN 170 AND 190)) AND "
        '((time BETWEEN "22:00" AND "02:00") OR (time BETWEEN "12:00" AND "13:00"))',
        "brightness >= 100 && azimuth <= 180 || altitude > 60 && (marker & 4) != 0",
        "亮度 >= 80 或 (高度 BETWEEN 40 AND 100 与 方位 BETWEEN 90 AND 270)",
        "(((NOT (brightness < 10)) AND (marker == 3)) OR ((altitude >= 0) AND (time >= 720)))",
    ]
    views = [{"id": f"NESTED-HAND-{i:02d}", "expression": expression}
             for i, expression in enumerate(handcrafted)]
    for v in range(6, 14):
        views.append({"id": f"NESTED-RAND-{v:02d}", "expression": random_expression(rng, 8)})
    return {"schema": "nightpatrol-batch/v1", "batch_id": "NESTED-DEEP", "targets": targets,
            "views": views}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="artifacts/corpus")
    parser.add_argument("--seed", type=int, default=20261211)
    args = parser.parse_args()
    corpus = Path(args.out).resolve()
    corpus.mkdir(parents=True, exist_ok=True)
    manifest = []

    for name, batch in build_edge_batches().items():
        manifest.append(write_dataset(corpus, f"edge-{name}", batch))

    nested = build_nested_batch()
    manifest.append(write_dataset(corpus, "nested-deep", nested))

    dense = make_random_batch("DENSE-HIGH-HIT", 2048, 24, args.seed + 1, dense=True)
    dense_ref = oracle.evaluate_batch(dense)
    hit_cells = sum(v["hit_count"] for v in dense_ref["views"])
    dense_cells = dense["target_count"] * dense["view_count"]
    dense_meta = {"hit_cells": hit_cells, "cells": dense_cells,
                  "hit_ratio": hit_cells / dense_cells, "required_min": 0.90}
    write_json(corpus / "dense" / "dense-meta.json", dense_meta)
    assert dense_meta["hit_ratio"] > 0.90, dense_meta
    manifest.append(write_dataset(corpus, "dense", dense))

    base = make_random_batch("SCALE-BASE-1X", 1024, 16, args.seed + 2, depth=4)
    manifest.append(write_dataset(corpus, "scale-base", base))
    scaled = make_random_batch("SCALE-4X-COMBO", 4096, 64, args.seed + 3, depth=5)
    manifest.append(write_dataset(corpus, "scale-4x", scaled))

    write_json(corpus / "manifest.json", {"schema": "nightpatrol-corpus-manifest/v1",
                                          "seed": args.seed, "dense": dense_meta,
                                          "datasets": manifest})
    print(f"generated {len(manifest)} datasets under {corpus}")
    print(f"dense hit ratio={dense_meta['hit_ratio']:.4f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
