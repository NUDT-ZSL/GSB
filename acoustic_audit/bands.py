"""Frequency-band metadata and per-element band annotation."""
from __future__ import annotations

from typing import Any


def band_table(graph: dict) -> list[dict]:
    """Return band descriptors ``[{id,label,center_hz,range_hz,bin_indices}]``."""
    centers = graph.get("band_centers_hz", [])
    ranges = graph.get("band_ranges_hz", [])
    labels = graph.get("band_labels", [])
    bin_index = graph.get("bin_band_index", [])
    table = []
    for k, center in enumerate(centers):
        bin_indices = [i for i, b in enumerate(bin_index) if b == k]
        rng = ranges[k] if k < len(ranges) else [None, None]
        label = labels[k] if k < len(labels) else f"band_{k}"
        table.append({"id": f"band_{k}", "index": k, "label": label,
                      "center_hz": center, "range_hz": rng,
                      "bin_indices": bin_indices})
    return table


def band_for_last_axis(graph: dict, last_coord: int) -> dict | None:
    """Map a last-axis coordinate (frequency bin) to its band descriptor."""
    bins = graph.get("frequency_bins_hz", [])
    bin_band = graph.get("bin_band_index", [])
    if last_coord >= len(bin_band):
        return None
    k = int(bin_band[last_coord])
    table = band_table(graph)
    if k >= len(table):
        return {"id": f"band_{k}", "index": k, "label": f"band_{k}",
                "center_hz": None, "range_hz": [None, None],
                "bin_indices": [i for i, b in enumerate(bin_band) if b == k]}
    band = dict(table[k])
    if last_coord < len(bins):
        band["bin_hz"] = bins[last_coord]
    return band


def annotate_index(graph: dict, node: dict, flat_index: tuple[int, ...]) -> dict | None:
    """Attach band info to a flat tensor index when the last axis is frequency."""
    axes = node.get("axes") or []
    if not flat_index:
        return None
    last = flat_index[-1]
    if axes and axes[-1] in ("freq_bin", "band"):
        return band_for_last_axis(graph, last)
    # Fallback: infer from axis length matching the frequency grid.
    freq_len = len(graph.get("frequency_bins_hz", []))
    shape = node.get("shape", [])
    if freq_len and shape and shape[-1] == freq_len:
        return band_for_last_axis(graph, last)
    band_len = len(graph.get("band_centers_hz", []))
    if band_len and shape and shape[-1] == band_len:
        table = band_table(graph)
        if last < len(table):
            return dict(table[last])
    return None


def band_range_summary(graph: dict, coords: list[int]) -> dict:
    """Summarize the union band range covered by last-axis coordinates."""
    bands = [band_for_last_axis(graph, c) for c in coords]
    bands = [b for b in bands if b]
    if not bands:
        return {"bands": [], "range_hz": [None, None]}
    lows = [b["range_hz"][0] for b in bands if b.get("range_hz") and
            b["range_hz"][0] is not None]
    highs = [b["range_hz"][1] for b in bands if b.get("range_hz") and
             b["range_hz"][1] is not None]
    unique_bands: dict[str, dict] = {}
    for b in bands:
        unique_bands.setdefault(b["id"], {"id": b["id"], "label": b["label"],
                                          "range_hz": b["range_hz"]})
    return {"bands": list(unique_bands.values()),
            "range_hz": [min(lows) if lows else None,
                         max(highs) if highs else None]}
