#!/usr/bin/env python3
"""Generate the deterministic deep-sea relay sample.

The generated files are safe to commit.  Re-running this script with the same
seed and output directory produces byte-identical JSON.
"""

from __future__ import annotations

import argparse
import json
import random
from pathlib import Path
from typing import Any


DEFAULT_SEED = 20261202


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        indent=2,
        allow_nan=False,
    )
    path.write_text(text + "\n", encoding="utf-8")


def build_project(seed: int) -> dict[str, Any]:
    rng = random.Random(seed)

    stations = [
        {"id": "S1", "name": "海沟观测站-1", "relay_limit": 320},
        {"id": "S2", "name": "海沟观测站-2", "relay_limit": 320},
        {"id": "R1", "name": "中继浮标-1", "relay_limit": 320},
        {"id": "R2", "name": "中继浮标-2", "relay_limit": 320},
        {"id": "H1", "name": "海面汇聚节点-1", "relay_limit": 320},
        {"id": "H2", "name": "海面汇聚节点-2", "relay_limit": 500},
        {"id": "DC", "name": "岸基数据中心", "relay_limit": 2000},
    ]

    link_rows = [
        ("L01", "S1", "R1", 140, 3, 0.55),
        ("L02", "S1", "R2", 130, 4, 0.60),
        ("L03", "S2", "R1", 120, 4, 0.60),
        ("L04", "S2", "R2", 180, 3, 0.55),
        ("L05", "R1", "H1", 170, 2, 0.55),
        ("L06", "R2", "H1", 150, 2, 0.55),
        ("L07", "R1", "H2", 190, 2, 0.60),
        ("L08", "R2", "H2", 160, 2, 0.60),
        ("L09", "H1", "DC", 260, 1, 0.70),
        ("L10", "H2", "DC", 500, 1, 0.70),
        ("L11", "R1", "R2", 100, 3, 0.50),
        ("L12", "R2", "R1", 100, 3, 0.50),
        ("L13", "H1", "H2", 100, 2, 0.50),
    ]
    links = []
    for link_id, source, target, capacity, delay, threshold in link_rows:
        capacity_jitter = rng.choice((-5, 0, 0, 5))
        links.append(
            {
                "id": link_id,
                "source": source,
                "target": target,
                "capacity": capacity + capacity_jitter,
                "delay": delay + rng.choice((0, 0, 1)),
                "health_threshold": threshold,
            }
        )

    group_rows = [
        ("G001", 0, "S1", "DC", 60, 9, ["S1", "R1", "H1", "DC"]),
        ("G002", 0, "S2", "DC", 70, 9, ["S2", "R2", "H2", "DC"]),
        ("G003", 0, "S1", "DC", 80, 5, ["S1", "R2", "H1", "DC"]),
        ("G004", 15, "S2", "DC", 90, 8, ["S2", "R1", "H2", "DC"]),
        ("G005", 20, "S1", "DC", 70, 10, ["S1", "R1", "H2", "DC"]),
        ("G006", 20, "S2", "DC", 40, 10, ["S2", "R2", "H1", "DC"]),
        ("G007", 25, "S1", "DC", 300, 1, ["S1", "R1", "H1", "DC"]),
        ("G008", 30, "S2", "DC", 50, 3, ["S2", "R2", "H2", "DC"]),
        ("G009", 35, "S1", "DC", 40, 4, ["S1", "R2", "H2", "DC"]),
    ]
    groups = [
        {
            "id": group_id,
            "arrival_time": arrival,
            "source": source,
            "destination": destination,
            "length": length,
            "priority": priority,
            "station_sequence": sequence,
        }
        for group_id, arrival, source, destination, length, priority, sequence
        in group_rows
    ]

    events = [
        {"id": "E001", "time": 5, "type": "interrupt", "link_id": "L05"},
        {"id": "E002", "time": 8, "type": "restore", "link_id": "L05"},
        {"id": "E003", "time": 12, "type": "interrupt", "link_id": "L06"},
        {"id": "E004", "time": 18, "type": "restore", "link_id": "L06"},
        {"id": "E005", "time": 28, "type": "interrupt", "link_id": "L09"},
        {"id": "E006", "time": 32, "type": "restore", "link_id": "L09"},
        {"id": "E007", "time": 40, "type": "interrupt", "link_id": "L01"},
        {"id": "E008", "time": 45, "type": "restore", "link_id": "L01"},
    ]

    return {
        "project_id": "deepsea-relay-sample",
        "seed": seed,
        "directed": True,
        "stations": stations,
        "links": links,
        "groups": groups,
        "events": events,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(__file__).resolve().parent.parent / "data",
    )
    args = parser.parse_args()
    project = build_project(args.seed)
    output: Path = args.output
    write_json(output / "project.json", project)
    write_json(output / "stations.json", project["stations"])
    write_json(output / "links.json", project["links"])
    write_json(output / "groups.json", project["groups"])
    write_json(output / "events.json", project["events"])
    print(f"generated seed={args.seed} into {output}")


if __name__ == "__main__":
    main()
