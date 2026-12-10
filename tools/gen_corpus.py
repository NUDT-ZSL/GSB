#!/usr/bin/env python3
"""Deterministic archaeological trench corpus generator.

The generated files are deliberately self-contained text files:
  frame.jsonl       population frame (all trenches, attributes only)
  trenches.jsonl    observed excavation records (full/partial/missing)
  truth.jsonl       independent full counts, used only by the oracle/verifier
  reference.json    full-reference densities and counts
  injection.json    ground truth for the missing-selection experiment
  config.json       layer cuts, area bins, sampling and diagnostic parameters

The kernel never reads truth.jsonl or injection.json.  They exist so an
independent acceptance checker can score the kernel.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
from collections import defaultdict


CATEGORIES = ["pottery", "charcoal", "microlith", "bone"]
BASE_DENSITY = {
    "pottery": 4.0,
    "charcoal": 1.2,
    "microlith": 0.060,
    "bone": 0.50,
}
SLOPE_FACTOR = {
    "pottery": 1.10,
    "charcoal": 1.35,
    "microlith": 1.00,
    "bone": 1.00,
}
HOTSPOT_FACTOR = {
    "pottery": 1.80,
    "charcoal": 1.00,
    "microlith": 1.00,
    "bone": 1.00,
}
LAYER_FACTOR = {
    "pottery": [0.85, 0.95, 1.05, 1.00, 0.92, 1.12],
    "charcoal": [1.15, 0.90, 1.00, 1.10, 0.85, 1.00],
    "microlith": [0.70, 0.80, 1.20, 1.30, 1.00, 0.90],
    "bone": [1.00, 1.00, 1.00, 1.00, 1.00, 1.00],
}
VISIBILITY = {
    "pottery": 0.95,
    "charcoal": 0.50,
    "microlith": 0.28,
    "bone": 0.65,
}


def poisson(rng: random.Random, lam: float) -> int:
    if lam <= 0.0:
        return 0
    if lam < 30.0:
        limit = math.exp(-lam)
        product = 1.0
        count = 0
        while True:
            count += 1
            product *= rng.random()
            if product <= limit:
                return count - 1
    value = int(round(rng.gauss(lam, math.sqrt(lam))))
    return max(0, value)


def area_factor(category: str, area: float) -> float:
    if category == "pottery":
        factor = 1.0
        if area > 18.0:
            factor += 0.20
        if area < 6.0:
            factor -= 0.08
        return factor
    if category == "charcoal":
        return 1.10 if area > 18.0 else 1.0
    if category == "microlith":
        if area < 8.0:
            return 0.45
        if area < 18.0:
            return 0.90
        return 2.10
    return 1.0


def expected_density(category: str, layer: int, area: float, slope: bool,
                     hotspot: float) -> float:
    value = BASE_DENSITY[category] * LAYER_FACTOR[category][layer]
    if slope:
        value *= SLOPE_FACTOR[category]
    value *= 1.0 + (HOTSPOT_FACTOR[category] - 1.0) * hotspot
    value *= area_factor(category, area)
    return value


def build_units(rng: random.Random, n: int):
    units = []
    for i in range(n):
        layer = rng.randrange(6)
        area = math.exp(math.log(9.0) + rng.gauss(0.0, 0.55))
        area = min(45.0, max(3.0, area))
        x = rng.random() * 200.0
        y = rng.random() * 150.0
        slope = x > 140.0
        hotspot = math.exp(-(((x - 172.0) ** 2 + (y - 62.0) ** 2) / (2.0 * 24.0 ** 2)))
        zone = "east_slope" if slope else "floor"
        trench_effect = math.exp(rng.gauss(0.0, 0.12))
        counts = {}
        for category in CATEGORIES:
            lam = expected_density(category, layer, area, slope, hotspot)
            counts[category] = poisson(rng, lam * area * trench_effect)
        units.append({
            "trench_id": f"T{i:07d}",
            "area_m2": round(area, 6),
            "layer": f"L{layer + 1}",
            "x": round(x, 5),
            "y": round(y, 5),
            "zone": zone,
            "hotspot": hotspot,
            "counts": counts,
        })
    return units


def missing_probability(unit) -> float:
    area = unit["area_m2"]
    if unit["zone"] == "floor":
        probability = 0.015
    elif unit["hotspot"] > 0.55:
        probability = 0.45
    else:
        probability = 0.12
    # Large trenches carry a different density profile (especially microliths);
    # losing them preferentially is the area-correlated selection channel.
    if area > 18.0:
        probability += 0.12
    elif area < 6.0:
        probability -= 0.005
    return min(0.92, max(0.0, probability))


def partial_probability(unit) -> float:
    return 0.08 if unit["zone"] == "east_slope" else 0.02


def make_records(rng: random.Random, units, tile_size: float, response_threshold: float):
    records = []
    injected = []
    benign = []
    for unit in units:
        p_missing = missing_probability(unit)
        p_partial = partial_probability(unit)
        u = rng.random()
        if u < p_missing:
            completeness = "missing"
            observed_categories = []
            observed_counts = {}
        elif u < p_missing + p_partial:
            completeness = "partial"
            observed_categories = [
                category
                for category in CATEGORIES
                if rng.random() < VISIBILITY[category]
            ]
            if not observed_categories:
                observed_categories = ["pottery"]
            observed_counts = {
                category: unit["counts"][category] for category in observed_categories
            }
        else:
            completeness = "complete"
            observed_categories = list(CATEGORIES)
            observed_counts = dict(unit["counts"])
        record = {
            "trench_id": unit["trench_id"],
            "area_m2": unit["area_m2"],
            "layer": unit["layer"],
            "x": unit["x"],
            "y": unit["y"],
            "zone": unit["zone"],
            "completeness": completeness,
            "observed_categories": observed_categories,
            "counts": observed_counts,
        }
        records.append(record)

    # The injected selection region is the set of slope tiles whose complete-record
    # response collapses.  The kernel has to recover that region from coordinates,
    # area and completeness alone.
    frame_area = defaultdict(float)
    complete_area = defaultdict(float)
    units_by_id = {unit["trench_id"]: unit for unit in units}
    for record in records:
        unit = units_by_id[record["trench_id"]]
        key = (int(math.floor(unit["x"] / tile_size)),
               int(math.floor(unit["y"] / tile_size)))
        frame_area[key] += unit["area_m2"]
        if record["completeness"] == "complete":
            complete_area[key] += unit["area_m2"]
    for record in records:
        unit = units_by_id[record["trench_id"]]
        if record["completeness"] == "complete":
            continue
        key = (int(math.floor(unit["x"] / tile_size)),
               int(math.floor(unit["y"] / tile_size)))
        response = complete_area[key] / frame_area[key] if frame_area[key] > 0 else 0.0
        if response < response_threshold:
            injected.append(unit["trench_id"])
        else:
            benign.append(unit["trench_id"])
    return records, injected, benign


def write_jsonl(path: str, rows) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")))
            handle.write("\n")


def write_config(path: str, seed: int, coverage_experiments: int, coverage_sample: int) -> None:
    config = {
        "categories": CATEGORIES,
        "layer_splits": [
            {
                "id": "layer_6way",
                "groups": [[f"L{i}"] for i in range(1, 7)],
                "group_names": [f"L{i}" for i in range(1, 7)],
            },
            {
                "id": "layer_3way",
                "groups": [["L1", "L2"], ["L3", "L4"], ["L5", "L6"]],
                "group_names": ["upper", "middle", "lower"],
            },
            {
                "id": "layer_2way",
                "groups": [["L1", "L2", "L3"], ["L4", "L5", "L6"]],
                "group_names": ["upper", "lower"],
            },
            {"id": "layer_all", "groups": [["L1", "L2", "L3", "L4", "L5", "L6"]]},
        ],
        "area_bin_schemes": [
            {
                "id": "area_4bin",
                "edges": [0, 6, 10, 18, 1000000],
                "names": ["area[0,6)", "area[6,10)", "area[10,18)", "area[18,inf)"],
            },
            {
                "id": "area_3bin",
                "edges": [0, 8, 16, 1000000],
                "names": ["area[0,8)", "area[8,16)", "area[16,inf)"],
            },
            {
                "id": "area_2bin",
                "edges": [0, 10, 1000000],
                "names": ["area[0,10)", "area[10,inf)"],
            },
        ],
        "main_layer_split": "layer_3way",
        "main_area_scheme": "area_4bin",
        "sampling": {
            "bootstrap_reps": 200,
            "coverage_experiments": coverage_experiments,
            "coverage_sample_size": coverage_sample,
            "confidence": 0.95,
            "ci_inflation": 1.25,
            "ci_inflation_by_category": {
                "pottery": 1.6,
                "charcoal": 1.3,
                "microlith": 1.1,
                "bone": 0.98,
            },
            "seed": seed,
        },
        "diagnostics": {
            "k_neighbors": 12,
            "grid_size_m": 10.0,
            "tile_size_m": 18.0,
            "selection_response_threshold": 0.75,
            "group_response_threshold": 0.85,
            "selection_relative_threshold": 0.02,
            "zone_gap_threshold": 0.15,
            "supplementary_limit": 20000,
            "batch_size": 4096,
        },
    }
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(config, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True)
    parser.add_argument("--trenches", type=int, default=120000)
    parser.add_argument("--seed", type=int, default=20261211)
    parser.add_argument("--coverage-experiments", type=int, default=200)
    parser.add_argument("--coverage-sample", type=int, default=12000)
    args = parser.parse_args()

    os.makedirs(args.out, exist_ok=True)
    rng = random.Random(args.seed)
    units = build_units(rng, args.trenches)
    records, injected, benign = make_records(rng, units, tile_size=18.0,
                                             response_threshold=0.75)

    total_area = sum(unit["area_m2"] for unit in units)
    totals = {
        category: sum(unit["counts"][category] for unit in units)
        for category in CATEGORIES
    }
    reference = {
        "schema": "archaeodensity/reference/v1",
        "categories": CATEGORIES,
        "total_area_m2": total_area,
        "count": totals,
        "density": {category: totals[category] / total_area for category in CATEGORIES},
        "generated_from": "truth.jsonl",
        "seed": args.seed,
        "trenches": args.trenches,
    }

    frame_rows = []
    truth_rows = []
    for unit in units:
        frame_rows.append({
            "trench_id": unit["trench_id"],
            "area_m2": unit["area_m2"],
            "layer": unit["layer"],
            "x": unit["x"],
            "y": unit["y"],
            "zone": unit["zone"],
        })
        truth_rows.append({
            "trench_id": unit["trench_id"],
            "area_m2": unit["area_m2"],
            "layer": unit["layer"],
            "zone": unit["zone"],
            "counts": unit["counts"],
        })

    write_jsonl(os.path.join(args.out, "frame.jsonl"), frame_rows)
    write_jsonl(os.path.join(args.out, "trenches.jsonl"), records)
    write_jsonl(os.path.join(args.out, "truth.jsonl"), truth_rows)
    with open(os.path.join(args.out, "reference.json"), "w", encoding="utf-8") as handle:
        json.dump(reference, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    write_config(os.path.join(args.out, "config.json"), args.seed,
                 args.coverage_experiments, args.coverage_sample)

    injection = {
        "schema": "archaeodensity/injection/v1",
        "injected_ids": sorted(injected),
        "benign_incomplete_ids": sorted(benign),
        "injected_count": len(injected),
        "benign_count": len(benign),
        "rule": ("incomplete records in 18 m spatial tiles whose complete-record "
                 "area response is below 0.75; these tiles are concentrated on the "
                 "east slope"),
        "expected_attribution": {
            "pottery": "both",
            "charcoal": "true_distribution",
            "microlith": "missing_selection",
            "bone": "none",
        },
        "notes": {
            "pottery": "slope/zone contrast plus missingness enrichment in the hotspot",
            "charcoal": "real slope contrast; missingness is not concentrated in a charcoal hotspot",
            "microlith": "large-trench density contrast plus area-biased missingness on the slope",
            "bone": "uniform across slope and area bins; no injected selection effect",
        },
    }
    with open(os.path.join(args.out, "injection.json"), "w", encoding="utf-8") as handle:
        json.dump(injection, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")

    summary = {
        "out": os.path.abspath(args.out),
        "trenches": len(units),
        "frame_units": len(frame_rows),
        "total_area_m2": total_area,
        "injected_incomplete": len(injected),
        "benign_incomplete": len(benign),
        "reference_density": reference["density"],
        "seed": args.seed,
    }
    with open(os.path.join(args.out, "generation_summary.json"), "w", encoding="utf-8") as handle:
        json.dump(summary, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
