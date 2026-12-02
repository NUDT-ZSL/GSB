from __future__ import annotations

import copy
import random
from pathlib import Path
from typing import Any

from .canonical import fingerprint
from .validation import topological_order

DEFAULT_SEED = 20261203
DEFAULT_SHARD_COUNT = 8
DEFAULT_BATCH_COUNT = 14
MIB = 1024 * 1024
KIB = 1024

TENSOR_NAMES = (
    "vision.encoder",
    "vision.backbone",
    "vision.neck",
    "detection.head",
    "tracking.temporal",
)


def generate_case(
    seed: int = DEFAULT_SEED,
    shard_count: int = DEFAULT_SHARD_COUNT,
    batch_count: int = DEFAULT_BATCH_COUNT,
) -> dict[str, Any]:
    if shard_count < 1:
        raise ValueError("shard_count must be >= 1")
    if batch_count < 0:
        raise ValueError("batch_count must be >= 0")

    rng = random.Random(seed)
    shards: list[dict[str, Any]] = []

    for index in range(shard_count):
        shard_id = f"SH-{index + 1:03d}"
        size_units = rng.randint(24, 160)
        size_bytes = size_units * 64 * KIB
        tensor = TENSOR_NAMES[index % len(TENSOR_NAMES)]
        dependencies: list[str] = []
        if index > 0:
            dependency_count = rng.choice((1, 1, 1, 2))
            dependency_count = min(dependency_count, index)
            dependency_indexes = sorted(rng.sample(range(index), dependency_count))
            dependencies = [f"SH-{dep_index + 1:03d}" for dep_index in dependency_indexes]
        shards.append(
            {
                "shard_id": shard_id,
                "size_bytes": size_bytes,
                "dependencies": dependencies,
                "tensor": tensor,
                "version_id": "wildlife-v2-night",
                "generated_size_units_64kib": size_units,
            }
        )

    new_total = sum(int(shard["size_bytes"]) for shard in shards)
    old_size_units = rng.randint(120, 220)
    old_version_bytes = old_size_units * 64 * KIB

    requests: list[dict[str, Any]] = []
    arrival_time = rng.randint(0, 3)
    for index in range(batch_count):
        batch_id = f"B-{index + 1:03d}"
        if index > 0:
            arrival_time += rng.randint(2, 5)
        photo_count = rng.randint(4, 12)
        max_latency = rng.choice((10, 14, 18, 24, 30))
        requests.append(
            {
                "batch_id": batch_id,
                "arrival_time": arrival_time,
                "max_latency_ticks": max_latency,
                "photo_count": photo_count,
                "workspace_bytes": photo_count * 128 * KIB,
            }
        )

    max_workspace = max((int(request["workspace_bytes"]) for request in requests), default=0)
    capacity_bytes = old_version_bytes + new_total + max_workspace + MIB

    case: dict[str, Any] = {
        "schema": "wildlife-loader/case/v1",
        "seed": seed,
        "generator": {
            "name": "night-camera-batch-generator",
            "seed": seed,
            "shard_count": shard_count,
            "batch_count": batch_count,
            "logical_time_unit": "tick",
            "load_bytes_per_tick": 2 * MIB,
            "inference_photos_per_tick": 4,
            "workspace_bytes_per_photo": 128 * KIB,
            "size_quantum_bytes": 64 * KIB,
        },
        "memory_lease": {
            "lease_id": f"gpu-lease-seed-{seed}",
            "capacity_bytes": capacity_bytes,
            "old_version_id": "wildlife-v1-day",
            "old_version_bytes": old_version_bytes,
            "load_bytes_per_tick": 2 * MIB,
            "inference_photos_per_tick": 4,
            "workspace_bytes_per_photo": 128 * KIB,
            "accounting_scope": "full_gpu",
            "preexisting_transient_bytes": 0,
            "release_events": [],
        },
        "shards": shards,
        "requests": requests,
    }
    case["generator"]["expected_topological_order"] = topological_order(_shards_to_model(shards))
    case["generator"]["new_version_total_bytes"] = new_total
    case["generator"]["old_version_bytes"] = old_version_bytes
    case["generator"]["coexistence_bytes"] = old_version_bytes + new_total
    return case


def _shards_to_model(raw_shards: list[dict[str, Any]]):
    from .model import Shard

    return [
        Shard(
            shard_id=item["shard_id"],
            size_bytes=int(item["size_bytes"]),
            dependencies=tuple(item.get("dependencies", [])),
            tensor=item["tensor"],
            version_id=item.get("version_id", "new"),
        )
        for item in raw_shards
    ]


def apply_injection(
    case: dict[str, Any],
    injection: str | None,
    boundary: str = "exact",
    fail_shard: str | None = None,
) -> dict[str, Any]:
    """Return a mutated in-memory copy with one deterministic CLI injection."""
    if not injection or injection == "none":
        result = copy.deepcopy(case)
        result.setdefault("injection", {})
        return result

    result = copy.deepcopy(case)
    shards = result.setdefault("shards", [])
    lease = result.setdefault("memory_lease", {})
    result["injection"] = {
        "type": injection,
        "boundary": boundary if injection == "memory-boundary" else None,
        "fail_shard_id": fail_shard,
        "rule": "CLI injection mutates only the in-memory parsed case; source files are untouched.",
    }

    if injection == "cycle":
        ids = [str(shard["shard_id"]) for shard in shards]
        if len(ids) == 1:
            shards[0]["dependencies"] = [ids[0]]
        elif len(ids) == 2:
            shards[0]["dependencies"] = [ids[1]]
            shards[1]["dependencies"] = [ids[0]]
        else:
            shards[0]["dependencies"] = [ids[2]]
            shards[1]["dependencies"] = [ids[0]]
            shards[2]["dependencies"] = [ids[1]]
        return result

    if injection == "missing-dependency":
        if not shards:
            raise ValueError("cannot inject missing dependency into empty shard list")
        deps = list(shards[0].get("dependencies", []))
        if "SH-MISSING-PREDECESSOR" not in deps:
            deps.append("SH-MISSING-PREDECESSOR")
        shards[0]["dependencies"] = deps
        return result

    if injection in ("load-failure", "verify-failure"):
        if not shards:
            raise ValueError("cannot inject failure into empty shard list")
        if fail_shard is not None and not any(str(s.get("shard_id")) == fail_shard for s in shards):
            raise ValueError(f"fail_shard not found: {fail_shard}")
        result["injection"]["fail_shard_id"] = fail_shard
        return result

    if injection == "memory-boundary":
        if boundary not in ("exact", "minus-one", "shadow-only"):
            raise ValueError("boundary must be exact, minus-one, or shadow-only")
        total_new = sum(int(shard["size_bytes"]) for shard in shards)
        old_bytes = int(lease.get("old_version_bytes", 0))
        coexistence = old_bytes + total_new
        lease["release_events"] = []
        lease["preexisting_transient_bytes"] = 0
        for request in result.get("requests", []):
            request["workspace_bytes"] = 0
        lease["workspace_bytes_per_photo"] = 0

        if boundary == "exact":
            lease["accounting_scope"] = "full_gpu"
            lease["capacity_bytes"] = coexistence
        elif boundary == "minus-one":
            lease["accounting_scope"] = "full_gpu"
            lease["capacity_bytes"] = coexistence - 1
        else:
            lease["accounting_scope"] = "shadow_lease"
            lease["capacity_bytes"] = total_new
        result["injection"]["boundary_bytes"] = {
            "old_version_bytes": old_bytes,
            "new_shadow_total_bytes": total_new,
            "coexistence_bytes": coexistence,
            "capacity_bytes": int(lease["capacity_bytes"]),
        }
        return result

    raise ValueError(f"unknown injection: {injection}")


def write_sample_bundle(out_dir: str | Path, case: dict[str, Any]) -> dict[str, str]:
    directory = Path(out_dir)
    directory.mkdir(parents=True, exist_ok=True)
    files = {
        "case.json": case,
        "manifest.json": {"schema": case.get("schema"), "shards": case.get("shards", [])},
        "requests.json": {"requests": case.get("requests", [])},
        "memory_lease.json": case.get("memory_lease", {}),
        "generator_meta.json": {
            "generator": case.get("generator", {}),
            "input_fingerprint": fingerprint(case),
        },
    }
    paths: dict[str, str] = {}
    for name, payload in files.items():
        path = directory / name
        path.write_text(
            __import__("json").dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        paths[name] = str(path)
    return paths
