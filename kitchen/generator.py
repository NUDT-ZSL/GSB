from __future__ import annotations

import argparse
import json
import random
from pathlib import Path
from typing import Any


DISHES: list[dict[str, Any]] = [
    {"dish_id": "D01", "name": "宫保鸡丁", "work_units": 2},
    {"dish_id": "D02", "name": "鱼香肉丝", "work_units": 2},
    {"dish_id": "D03", "name": "麻婆豆腐", "work_units": 3},
    {"dish_id": "D04", "name": "清蒸鲈鱼", "work_units": 4},
    {"dish_id": "D05", "name": "蒜蓉粉丝扇贝", "work_units": 3},
    {"dish_id": "D06", "name": "白灼时蔬", "work_units": 2},
    {"dish_id": "D07", "name": "凉拌黄瓜", "work_units": 1},
    {"dish_id": "D08", "name": "口水鸡", "work_units": 2},
    {"dish_id": "D09", "name": "蛋花汤", "work_units": 1},
    {"dish_id": "D10", "name": "米饭", "work_units": 1},
    {"dish_id": "D11", "name": "小笼包", "work_units": 5},
    {"dish_id": "D12", "name": "玉米排骨汤", "work_units": 6},
]


STATIONS: list[dict[str, Any]] = [
    {
        "station_id": "WOK-A",
        "type": "wok",
        "dishes": ["D01", "D02", "D03", "D10"],
        "capacity": 8,
        "status": "available",
    },
    {
        "station_id": "WOK-B",
        "type": "wok",
        "dishes": ["D01", "D02", "D03", "D06", "D10"],
        "capacity": 6,
        "status": "available",
    },
    {
        "station_id": "STEAM-A",
        "type": "steamer",
        "dishes": ["D04", "D05", "D11", "D12"],
        "capacity": 5,
        "status": "available",
    },
    {
        "station_id": "STEAM-B",
        "type": "steamer",
        "dishes": ["D04", "D05", "D11", "D12"],
        "capacity": 7,
        "status": "available",
    },
    {
        "station_id": "COLD-A",
        "type": "cold",
        "dishes": ["D06", "D07", "D08", "D09"],
        "capacity": 6,
        "status": "available",
    },
    {
        "station_id": "COLD-B",
        "type": "cold",
        "dishes": ["D07", "D08", "D09", "D10"],
        "capacity": 4,
        "status": "available",
    },
]


def build_sample(seed: int = 20260501) -> dict[str, Any]:
    rng = random.Random(seed)
    dish_ids = [dish["dish_id"] for dish in DISHES]
    orders: list[dict[str, Any]] = []

    placed_choices = [0, 0, 0, 2, 4, 6, 8, 10, 12, 14, 16, 18, 20, 22, 24, 26, 28, 30]
    for index in range(1, 19):
        placed_at = placed_choices[index - 1]
        priority = rng.randint(1, 5)
        promised_at = placed_at + rng.choice([30, 35, 40, 45, 50, 55, 60])
        item_count = rng.randint(1, 3)
        selected = sorted(rng.sample(dish_ids, item_count))
        items = []
        for dish_id in selected:
            items.append({"dish_id": dish_id, "quantity": rng.randint(1, 5)})
        orders.append(
            {
                "order_id": f"O{index:03d}",
                "placed_at": placed_at,
                "priority": priority,
                "promised_at": promised_at,
                "items": items,
            }
        )

    insertion_order = {
        "order_id": "O-INS-001",
        "placed_at": 5,
        "priority": 5,
        "promised_at": 58,
        "items": [
            {"dish_id": "D02", "quantity": 3},
            {"dish_id": "D04", "quantity": 2},
            {"dish_id": "D07", "quantity": 4},
        ],
    }
    events = [
        {
            "event_id": "EV001",
            "type": "station_failure",
            "station_id": "WOK-B",
            "at": 4,
        },
        {
            "event_id": "EV002",
            "type": "order_insert",
            "at": 5,
            "order": insertion_order,
        },
    ]

    return {
        "seed": seed,
        "dishes": DISHES,
        "stations": STATIONS,
        "orders": orders,
        "events": events,
        "metadata": {
            "generator": "kitchen.generator",
            "seed": seed,
            "dish_count": len(DISHES),
            "station_count": len(STATIONS),
            "order_count": len(orders),
        },
    }


def _write_json(path: Path, payload: Any) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )


def write_sample(out_dir: str | Path = "samples", seed: int = 20260501) -> dict[str, Any]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    sample = build_sample(seed)
    _write_json(out / "dishes.json", {"dishes": sample["dishes"]})
    _write_json(out / "stations.json", {"stations": sample["stations"]})
    _write_json(out / "orders.json", {"orders": sample["orders"]})
    _write_json(out / "events.json", {"events": sample["events"]})
    _write_json(out / "metadata.json", sample["metadata"])
    _write_json(out / "sample.json", sample)
    return sample


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate the deterministic kitchen sample")
    parser.add_argument("--seed", type=int, default=20260501)
    parser.add_argument("--out", default="samples")
    args = parser.parse_args()
    sample = write_sample(args.out, seed=args.seed)
    print(
        json.dumps(
            {
                "seed": sample["seed"],
                "out": str(Path(args.out).resolve()),
                "counts": sample["metadata"],
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
