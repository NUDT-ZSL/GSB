"""Deterministic ASCII PPM/PGM writers and JSON report helpers."""

from __future__ import annotations

import json

import numpy as np

VIS_COLORS = {
    0: (0, 0, 0),
    1: (70, 160, 90),
    2: (220, 70, 60),
}


def _to_u8(colors):
    colors = np.clip(np.asarray(colors, dtype=np.float64), 0.0, 1.0)
    return (colors * 255.0 + 0.5).astype(np.int32)


def write_ppm(path, rgb):
    """Write an ASCII (P3) PPM from an HxWx3 integer array."""
    rgb = np.asarray(rgb)
    height, width = rgb.shape[0], rgb.shape[1]
    lines = ["P3", "%d %d" % (width, height), "255"]
    for py in range(height):
        row = []
        for px in range(width):
            r, g, b = (int(v) for v in rgb[py, px])
            row.append("%d %d %d" % (r, g, b))
        lines.append("  ".join(row))
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines) + "\n")


def write_pgm(path, gray):
    """Write an ASCII (P2) PGM from an HxW integer array."""
    gray = np.asarray(gray)
    height, width = gray.shape
    lines = ["P2", "%d %d" % (width, height), "255"]
    for py in range(height):
        lines.append(" ".join(str(int(v)) for v in gray[py]))
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines) + "\n")


def color_map(colors):
    return _to_u8(colors)


def visibility_map(visibility):
    height, width = visibility.shape
    rgb = np.zeros((height, width, 3), dtype=np.int32)
    for value, color in VIS_COLORS.items():
        rgb[visibility == value] = color
    return rgb


def intensity_map(intensity):
    intensity = np.asarray(intensity, dtype=np.float64)
    peak = float(np.max(intensity)) if intensity.size else 0.0
    if peak > 0.0:
        normalized = intensity / peak
    else:
        normalized = np.zeros_like(intensity)
    return _to_u8(normalized)


def boundary_map(boundary, colors):
    base = _to_u8(colors) // 3
    base[boundary] = (255, 255, 255)
    return base


def mask_map(mask):
    return np.where(mask, 255, 0).astype(np.int32)


def write_report(path, report):
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(report, handle, indent=2, sort_keys=True)
        handle.write("\n")
