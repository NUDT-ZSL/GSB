from __future__ import annotations

import random
from typing import Any

from .common import canonical_json, sha256_file, sha256_text, write_json, write_jsonl
from .config import DAY_MS, DEFAULT_SEED, MIB, TIERS, Workspace, default_config

REGION_POOL = ["east", "south", "west", "north", "central"]


def _resource(
    rng: random.Random,
    resource_id: str,
    resource_type: str,
    tier: str,
    size_min_mib: int,
    size_max_mib: int,
    cutoff_ms: int,
) -> dict[str, Any]:
    size_bytes = rng.randint(size_min_mib, size_max_mib) * MIB + rng.randrange(MIB)
    created_at_ms = cutoff_ms - rng.randint(30 * DAY_MS, 420 * DAY_MS)
    return {
        "resource_id": resource_id,
        "resource_type": resource_type,
        "size_bytes": size_bytes,
        "created_at_ms": created_at_ms,
        "tier": tier,
    }


def _request_type(resource_type: str, rng: random.Random) -> str:
    if resource_type == "route_video":
        return "video_stream" if rng.random() < 0.92 else "video_preview"
    if resource_type == "guide_audio":
        return "audio_guide" if rng.random() < 0.9 else "guide_metadata"
    if resource_type == "route_image":
        return "route_image" if rng.random() < 0.95 else "image_thumbnail"
    return "metadata_pack"


def _region(rng: random.Random, regions: list[str]) -> str:
    return rng.choices(
        regions,
        weights=(30, 22, 18, 18, 12),
        k=1,
    )[0]


def _event(
    rng: random.Random,
    resource_id: str,
    timestamp_ms: int,
    resource_type: str,
    regions: list[str] | None,
    order: int,
) -> dict[str, Any]:
    return {
        "_order": order,
        "resource_id": resource_id,
        "timestamp_ms": int(timestamp_ms),
        "region": _region(rng, regions or REGION_POOL),
        "request_type": _request_type(resource_type, rng),
    }


def _old_timestamp(rng: random.Random, cutoff_ms: int, window_ms: int) -> int:
    return cutoff_ms - rng.randrange(1, window_ms + 1)


def _recent_timestamp(
    rng: random.Random,
    cutoff_ms: int,
    window_ms: int,
    bias_power: float = 2.0,
) -> int:
    age_ms = int((rng.random() ** bias_power) * window_ms)
    return cutoff_ms - age_ms - rng.randrange(0, 60_000)


def _add_historical_events(
    events: list[dict[str, Any]],
    rng: random.Random,
    resource: dict[str, Any],
    count: int,
    cutoff_ms: int,
    window_ms: int,
    recent_window_ms: int | None = None,
    bias_power: float = 2.0,
) -> None:
    for _ in range(count):
        if recent_window_ms is None:
            timestamp = _old_timestamp(rng, cutoff_ms, window_ms)
        else:
            timestamp = _recent_timestamp(
                rng, cutoff_ms, recent_window_ms, bias_power
            )
        events.append(
            _event(
                rng,
                resource["resource_id"],
                timestamp,
                resource["resource_type"],
                [],
                len(events),
            )
        )


def _add_post_cutoff_events(
    events: list[dict[str, Any]],
    rng: random.Random,
    resource: dict[str, Any],
    count: int,
    cutoff_ms: int,
    max_offset_ms: int,
) -> None:
    for index in range(count):
        base_offset = int((index + 1) * max_offset_ms / count)
        offset_ms = base_offset + rng.randrange(0, 60_000)
        events.append(
            _event(
                rng,
                resource["resource_id"],
                cutoff_ms + offset_ms,
                resource["resource_type"],
                [],
                len(events),
            )
        )


def generate_dataset(seed: int = DEFAULT_SEED) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    """Generate the complete deterministic input dataset.

    The RNG sequence is fixed by ``seed``. Curated workload profiles guarantee
    an edge capacity violation and two archive re-access samples.
    """
    config = default_config(seed)
    rng = random.Random(seed)
    cutoff_ms = int(config["stats_cutoff_ms"])
    history_window = int(config["history_window_ms"])
    regions = list(config["regions"])

    resources: list[dict[str, Any]] = []

    def add_resource(
        resource_id: str,
        resource_type: str,
        tier: str,
        size_min_mib: int,
        size_max_mib: int,
    ) -> dict[str, Any]:
        resource = _resource(
            rng,
            resource_id,
            resource_type,
            tier,
            size_min_mib,
            size_max_mib,
            cutoff_ms,
        )
        resources.append(resource)
        return resource

    edge_audio = [
        add_resource(f"R-EDGE-AUDIO-{index:02d}", "guide_audio", "edge", 15, 19)
        for index in range(1, 10)
    ]
    hot_videos = [
        add_resource(f"R-REG-VIDEO-HOT-{index:02d}", "route_video", "regional", 16, 22)
        for index in range(1, 5)
    ]
    regional_audio = [
        add_resource(f"R-REG-AUDIO-{index:02d}", "guide_audio", "regional", 8, 16)
        for index in range(1, 7)
    ]
    regional_images = [
        add_resource(f"R-REG-IMAGE-{index:02d}", "route_image", "regional", 2, 8)
        for index in range(1, 5)
    ]
    regional_metadata = [
        add_resource(f"R-REG-META-{index:02d}", "metadata_pack", "regional", 1, 2)
        for index in range(1, 3)
    ]
    recall_high = add_resource(
        "R-ARC-RECALL-01", "guide_audio", "archive", 10, 14
    )
    recall_low = add_resource(
        "R-ARC-RECALL-02", "guide_audio", "archive", 10, 14
    )
    archive_audio = [
        add_resource(f"R-ARC-AUDIO-{index:02d}", "guide_audio", "archive", 40, 110)
        for index in range(1, 7)
    ]
    archive_images = [
        add_resource(f"R-ARC-IMAGE-{index:02d}", "route_image", "archive", 60, 140)
        for index in range(1, 3)
    ]

    events: list[dict[str, Any]] = []

    for resource in edge_audio:
        count = rng.randint(18, 42)
        _add_historical_events(
            events, rng, resource, count, cutoff_ms, history_window
        )

    hot_counts = [
        rng.randint(210, 240),
        rng.randint(180, 210),
        rng.randint(150, 180),
        rng.randint(120, 150),
    ]
    for resource, count in zip(hot_videos, hot_counts):
        _add_historical_events(
            events,
            rng,
            resource,
            count,
            cutoff_ms,
            history_window,
            recent_window_ms=3 * DAY_MS,
            bias_power=2.0,
        )

    for resource in regional_audio:
        _add_historical_events(
            events, rng, resource, rng.randint(12, 32), cutoff_ms, history_window
        )
    for resource in regional_images:
        _add_historical_events(
            events, rng, resource, rng.randint(8, 20), cutoff_ms, history_window
        )
    for resource in regional_metadata:
        _add_historical_events(
            events, rng, resource, rng.randint(5, 12), cutoff_ms, history_window
        )

    _add_historical_events(
        events,
        rng,
        recall_high,
        rng.randint(58, 70),
        cutoff_ms,
        history_window,
        recent_window_ms=2 * DAY_MS,
        bias_power=3.0,
    )
    _add_post_cutoff_events(
        events, rng, recall_high, count=10, cutoff_ms=cutoff_ms, max_offset_ms=2 * DAY_MS // 24
    )
    _add_historical_events(
        events,
        rng,
        recall_low,
        rng.randint(16, 26),
        cutoff_ms,
        history_window,
    )
    _add_post_cutoff_events(
        events, rng, recall_low, count=12, cutoff_ms=cutoff_ms, max_offset_ms=4 * DAY_MS // 24
    )

    for resource in archive_audio:
        _add_historical_events(
            events, rng, resource, rng.randint(4, 14), cutoff_ms, history_window
        )
    for resource in archive_images:
        _add_historical_events(
            events, rng, resource, rng.randint(2, 8), cutoff_ms, history_window
        )

    events.sort(key=lambda event: (event["timestamp_ms"], event["_order"]))
    normalized_events: list[dict[str, Any]] = []
    for index, event in enumerate(events, start=1):
        normalized = {
            "event_id": f"EVT-{index:06d}",
            "resource_id": event["resource_id"],
            "timestamp_ms": event["timestamp_ms"],
            "region": event["region"],
            "request_type": event["request_type"],
        }
        normalized_events.append(normalized)

    return config, resources, normalized_events


def dataset_fingerprint(
    config: dict[str, Any],
    resources: list[dict[str, Any]],
    events: list[dict[str, Any]],
) -> str:
    return sha256_text(canonical_json({"config": config, "resources": resources, "events": events}))


def write_dataset(
    workspace: Workspace,
    seed: int = DEFAULT_SEED,
) -> dict[str, Any]:
    workspace.ensure_dirs()
    config, resources, events = generate_dataset(seed)
    write_json(workspace.config_path, config)
    write_json(workspace.resources_path, resources)
    write_jsonl(workspace.events_path, events)

    manifest = {
        "generator_profile": config["generator_profile"],
        "seed": seed,
        "dataset_fingerprint": dataset_fingerprint(config, resources, events),
        "resource_count": len(resources),
        "event_count": len(events),
        "files": {
            "config.json": {
                "bytes": workspace.config_path.stat().st_size,
                "sha256": sha256_file(workspace.config_path),
            },
            "resources.json": {
                "bytes": workspace.resources_path.stat().st_size,
                "sha256": sha256_file(workspace.resources_path),
            },
            "events.jsonl": {
                "bytes": workspace.events_path.stat().st_size,
                "sha256": sha256_file(workspace.events_path),
            },
        },
        "determinism": "同一 seed 下 generate_dataset 返回的 canonical JSON 完全一致",
        "injected_samples": {
            "over_capacity_tier": "edge",
            "edge_cold_resource_prefix": "R-EDGE-AUDIO-",
            "hot_video_resource_prefix": "R-REG-VIDEO-HOT-",
            "archive_recall_resource_ids": ["R-ARC-RECALL-01", "R-ARC-RECALL-02"],
        },
    }
    write_json(workspace.manifest_path, manifest)
    return manifest


def replay_verification(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    first = generate_dataset(seed)
    second = generate_dataset(seed)
    same = canonical_json(first) == canonical_json(second)
    return {
        "seed": seed,
        "replay_matches": same,
        "resource_count": len(first[1]),
        "event_count": len(first[2]),
        "dataset_fingerprint": dataset_fingerprint(*first),
        "tier_counts": {
            tier: sum(1 for resource in first[1] if resource["tier"] == tier)
            for tier in TIERS
        },
    }
