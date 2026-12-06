from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .config import DEFAULT_CONFIG, deep_merge, normalize_config
from .dataset import Dataset, validate_dataset
from .io_utils import sha256_bytes, write_json, write_jsonl
from .pipeline import simulate_dataset


HOT_ZONE = "hot_zone"
LONG_TAIL = "long_tail"
PROFILES = (HOT_ZONE, LONG_TAIL)
PROFILE_SEED_OFFSET = {
    HOT_ZONE: 1701,
    LONG_TAIL: 3709,
}


@dataclass
class GenerateOutcome:
    output_dir: Path
    profile: str
    seed: int
    shard_count: int
    request_count: int
    truth: dict[str, Any]
    hit_rate: float
    eviction_order: list[str]


def _int(rng: np.random.Generator, low: int, high: int) -> int:
    return int(rng.integers(low, high + 1, dtype=np.int64))


def _link_samples(rng: np.random.Generator, last_time_ms: int) -> list[dict[str, Any]]:
    sample_interval_ms = 5_000
    end_ms = max(int(last_time_ms), sample_interval_ms)
    times_ms = np.arange(0, end_ms + sample_interval_ms, sample_interval_ms, dtype=np.int64)
    phase = float(rng.uniform(0.0, 2.0 * np.pi))
    base_bandwidth = float(rng.uniform(10_000_000.0, 26_000_000.0))
    bandwidth_wave = 0.62 + 0.38 * np.sin(times_ms / 1000.0 / 17.0 + phase)
    bandwidth_noise = rng.normal(0.0, 900_000.0, size=times_ms.shape)
    bandwidth = np.round((base_bandwidth * bandwidth_wave + bandwidth_noise) / 1000.0) * 1000.0
    bandwidth = np.clip(bandwidth, 3_000_000.0, 90_000_000.0)
    base_rtt = float(rng.uniform(45.0, 90.0))
    rtt = np.round(
        base_rtt
        + 55.0 * np.sin(times_ms / 1000.0 / 10.5 + phase * 1.7)
        + rng.normal(0.0, 7.0, size=times_ms.shape)
    )
    rtt = np.clip(rtt, 18.0, 260.0)
    return [
        {
            "sample_id": f"L{index:04d}",
            "logical_time_ms": int(time_value),
            "bandwidth_bps": int(bandwidth[index]),
            "rtt_ms": int(rtt[index]),
        }
        for index, time_value in enumerate(times_ms)
    ]


def _timed_requests(plan: list[str], rng: np.random.Generator, low_ms: int, high_ms: int) -> list[dict[str, Any]]:
    requests: list[dict[str, Any]] = []
    cursor = 0
    for seq, shard_id in enumerate(plan):
        requests.append(
            {
                "seq": seq,
                "request_id": f"REQ-{seq:05d}",
                "logical_time_ms": cursor,
                "shard_id": shard_id,
                "client": f"researcher-edge-{seq % 7:02d}",
            }
        )
        cursor += _int(rng, low_ms, high_ms)
    return requests


def _hot_catalog(rng: np.random.Generator) -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    tang_steles = [
        ("STL-TANG-A", "九成宫醴泉铭·高清切片", 10),
        ("STL-TANG-B", "雁塔圣教序·高清切片", 10),
        ("STL-TANG-C", "多宝塔碑·高清切片", 10),
    ]
    for stele_id, title, shard_count in tang_steles:
        for index in range(1, shard_count + 1):
            if 2 <= index <= 7:
                category = "main_detail"
                length = _int(rng, 1_200_000, 1_800_000)
                hotspot = True
            elif index == 1:
                category = "title"
                length = _int(rng, 300_000, 700_000)
                hotspot = False
            elif index == shard_count:
                category = "colophon"
                length = _int(rng, 350_000, 850_000)
                hotspot = False
            else:
                category = "margin"
                length = _int(rng, 400_000, 900_000)
                hotspot = False
            specs.append(
                {
                    "shard_id": f"{stele_id}-S{index:03d}",
                    "stele_id": stele_id,
                    "stele_title": title,
                    "shard_index": index,
                    "category": category,
                    "length_bytes": length,
                    "version": 1,
                    "cacheable": True,
                    "hotspot": hotspot,
                }
            )
    cold_stele = ("STL-LONG-D", "龙门二十品·长尾切片册", 24)
    stele_id, title, shard_count = cold_stele
    categories = ["main_detail", "margin", "colophon"]
    for index in range(1, shard_count + 1):
        restricted = index == shard_count
        specs.append(
            {
                "shard_id": f"{stele_id}-S{index:03d}",
                "stele_id": stele_id,
                "stele_title": title,
                "shard_index": index,
                "category": "restricted_seal" if restricted else categories[index % len(categories)],
                "length_bytes": _int(rng, 180_000, 620_000),
                "version": 1,
                "cacheable": not restricted,
                "hotspot": False,
            }
        )
    return specs


def _hot_plan(specs: list[dict[str, Any]]) -> list[str]:
    tang_ids = ["STL-TANG-A", "STL-TANG-B", "STL-TANG-C"]
    cold_id = "STL-LONG-D"
    plan: list[str] = []
    for round_index in range(6):
        for stele_index, stele_id in enumerate(tang_ids):
            plan.extend(f"{stele_id}-S{index:03d}" for index in range(2, 8))
            tail_index = round_index * 3 + stele_index + 1
            plan.append(f"{cold_id}-S{tail_index:03d}")
    restricted_id = f"{cold_id}-S024"
    plan.extend([restricted_id, restricted_id])
    return plan


def _long_catalog(rng: np.random.Generator) -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    for stele_number in range(1, 7):
        stele_id = f"STL-LT-{stele_number:02d}"
        title = f"南北朝碑刻长尾册·第{stele_number:02d}卷"
        for index in range(1, 13):
            hotspot = index in (2, 3)
            restricted = stele_number == 6 and index == 12
            if hotspot:
                category = "main_detail"
                length = _int(rng, 700_000, 1_400_000)
            elif index == 1:
                category = "title"
                length = _int(rng, 200_000, 500_000)
            elif index == 12:
                category = "restricted_seal" if restricted else "colophon"
                length = _int(rng, 180_000, 650_000)
            else:
                category = ["main_detail", "margin", "colophon"][index % 3]
                length = _int(rng, 120_000, 900_000)
            specs.append(
                {
                    "shard_id": f"{stele_id}-S{index:03d}",
                    "stele_id": stele_id,
                    "stele_title": title,
                    "shard_index": index,
                    "category": category,
                    "length_bytes": length,
                    "version": 1,
                    "cacheable": not restricted,
                    "hotspot": hotspot,
                }
            )
    return specs


def _long_plan(specs: list[dict[str, Any]], rng: np.random.Generator) -> list[str]:
    hot_ids = [spec["shard_id"] for spec in specs if spec["hotspot"]]
    tail_ids = [spec["shard_id"] for spec in specs if not spec["hotspot"]]
    plan: list[str] = []
    for index in range(220):
        if index % 3 == 0:
            plan.append(hot_ids[(index // 3) % len(hot_ids)])
        else:
            plan.append(tail_ids[_int(rng, 0, len(tail_ids) - 1)])
    restricted_id = "STL-LT-06-S012"
    plan[210] = restricted_id
    plan[211] = restricted_id
    return plan


def _config_for_profile(profile: str) -> dict[str, Any]:
    if profile == HOT_ZONE:
        overrides = {
            "node_id": "edge-node-hot-zone",
            "cache_capacity_bytes": 32 * 1024 * 1024,
            "window_ms": 180_000,
            "window_boundary": "exclude_start",
            "prefetch": {
                "enabled": True,
                "lookahead_requests": 1,
                "same_stele_only": True,
                "max_shards_per_request": 1,
            },
        }
    else:
        overrides = {
            "node_id": "edge-node-long-tail",
            "cache_capacity_bytes": 12 * 1024 * 1024,
            "window_ms": 90_000,
            "window_boundary": "exclude_start",
            "prefetch": {
                "enabled": True,
                "lookahead_requests": 1,
                "same_stele_only": True,
                "max_shards_per_request": 1,
            },
        }
    return normalize_config(deep_merge(DEFAULT_CONFIG, overrides))


def generate_dataset(
    output_dir: str | Path,
    profile: str = HOT_ZONE,
    seed: int = 20261207,
    clean: bool = True,
) -> GenerateOutcome:
    if profile not in PROFILES:
        raise ValueError(f"Unknown profile {profile!r}; expected one of {PROFILES}")
    base_seed = int(seed) + PROFILE_SEED_OFFSET[profile]
    rng = np.random.default_rng(base_seed)
    payload_rng = np.random.default_rng(base_seed + 7919)
    output = Path(output_dir)
    if clean and output.exists():
        shutil.rmtree(output)
    payload_dir = output / "shards"
    payload_dir.mkdir(parents=True, exist_ok=True)

    if profile == HOT_ZONE:
        specs = _hot_catalog(rng)
        plan = _hot_plan(specs)
        requests = _timed_requests(plan, rng, 650, 1150)
    else:
        specs = _long_catalog(rng)
        plan = _long_plan(specs, rng)
        requests = _timed_requests(plan, rng, 450, 1250)

    links = _link_samples(rng, int(requests[-1]["logical_time_ms"]))
    config = _config_for_profile(profile)

    manifest_rows: list[dict[str, Any]] = []
    metadata_rows: list[dict[str, Any]] = []
    hotspot_ids: list[str] = []
    non_cacheable_ids: list[str] = []
    for spec in specs:
        payload = payload_rng.bytes(int(spec["length_bytes"]))
        payload_path = payload_dir / f"{spec['shard_id']}.bin"
        payload_path.write_bytes(payload)
        digest = sha256_bytes(payload)
        manifest_row = {
            "shard_id": spec["shard_id"],
            "stele_id": spec["stele_id"],
            "stele_title": spec["stele_title"],
            "shard_index": spec["shard_index"],
            "category": spec["category"],
            "length_bytes": spec["length_bytes"],
            "digest": digest,
            "digest_algorithm": "sha256",
            "payload_file": f"shards/{spec['shard_id']}.bin",
        }
        metadata_row = {
            "shard_id": spec["shard_id"],
            "stele_id": spec["stele_id"],
            "category": spec["category"],
            "version": spec["version"],
            "length_bytes": spec["length_bytes"],
            "digest": digest,
            "digest_algorithm": "sha256",
            "cacheable": spec["cacheable"],
        }
        manifest_rows.append(manifest_row)
        metadata_rows.append(metadata_row)
        if spec["hotspot"]:
            hotspot_ids.append(spec["shard_id"])
        if not spec["cacheable"]:
            non_cacheable_ids.append(spec["shard_id"])

    manifest_document = {
        "schema_version": 1,
        "dataset_profile": profile,
        "generator_seed": int(seed),
        "deterministic": True,
        "cache_capacity_bytes": config["cache_capacity_bytes"],
        "shards": manifest_rows,
    }
    metadata_document = {"schema_version": 1, "shards": metadata_rows}
    write_json(output / "cache_config.json", config)
    write_json(output / "shard_manifest.json", manifest_document)
    write_json(output / "shard_metadata.json", metadata_document)
    write_jsonl(output / "requests.jsonl", requests)
    write_jsonl(output / "link_samples.jsonl", links)

    dataset = Dataset(
        root=output,
        config=config,
        manifest=manifest_document,
        metadata=metadata_document,
        requests=requests,
        links=links,
    )
    validation = validate_dataset(dataset)
    result = simulate_dataset(dataset, validation)
    truth = {
        "schema_version": 1,
        "generator": "stele_cache.generator",
        "profile": profile,
        "seed": int(seed),
        "seed_offset": PROFILE_SEED_OFFSET[profile],
        "deterministic": True,
        "hotspot_shard_ids": sorted(hotspot_ids),
        "non_cacheable_shard_ids": sorted(non_cacheable_ids),
        "expected_requests": [
            {
                "seq": decision["seq"],
                "request_id": decision["request_id"],
                "logical_time_ms": decision["logical_time_ms"],
                "shard_id": decision["shard_id"],
                "expected_decision": decision["decision"],
                "expected_hit": decision["hit"],
                "expected_version": decision["version"],
                "expected_cache_key": decision["cache_key"],
                "expected_hit_cache_key": decision["hit_cache_key"],
                "expected_prefetch_shards": decision["prefetch_shards"],
            }
            for decision in result.decisions
        ],
        "expected_eviction_order": [record["evicted_shard_id"] for record in result.evictions],
        "expected_eviction_records": result.evictions,
        "expected_final_resident": result.capacity_budget["resident_shard_ids"],
        "expected_hit_rate": result.accounts["summary"]["hit_rate"],
        "expected_miss_count": result.accounts["summary"]["miss_count"],
        "expected_total_source_latency_ms": result.accounts["summary"]["total_source_latency_ms"],
    }
    write_json(output / "truth.json", truth)
    write_json(
        output / "generator_manifest.json",
        {
            "schema_version": 1,
            "profile": profile,
            "seed": int(seed),
            "shard_count": len(specs),
            "request_count": len(requests),
            "link_sample_count": len(links),
            "hotspot_count": len(hotspot_ids),
            "non_cacheable_count": len(non_cacheable_ids),
            "truth_file": "truth.json",
        },
    )
    return GenerateOutcome(
        output_dir=output,
        profile=profile,
        seed=int(seed),
        shard_count=len(specs),
        request_count=len(requests),
        truth=truth,
        hit_rate=float(truth["expected_hit_rate"]),
        eviction_order=list(truth["expected_eviction_order"]),
    )


def generate_all(
    output_root: str | Path = "samples",
    seed: int = 20261207,
    profiles: tuple[str, ...] = PROFILES,
) -> list[GenerateOutcome]:
    root = Path(output_root)
    outcomes = []
    for profile in profiles:
        outcomes.append(generate_dataset(root / profile, profile=profile, seed=seed))
    return outcomes
