"""Deterministic scenario generator.

Generates logical tick sequences, signing-request batches and routing
keys from a fixed seed, runs the reference simulation, and embeds the
result as ground truth. Same seed and same scenario always produce
byte-identical files.
"""

import json
import os
import random

from declaration import DeclarationError, validate_declaration
from kernel import REQUEST_TYPES, simulate

DECLARATION_FILE = "declaration.json"
TICKS_FILE = "ticks.json"
GROUND_TRUTH_FILE = "ground_truth.json"

SCENARIOS = {
    "normal": {
        "seed": 42,
        "num_ticks": 14,
        "batch_size": 20,
        "declaration": {
            "service": "esign-signing-service",
            "from_version": "v1.4.0",
            "to_version": "v2.0.0",
            "protection_ratio": 100,
            "cert_valid_from_stage": 1,
            "stages": [
                {"id": "stage-1", "traffic_percent": 10, "min_stable_ticks": 2},
                {"id": "stage-2", "traffic_percent": 30, "min_stable_ticks": 3},
                {"id": "stage-3", "traffic_percent": 60, "min_stable_ticks": 2},
            ],
        },
    },
    "short-dwell": {
        "seed": 42,
        "num_ticks": 12,
        "batch_size": 20,
        "declaration": {
            "service": "esign-signing-service",
            "from_version": "v1.4.0",
            "to_version": "v2.0.0",
            "protection_ratio": 100,
            "cert_valid_from_stage": 0,
            "stages": [
                {"id": "stage-1", "traffic_percent": 10, "min_stable_ticks": 2},
                {"id": "stage-2", "traffic_percent": 30, "min_stable_ticks": 50},
                {"id": "stage-3", "traffic_percent": 60, "min_stable_ticks": 2},
            ],
        },
    },
    "protection": {
        "seed": 42,
        "num_ticks": 12,
        "batch_size": 20,
        "declaration": {
            "service": "esign-signing-service",
            "from_version": "v1.4.0",
            "to_version": "v2.0.0",
            "protection_ratio": 20,
            "cert_valid_from_stage": 0,
            "stages": [
                {"id": "stage-1", "traffic_percent": 10, "min_stable_ticks": 2},
                {"id": "stage-2", "traffic_percent": 30, "min_stable_ticks": 2},
                {"id": "stage-3", "traffic_percent": 60, "min_stable_ticks": 2},
            ],
        },
    },
    "invalid-sum": {
        "seed": 42,
        "num_ticks": 6,
        "batch_size": 20,
        "declaration": {
            "service": "esign-signing-service",
            "from_version": "v1.4.0",
            "to_version": "v2.0.0",
            "protection_ratio": 100,
            "cert_valid_from_stage": 0,
            "stages": [
                {"id": "stage-1", "traffic_percent": 10, "min_stable_ticks": 2},
                {"id": "stage-2", "traffic_percent": 30, "min_stable_ticks": 2},
                {"id": "stage-3", "traffic_percent": 70, "min_stable_ticks": 2},
            ],
        },
    },
    "invalid-protection": {
        "seed": 42,
        "num_ticks": 6,
        "batch_size": 20,
        "declaration": {
            "service": "esign-signing-service",
            "from_version": "v1.4.0",
            "to_version": "v2.0.0",
            "protection_ratio": 140,
            "cert_valid_from_stage": 0,
            "stages": [
                {"id": "stage-1", "traffic_percent": 10, "min_stable_ticks": 2},
            ],
        },
    },
}


def _check_routing_divisibility(decl, batch_size):
    cumulative = 0
    for stage in decl["stages"]:
        cumulative += stage["traffic_percent"]
        if (cumulative * batch_size) % 100 != 0:
            raise ValueError(
                "cumulative percent %r with batch_size %r is not exactly routable"
                % (cumulative, batch_size)
            )


def generate_ticks(cfg):
    rng = random.Random(cfg["seed"])
    ticks = []
    for tick in range(cfg["num_ticks"]):
        batch = []
        for index in range(cfg["batch_size"]):
            rtype = rng.choices(REQUEST_TYPES, weights=[5, 3, 2])[0]
            batch.append(
                {"id": "t%dr%d" % (tick, index), "type": rtype, "rand": rng.random() * 100.0}
            )
        ticks.append({"tick": tick, "batch": batch})
    return ticks


def generate_scenario(name, outdir):
    """Generate declaration, ticks and ground-truth files for a scenario."""
    if name not in SCENARIOS:
        raise KeyError("unknown scenario: %s" % name)
    cfg = SCENARIOS[name]
    decl = cfg["declaration"]
    os.makedirs(outdir, exist_ok=True)

    paths = {
        "declaration": os.path.join(outdir, DECLARATION_FILE),
        "ticks": os.path.join(outdir, TICKS_FILE),
        "ground_truth": os.path.join(outdir, GROUND_TRUTH_FILE),
    }
    _write_json(paths["declaration"], decl)
    _write_json(paths["ticks"], generate_ticks(cfg))

    ground_truth = None
    try:
        validated = validate_declaration(decl)
    except DeclarationError:
        validated = None
    if validated is not None:
        _check_routing_divisibility(validated, cfg["batch_size"])
        ground_truth = simulate(validated, _read_json(paths["ticks"]))
        _write_json(paths["ground_truth"], ground_truth)
    elif os.path.exists(paths["ground_truth"]):
        os.remove(paths["ground_truth"])
    return {"declaration": decl, "ground_truth": ground_truth, "paths": paths}


def _write_json(path, payload):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")


def _read_json(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)
