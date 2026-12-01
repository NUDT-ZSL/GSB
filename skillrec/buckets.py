"""Power-of-two degree bucketing and hot-bucket down-weighting."""

from __future__ import annotations

import math
from typing import Any


def degree_bucket(degree: int) -> dict[str, Any]:
    """Bucket an integer node degree into a power interval.

    Degree ``d >= 1`` goes to bucket ``k = floor(log2(d))`` covering the
    half-open integer interval ``[2**k, 2**(k+1))`` (i.e.
    ``[2**k, 2**(k+1) - 1]``).  Isolated nodes (degree 0) get the dedicated
    ``degree_0`` bucket.
    """
    d = int(degree)
    if d <= 0:
        return {
            "bucket_index": -1,
            "bucket": "degree_0",
            "range": [0, 0],
            "range_label": "[0,0]",
        }
    index = math.floor(math.log2(d))
    low = 2**index
    high = 2 ** (index + 1)
    return {
        "bucket_index": index,
        "bucket": f"pow2_{index}",
        "range": [low, high],
        "range_label": f"[{low},{high})",
    }


def bucket_discount(bucket_index: int, downweight: float) -> float:
    """Multiplicative sampling discount for a degree bucket.

    Higher (hotter, higher-degree) buckets receive a smaller weight.  The
    zero-degree bucket is treated like the coldest bucket (discount 1).
    """
    effective_index = max(0, int(bucket_index))
    return 1.0 / (1.0 + float(downweight) * effective_index)
