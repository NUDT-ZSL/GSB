"""Exact local/full recomposition comparison and fragment-table diffs."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .compositing import CompositeResult
from .modification import (
    LocalRecomposeResult,
    serialize_fragment,
)
from .peeling import FragmentTable


@dataclass(frozen=True)
class ComparisonResult:
    consistent: bool
    first_mismatch: dict | None
    affected_pixels_exact: bool
    unaffected_pixels_exact: bool
    local_vs_full_max_abs_channel_delta: float
    differ_pixel_count: int
    affected_pixel_count: int
    first_fragment_difference_for_mismatch: dict | None


def _fragment_rows(table: FragmentTable, u: int, v: int) -> list[dict]:
    return [serialize_fragment(f) for f in table.at(u, v)]


def _first_fragment_difference(
    a: FragmentTable, b: FragmentTable, u: int, v: int
) -> dict:
    fa = _fragment_rows(a, u, v)
    fb = _fragment_rows(b, u, v)
    n = max(len(fa), len(fb))
    for i in range(n):
        left = fa[i] if i < len(fa) else None
        right = fb[i] if i < len(fb) else None
        if left != right:
            owner = -1
            for row in (left, right):
                if row is not None and row["kind"] == "coating":
                    owner = int(row["layer_id"])
                    break
            return {
                "fragment_index": i,
                "baseline_or_local": left,
                "full_recompose": right,
                "local_rows": fa,
                "full_rows": fb,
                "owner_layer_id": owner,
            }
    return {
        "fragment_index": None,
        "local_rows": fa,
        "full_rows": fb,
        "owner_layer_id": -1,
    }


def compare_local_full(
    local: LocalRecomposeResult,
    full_table: FragmentTable,
    full_composite: CompositeResult,
    baseline_composite: CompositeResult,
) -> ComparisonResult:
    local_rgb = local.composite.rgb
    full_rgb = full_composite.rgb
    affected = local.plan.affected_mask
    diff = np.any(local_rgb != full_rgb, axis=2)
    differ_count = int(diff.sum())
    first = None
    first_diff = None
    if differ_count:
        ys, xs = np.nonzero(diff)
        v = int(ys[0])
        u = int(xs[0])
        delta = local_rgb[v, u] - full_rgb[v, u]
        first_diff = _first_fragment_difference(local.table, full_table, u, v)
        first = {
            "u": u,
            "v": v,
            "local_rgb": [float(x) for x in local_rgb[v, u]],
            "full_rgb": [float(x) for x in full_rgb[v, u]],
            "delta_rgb": [float(x) for x in delta],
            "owner_layer_id": first_diff.get("owner_layer_id", -1),
            "fragment_table_diff": first_diff,
        }
    affected_exact = not bool(np.any(diff & affected))
    unaffected_exact = bool(
        np.array_equal(local_rgb[~affected], full_rgb[~affected])
        and np.array_equal(local_rgb[~affected], baseline_composite.rgb[~affected])
    )
    max_delta = (
        float(np.max(np.abs(local_rgb - full_rgb))) if local_rgb.size else 0.0
    )
    return ComparisonResult(
        consistent=bool(not np.any(diff)),
        first_mismatch=first,
        affected_pixels_exact=affected_exact,
        unaffected_pixels_exact=unaffected_exact,
        local_vs_full_max_abs_channel_delta=max_delta,
        differ_pixel_count=differ_count,
        affected_pixel_count=int(affected.sum()),
        first_fragment_difference_for_mismatch=first_diff,
    )
