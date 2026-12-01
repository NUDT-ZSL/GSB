"""Shared business rules and deterministic time/number helpers."""

from __future__ import annotations

from datetime import datetime, timezone

SEED = 20261202

WINDOW_SECONDS = 30 * 60
LOAD_WINDOW_SECONDS = 60
FAILURE_ADJACENCY_SECONDS = 120
MIN_OUTAGE_CLUSTER_SIZE = 2
HOT_TOP_N = 10
SHARD_COUNT = 1200

# A tile in EDGE_CACHE is treated as a cache hit only when it is within the
# edge admission size. Oversized edge-tier tiles are served through origin.
CACHE_ADMISSION_BYTES = 32 * 1024**2
LARGE_SHARD_BYTES = 16 * 1024**2
ORIGIN_TIMEOUT_DURATION_MS = 30_000

ROUTE_HIT = "HIT"
ROUTE_ORIGIN = "ORIGIN"

ATTRIBUTED = "ATTRIBUTED"
UNATTRIBUTED = "UNATTRIBUTED"

CLASS_ORIGIN_TIMEOUT = "ORIGIN_TIMEOUT"
CLASS_NODE_UNREACHABLE = "NODE_UNREACHABLE"


def normalize_route(value: object) -> str | None:
    """Normalize the event's self-reported hit/origin marker."""
    if value is None:
        return None
    if isinstance(value, bool):
        return ROUTE_HIT if value else ROUTE_ORIGIN
    if isinstance(value, (int, float)):
        return ROUTE_HIT if int(value) == 1 else ROUTE_ORIGIN

    text = str(value).strip().lower().replace("-", "_").replace(" ", "_")
    mapping = {
        "hit": ROUTE_HIT,
        "cache_hit": ROUTE_HIT,
        "cached": ROUTE_HIT,
        "true": ROUTE_HIT,
        "1": ROUTE_HIT,
        "origin": ROUTE_ORIGIN,
        "origin_fetch": ROUTE_ORIGIN,
        "origin_read": ROUTE_ORIGIN,
        "miss": ROUTE_ORIGIN,
        "cache_miss": ROUTE_ORIGIN,
        "false": ROUTE_ORIGIN,
        "0": ROUTE_ORIGIN,
    }
    return mapping.get(text)


def derive_route(shard: dict) -> str:
    """Derive hit/origin from storage layer and shard size."""
    layer = str(shard.get("storage_layer", "")).strip().upper()
    size_bytes = int(shard.get("size_bytes", 0) or 0)
    if layer == "EDGE_CACHE" and size_bytes <= CACHE_ADMISSION_BYTES:
        return ROUTE_HIT
    return ROUTE_ORIGIN


def parse_timestamp(value: object) -> float | None:
    """Parse ISO-8601 timestamps, including a trailing Z."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def format_timestamp(epoch_seconds: float) -> str:
    """Format an epoch value as deterministic UTC ISO-8601."""
    return datetime.fromtimestamp(float(epoch_seconds), timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def merge_ranges(values: list[int] | set[int] | tuple[int, ...]) -> list[list[int]]:
    """Merge sorted integer sequence numbers into inclusive contiguous ranges."""
    ordered = sorted(set(int(value) for value in values))
    if not ordered:
        return []
    ranges: list[list[int]] = []
    start = previous = ordered[0]
    for value in ordered[1:]:
        if value == previous + 1:
            previous = value
            continue
        ranges.append([start, previous])
        start = previous = value
    ranges.append([start, previous])
    return ranges


def ratio_view(numerator: int, denominator: int) -> dict:
    """Return an exact rational plus a stable rounded numeric ratio."""
    denominator = max(int(denominator), 0)
    numerator = max(int(numerator), 0)
    if denominator == 0:
        return {
            "numerator": numerator,
            "denominator": 0,
            "exact": "0/0",
            "value": 0.0,
        }
    return {
        "numerator": numerator,
        "denominator": denominator,
        "exact": f"{numerator}/{denominator}",
        "value": round(numerator / denominator, 6),
    }
