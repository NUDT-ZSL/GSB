#!/usr/bin/env python3
"""Generate the deterministic demo inputs used by the simulator."""

from __future__ import annotations

import argparse
import hashlib
import json
import random
from pathlib import Path


DEFAULT_SEED = 20261130
REQUEST_COUNT = 1800
VIRTUAL_NODES_PER_WEIGHT = 64


BASE_NODES = [
    {"node_id": "edge-north-01", "region": "north", "weight": 4},
    {"node_id": "edge-north-02", "region": "north", "weight": 2},
    {"node_id": "edge-east-01", "region": "east", "weight": 5},
    {"node_id": "edge-east-02", "region": "east", "weight": 3},
    {"node_id": "edge-south-01", "region": "south", "weight": 4},
    {"node_id": "edge-west-01", "region": "west", "weight": 2},
    {"node_id": "edge-center-01", "region": "center", "weight": 3},
]

EVENTS = [
    {
        "event_seq": 1,
        "op": "weight_change",
        "node_id": "edge-east-01",
        "new_weight": 8,
        "note": "east capacity increase",
    },
    {
        "event_seq": 2,
        "op": "weight_change",
        "node_id": "edge-north-02",
        "new_weight": 1,
        "note": "north secondary capacity reduction",
    },
    {
        "event_seq": 3,
        "op": "add_node",
        "node_id": "edge-south-02",
        "region": "south",
        "weight": 4,
        "note": "new south edge node",
    },
    {
        "event_seq": 4,
        "op": "weight_change",
        "node_id": "edge-south-02",
        "new_weight": 6,
        "note": "south new node capacity increase",
    },
    {
        "event_seq": 5,
        "op": "remove_node",
        "node_id": "edge-north-02",
        "note": "retire north secondary node",
    },
    {
        "event_seq": 6,
        "op": "add_node",
        "node_id": "edge-west-02",
        "region": "west",
        "weight": 2,
        "note": "add west standby node",
    },
]


def weighted_choice(rng: random.Random, choices: list[tuple[str, float]]) -> str:
    threshold = rng.random()
    cumulative = 0.0
    for value, weight in choices:
        cumulative += weight
        if threshold <= cumulative:
            return value
    return choices[-1][0]


def request_bytes(request_key: str, zoom: int) -> int:
    digest = hashlib.sha256(f"fixture-bytes:{request_key}".encode("utf-8")).hexdigest()
    return 20_000 + (zoom - 8) * 8_000 + int(digest[:12], 16) % 420_000


def generate(seed: int = DEFAULT_SEED) -> tuple[dict, dict, dict]:
    rng = random.Random(seed)
    region_choices = [
        ("north", 0.22),
        ("east", 0.28),
        ("south", 0.18),
        ("west", 0.12),
        ("center", 0.20),
    ]
    zoom_choices = [
        ("8", 0.07),
        ("9", 0.11),
        ("10", 0.15),
        ("11", 0.19),
        ("12", 0.19),
        ("13", 0.17),
        ("14", 0.12),
    ]

    requests: list[dict] = []
    seen_keys: set[str] = set()

    def add_request(region: str, zoom: int) -> None:
        limit = (1 << zoom) - 1
        for _ in range(10_000):
            x = rng.randint(0, limit)
            y = rng.randint(0, limit)
            request_key = f"{zoom}/{x}/{y}"
            if request_key in seen_keys:
                continue
            seen_keys.add(request_key)
            requests.append(
                {
                    "request_key": request_key,
                    "z": zoom,
                    "x": x,
                    "y": y,
                    "region": region,
                    "bytes": request_bytes(request_key, zoom),
                }
            )
            return
        raise RuntimeError("unable to generate a unique tile key")

    for region, _ in region_choices:
        for zoom in range(8, 15):
            for _ in range(12):
                add_request(region, zoom)

    while len(requests) < REQUEST_COUNT:
        region = weighted_choice(rng, region_choices)
        zoom = int(weighted_choice(rng, zoom_choices))
        add_request(region, zoom)

    nodes_document = {
        "schema_version": 1,
        "seed": seed,
        "hash_algorithm": "sha256",
        "virtual_nodes_per_weight": VIRTUAL_NODES_PER_WEIGHT,
        "nodes": BASE_NODES,
    }
    requests_document = {
        "schema_version": 1,
        "seed": seed,
        "request_count": len(requests),
        "requests": requests,
    }
    events_document = {
        "schema_version": 1,
        "seed": seed,
        "event_count": len(EVENTS),
        "events": EVENTS,
    }
    return nodes_document, requests_document, events_document


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, sort_keys=True, indent=2)
        handle.write("\n")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=Path("data"))
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = parser.parse_args()

    nodes_document, requests_document, events_document = generate(args.seed)
    paths = {
        "nodes": args.output_dir / "nodes.json",
        "requests": args.output_dir / "requests.json",
        "events": args.output_dir / "events.json",
    }
    write_json(paths["nodes"], nodes_document)
    write_json(paths["requests"], requests_document)
    write_json(paths["events"], events_document)
    manifest = {
        "schema_version": 1,
        "seed": args.seed,
        "hash_algorithm": nodes_document["hash_algorithm"],
        "virtual_nodes_per_weight": nodes_document["virtual_nodes_per_weight"],
        "node_count": len(nodes_document["nodes"]),
        "request_count": len(requests_document["requests"]),
        "event_count": len(events_document["events"]),
        "files": {
            name: {
                "path": path.name,
                "sha256": sha256_file(path),
            }
            for name, path in paths.items()
        },
    }
    write_json(args.output_dir / "fixture_manifest.json", manifest)
    print(
        json.dumps(
            {
                "status": "ok",
                "output_dir": str(args.output_dir),
                "manifest": str(args.output_dir / "fixture_manifest.json"),
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
