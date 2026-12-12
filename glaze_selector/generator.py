from __future__ import annotations

import csv
import json
import math
import random
from pathlib import Path
from typing import Any


TRANSPARENCY_LABELS = ("不透明", "半透明", "透明")


def _components(material_indices: list[int], rng: random.Random) -> tuple[str, dict[str, float]]:
    mapping = {}
    for index in material_indices:
        mapping[f"M{index:05d}"] = round(rng.uniform(1.0, 40.0), 4)
    return json.dumps(mapping, separators=(",", ":")), mapping


def generate_demo(
    out_dir: str | Path,
    *,
    recipes: int = 150_000,
    samples: int = 600_000,
    materials: int = 6_000,
    demands: int = 1_200,
    seed: int = 20261212,
) -> dict[str, Any]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)

    material_rows = []
    material_prices: list[float] = []
    material_stock: list[float] = []
    lead_material = max(1, materials // 50)
    for index in range(1, materials + 1):
        price = round(rng.uniform(2.0, 48.0), 3)
        stock = 0.0 if rng.random() < 0.05 else round(rng.uniform(50.0, 20_000.0), 2)
        if index == lead_material:
            material_rows.append(
                (
                    f"M{index:05d}",
                    "PbO",
                    "氧化铅",
                    price,
                    stock,
                    1,
                )
            )
        else:
            material_rows.append(
                (
                    f"M{index:05d}",
                    f"OX{index:04d}",
                    f"原料{index:04d}",
                    price,
                    stock,
                    0,
                )
            )
        material_prices.append(price)
        material_stock.append(stock)
    with (out / "materials.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            ("material_id", "oxide", "name", "unit_price", "stock_kg", "contains_lead")
        )
        writer.writerows(material_rows)

    recipe_meta: list[dict[str, Any]] = []
    lead_flags: list[bool] = []
    with (out / "recipes.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            (
                "recipe_id",
                "components",
                "firing_temperature",
                "atmosphere",
                "transparency",
                "contains_lead",
                "piece_mass_kg",
                "defect_rate",
                "color_zone",
            )
        )
        for index in range(recipes):
            component_count = rng.randint(4, 8)
            chosen = rng.sample(range(1, materials + 1), component_count)
            has_lead = index % 17 == 0 and lead_material not in chosen
            if has_lead:
                chosen.append(lead_material)
            mapping_text, mapping = _components(chosen, rng)
            total = sum(mapping.values())
            cost = sum(
                mapping[f"M{int(component):05d}"] / total
                * material_prices[int(component) - 1]
                for component in chosen
            )
            temp = round(rng.gauss(1250.0, 35.0), 1)
            temp = min(1335.0, max(1160.0, temp))
            trans_level = rng.choices((0, 1, 2), weights=(2, 5, 3), k=1)[0]
            defect = round(max(0.0, min(0.9, rng.gauss(0.06, 0.05))), 4)
            writer.writerow(
                (
                    f"R{index:06d}",
                    mapping_text,
                    temp,
                    "还原" if rng.random() < 0.45 else "氧化",
                    TRANSPARENCY_LABELS[trans_level],
                    int(has_lead),
                    1.0,
                    defect,
                    f"Z{rng.randrange(12):02d}",
                )
            )
            recipe_meta.append(
                {
                    "recipe_id": f"R{index:06d}",
                    "cost": cost,
                    "temp": temp,
                    "transparency": trans_level,
                    "defect": defect,
                    "base_l": rng.gauss(63.0, 11.0),
                    "base_a": rng.gauss(0.0, 7.0),
                    "base_b": rng.gauss(5.0, 7.0),
                }
            )
            lead_flags.append(has_lead)

    eligible = [
        index
        for index, meta in enumerate(recipe_meta)
        if index % 11 != 0
    ]
    color_sums = [[0.0, 0.0, 0.0, 0] for _ in recipe_meta]
    sample_rows = 0
    with (out / "samples.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            (
                "sample_id",
                "recipe_id",
                "batch_id",
                "l",
                "a",
                "b",
                "transparency",
                "crazing",
                "pinhole",
            )
        )
        for sample_no in range(samples):
            recipe_index = eligible[rng.randrange(len(eligible))]
            meta = recipe_meta[recipe_index]
            batch_no = rng.randrange(1, 6)
            batch_shift_l = (batch_no - 3) * 0.35 + rng.gauss(0.0, 0.6)
            batch_shift_a = (batch_no - 3) * 0.16 + rng.gauss(0.0, 0.4)
            batch_shift_b = (3 - batch_no) * 0.12 + rng.gauss(0.0, 0.4)
            l_value = meta["base_l"] + batch_shift_l + rng.gauss(0.0, 0.55)
            a_value = meta["base_a"] + batch_shift_a + rng.gauss(0.0, 0.35)
            b_value = meta["base_b"] + batch_shift_b + rng.gauss(0.0, 0.35)
            missing = rng.random() < 0.018
            if missing:
                l_text = a_text = b_text = ""
            else:
                l_text = f"{l_value:.4f}"
                a_text = f"{a_value:.4f}"
                b_text = f"{b_value:.4f}"
                accumulator = color_sums[recipe_index]
                accumulator[0] += l_value
                accumulator[1] += a_value
                accumulator[2] += b_value
                accumulator[3] += 1
            level = meta["transparency"]
            defect = rng.random() < min(0.65, meta["defect"] + 0.02)
            crazing = int(defect and rng.random() < 0.70)
            pinhole = int(defect and not crazing)
            writer.writerow(
                (
                    f"S{sample_no:07d}",
                    meta["recipe_id"],
                    f"B{batch_no}-{meta['recipe_id']}",
                    l_text,
                    a_text,
                    b_text,
                    TRANSPARENCY_LABELS[level],
                    crazing,
                    pinhole,
                )
            )
            sample_rows += 1

    anchors = rng.sample(eligible, demands)
    with (out / "demands.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            (
                "demand_id",
                "preference",
                "target_l",
                "target_a",
                "target_b",
                "allowed_delta_e",
                "cost_cap",
                "temp_min",
                "temp_max",
                "transparency_requirement",
                "allow_lead",
                "max_defect_rate",
                "quantity_kg",
            )
        )
        for demand_no, anchor_index in enumerate(anchors):
            anchor = recipe_meta[anchor_index]
            accumulator = color_sums[anchor_index]
            if accumulator[3]:
                target_l = accumulator[0] / accumulator[3]
                target_a = accumulator[1] / accumulator[3]
                target_b = accumulator[2] / accumulator[3]
            else:
                target_l = anchor["base_l"]
                target_a = anchor["base_a"]
                target_b = anchor["base_b"]
            empty_case = demand_no % 23 == 0
            preference = "hue" if demand_no % 2 == 0 else "cost"
            tolerance = 10.0 if empty_case else round(rng.uniform(30.0, 50.0), 3)
            cap = 0.005 if empty_case else round(anchor["cost"] * rng.uniform(1.02, 1.22), 3)
            writer.writerow(
                (
                    f"D{demand_no:05d}",
                    preference,
                    f"{target_l:.4f}",
                    f"{target_a:.4f}",
                    f"{target_b:.4f}",
                    tolerance,
                    cap,
                    round(anchor["temp"] - 18.0, 1),
                    round(anchor["temp"] + 18.0, 1),
                    TRANSPARENCY_LABELS[max(0, anchor["transparency"] - 1)],
                    0 if demand_no % 7 else 1,
                    0.24,
                    1.0 if demand_no % 2 else 2.0,
                )
            )

    manifest = {
        "recipes": "recipes.csv",
        "samples": "samples.csv",
        "materials": "materials.csv",
        "demands": "demands.csv",
        "description": "Deterministic demo corpus for the glaze selection kernel",
        "counts": {
            "recipes": recipes,
            "samples": sample_rows,
            "materials": materials,
            "demands": demands,
        },
    }
    with (out / "manifest.json").open("w", encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return manifest
