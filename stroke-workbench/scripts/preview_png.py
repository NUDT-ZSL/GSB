#!/usr/bin/env python3
"""Rasterize output/sample_layout.json to PNG using only NumPy + stdlib.

This is a verification/preview helper (the canonical preview deliverable is
sample_sheet.svg).  It lets the workbench be visually inspected without any
third-party image library.
"""

from __future__ import annotations

import struct
import sys
import zlib
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from strokebench.io_utils import load_json  # noqa: E402


def hex_to_rgb(color: str) -> tuple[int, int, int]:
    color = color.lstrip("#")
    return tuple(int(color[i : i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def write_png(path: Path, rgba: np.ndarray) -> None:
    height, width, _ = rgba.shape

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    raw = b"".join(b"\x00" + np.ascontiguousarray(row).tobytes() for row in rgba)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )
    path.write_bytes(png)


def rasterize_polygon(canvas: np.ndarray, points: np.ndarray, rgb: tuple[int, int, int]) -> None:
    """Even-odd scanline fill of one polygon into an HxWx3 uint8 canvas."""
    height, width, _ = canvas.shape
    pts = np.asarray(points, dtype=float)
    y_min = max(0, int(np.floor(pts[:, 1].min())))
    y_max = min(height - 1, int(np.ceil(pts[:, 1].max())))
    for row in range(y_min, y_max + 1):
        y = row + 0.5
        xs: list[float] = []
        n = len(pts)
        for i in range(n):
            x1, y1 = pts[i]
            x2, y2 = pts[(i + 1) % n]
            if (y1 <= y < y2) or (y2 <= y < y1):
                x_cross = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
                xs.append(x_cross)
        xs.sort()
        for k in range(0, len(xs) - 1, 2):
            x0 = max(0, int(np.ceil(xs[k] - 0.5)))
            x1 = min(width, int(np.floor(xs[k + 1] + 0.5)) + 1)
            if x1 > x0:
                canvas[row, x0:x1, :] = rgb


def render(layout: dict, out_path: Path, scale: int = 2, char_filter: str | None = None) -> Path:
    canvas_w = int(layout["canvas_pt"]["width"] * scale)
    canvas_h = int(layout["canvas_pt"]["height"] * scale)
    canvas = np.full((canvas_h, canvas_w, 3), 255, dtype=np.uint8)
    for stroke in layout["stroke_render_data"]:
        if char_filter is not None and stroke["char"] != char_filter:
            continue
        pts = np.asarray(stroke["canvas_points"], dtype=float) * scale
        rgb = hex_to_rgb(stroke["render"]["fill"])
        rasterize_polygon(canvas, pts, rgb)
    rgba = np.dstack([canvas, np.full((canvas_h, canvas_w), 255, dtype=np.uint8)])
    write_png(out_path, rgba)
    print(f"wrote {out_path} ({canvas_w}x{canvas_h})")
    return out_path


def main() -> int:
    layout = load_json(ROOT / "output" / "sample_layout.json")
    render(layout, ROOT / "output" / "sample_sheet_preview.png", scale=2)
    render(layout, ROOT / "output" / "yong_zoom.png", scale=4, char_filter="永")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
