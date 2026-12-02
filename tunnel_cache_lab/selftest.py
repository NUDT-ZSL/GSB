#!/usr/bin/env python3
"""Standard-library-only assertions for the caching decision kernel."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from cachekernel.clock import VirtualClock  # noqa: E402
from cachekernel.headers import parse_cache_control  # noqa: E402
from cachekernel.runner import load_sequence, run_once  # noqa: E402
from cachekernel.storage import build_cache_key  # noqa: E402


BASE = os.path.dirname(os.path.abspath(__file__))


def main():
    sequence = load_sequence(os.path.join(BASE, "data"))
    output_dir = os.path.join(BASE, "output", "selftest")
    result = run_once(
        sequence,
        os.path.join(BASE, "data"),
        output_dir,
        origin_port=8321,
        proxy_port=8322,
    )

    records = {item["step"]: item for item in result["proxy"]["records"]}

    assert result["audit"]["ok"], "audit must pass"
    assert result["audit"]["byte_diff_alerts"] == [], "no byte diffs"

    # Fresh hit serves from cache without an upstream request.
    assert records[2]["hit_class"] == "HIT"
    assert records[2]["upstream_status"] is None

    # no-cache forces a conditional 304 and replays the stored body.
    assert records[4]["hit_class"] == "REVALIDATE_HIT"
    assert records[4]["upstream_status"] == 304
    assert records[4]["validation"]["if_none_match"] == '"r2-v1"'

    # ETag change turns revalidation into a whole-entry 200 replacement.
    assert records[14]["hit_class"] == "REVALIDATE_MISS"
    assert records[14]["upstream_status"] == 200

    # Vary variants never share a key; missing header gets its own entry.
    keys = {records[step]["cache_key"] for step in (7, 8, 9, 10)}
    assert len(keys) == 3, keys
    assert records[9]["hit_class"] == "MISS"

    # Expired-but-retained entry is revalidated with 304 and refreshed.
    assert records[16]["hit_class"] == "REVALIDATE_HIT"
    assert records[16]["upstream_status"] == 304

    # LRU-evicted key must go back to the origin.
    assert records[19]["hit_class"] == "MISS"
    assert records[19]["upstream_status"] == 200

    # Upload invalidates the URI and the next GET is a fresh MISS.
    assert records[21]["hit_class"] == "UPLOAD_INVALIDATE"
    assert records[22]["hit_class"] == "MISS"

    # no-store responses are never cached.
    assert records[23]["initial_decision"] == "non-cacheable"

    # Cache key construction keeps Vary selection explicit.
    clock = VirtualClock()
    key = build_cache_key(
        "/x",
        ["x-tunnel-group"],
        [("X-Tunnel-Group", "A")],
    )
    assert key == "/x|vary{x-tunnel-group=A}"

    cc = parse_cache_control("no-cache, max-age=30, private")
    assert cc["no-cache"] is True and cc["max-age"] == 30

    print("selftest OK: %d requests, audit clean" % len(records))


if __name__ == "__main__":
    main()
