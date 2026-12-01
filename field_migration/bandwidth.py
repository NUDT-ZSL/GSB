"""Bandwidth profile resolution and non-negative migration limits."""

from __future__ import annotations

import math
from typing import Any

from .model import profile_for_node, upload_samples


def resolve_samples(
    scenario: dict[str, Any], source_node_id: str
) -> dict[str, Any]:
    profile = profile_for_node(scenario, source_node_id)
    samples = upload_samples(profile)
    if not samples:
        samples = [0]
    return {
        "uplink_limit_bps": int(profile["uplink_limit_bps"]),
        "upload_usage_samples_bps": [max(0, int(value)) for value in samples],
        "batch_seconds": float(profile["batch_seconds"]),
        "migration_reserve_ratio": float(profile["migration_reserve_ratio"]),
    }


def available_bandwidth(
    uplink_limit_bps: int,
    upload_usage_bps: int,
    reserve_ratio: float = 1.0,
) -> dict[str, Any]:
    """Never return a negative migration budget."""

    available = max(0, int(uplink_limit_bps) - max(0, int(upload_usage_bps)))
    migration_limit = math.floor(available * reserve_ratio)
    migration_limit = max(0, min(migration_limit, int(uplink_limit_bps)))
    combined = max(0, int(upload_usage_bps)) + migration_limit
    if migration_limit == 0:
        if combined >= int(uplink_limit_bps):
            conclusion = "上行带宽已饱和，本批可用迁移带宽为 0，暂不安排迁移"
        else:
            conclusion = "保留比例使迁移限速为 0，本批暂不安排迁移"
    else:
        conclusion = "迁移限速取可用带宽，上传占用与迁移占用之和不超过上行上限"
    return {
        "available_bps": available,
        "migration_limit_bps": migration_limit,
        "combined_occupied_bps": combined,
        "headroom_bps": max(0, int(uplink_limit_bps) - combined),
        "zero_bandwidth": migration_limit == 0,
        "conclusion": conclusion,
    }

