"""Dependency-free PNG writer plus a tiny drawing canvas and colormaps.

Only NumPy + the stdlib are used so diagnostic views can always be produced
in a clean environment that only installs NumPy.
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path
from typing import Sequence

import numpy as np


def _chunk(tag: bytes, data: bytes) -> bytes:
    chunk = tag + data
    return struct.pack(">I", len(data)) + chunk + struct.pack(
        ">I", zlib.crc32(chunk) & 0xFFFFFFFF)


def write_png(path: str | Path, image: np.ndarray) -> Path:
    """Write an ``(H, W)`` uint8 grayscale or ``(H, W, 3)`` uint8 RGB PNG."""
    array = np.asarray(image)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if array.ndim == 2:
        height, width = array.shape
        color_type, channels = 0, 1
        pixels = array.astype(np.uint8)
    elif array.ndim == 3 and array.shape[2] == 3:
        height, width, _ = array.shape
        color_type, channels = 2, 3
        pixels = array.astype(np.uint8)
    elif array.ndim == 3 and array.shape[2] == 4:
        height, width, _ = array.shape
        color_type, channels = 6, 4
        pixels = array.astype(np.uint8)
    else:
        raise ValueError(f"unsupported PNG image shape: {array.shape}")

    row_bytes = width * channels
    raw = np.zeros((height, 1 + row_bytes), dtype=np.uint8)
    raw[:, 0] = 0
    raw[:, 1:] = pixels.reshape(height, row_bytes)
    compressed = zlib.compress(raw.tobytes(), level=6)
    header = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    with path.open("wb") as handle:
        handle.write(b"\x89PNG\r\n\x1a\n")
        handle.write(_chunk(b"IHDR", header))
        handle.write(_chunk(b"IDAT", compressed))
        handle.write(_chunk(b"IEND", b""))
    return path


# ---------------------------------------------------------------------------
# Colormaps
# ---------------------------------------------------------------------------

_VIRIDIS_STOPS = np.array([
    (68, 1, 84), (72, 40, 120), (62, 74, 137), (49, 104, 142),
    (38, 130, 142), (31, 158, 137), (53, 183, 121), (109, 205, 89),
    (180, 222, 44), (253, 231, 37),
], dtype=np.float64)

_HOT_STOPS = np.array([
    (0, 0, 0), (60, 0, 0), (140, 20, 0), (220, 80, 0),
    (255, 170, 40), (255, 240, 160), (255, 255, 255),
], dtype=np.float64)


def colormap_lut(name: str = "viridis", size: int = 256) -> np.ndarray:
    stops = _VIRIDIS_STOPS if name == "viridis" else _HOT_STOPS
    positions = np.linspace(0.0, 1.0, len(stops))
    query = np.linspace(0.0, 1.0, size)
    lut = np.empty((size, 3), dtype=np.uint8)
    for channel in range(3):
        lut[:, channel] = np.clip(
            np.interp(query, positions, stops[:, channel]), 0, 255).astype(np.uint8)
    return lut


def apply_colormap(values: np.ndarray, vmin: float | None = None,
                   vmax: float | None = None, name: str = "viridis") -> np.ndarray:
    """Map a 2-D scalar field to an HxWx3 uint8 RGB image."""
    field = np.asarray(values, dtype=np.float64)
    finite = field[np.isfinite(field)]
    if vmin is None:
        vmin = float(finite.min()) if finite.size else 0.0
    if vmax is None:
        vmax = float(finite.max()) if finite.size else 1.0
    if vmax <= vmin:
        vmax = vmin + 1e-9
    normalized = np.clip((np.nan_to_num(field, nan=vmin) - vmin) / (vmax - vmin), 0, 1)
    lut = colormap_lut(name)
    return lut[(normalized * 255).astype(np.int64)]


# ---------------------------------------------------------------------------
# Minimal 5x7 bitmap font (uppercase, digits, common punctuation)
# ---------------------------------------------------------------------------

_FONT: dict[str, tuple[str, ...]] = {
    " ": (".....",) * 7,
    "A": (".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"),
    "B": ("####.", "#...#", "#...#", "####.", "#...#", "#...#", "####."),
    "C": (".####", "#....", "#....", "#....", "#....", "#....", ".####"),
    "D": ("####.", "#...#", "#...#", "#...#", "#...#", "#...#", "####."),
    "E": ("#####", "#....", "#....", "####.", "#....", "#....", "#####"),
    "F": ("#####", "#....", "#....", "####.", "#....", "#....", "#...."),
    "G": (".####", "#....", "#....", "#.###", "#...#", "#...#", ".####"),
    "H": ("#...#", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"),
    "I": ("#####", "..#..", "..#..", "..#..", "..#..", "..#..", "#####"),
    "J": ("..###", "...#.", "...#.", "...#.", "...#.", "#..#.", ".##.."),
    "K": ("#...#", "#..#.", "#.#..", "##...", "#.#..", "#..#.", "#...#"),
    "L": ("#....", "#....", "#....", "#....", "#....", "#....", "#####"),
    "M": ("#...#", "##.##", "#.#.#", "#.#.#", "#...#", "#...#", "#...#"),
    "N": ("#...#", "##..#", "#.#.#", "#..##", "#...#", "#...#", "#...#"),
    "O": (".###.", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."),
    "P": ("####.", "#...#", "#...#", "####.", "#....", "#....", "#...."),
    "Q": (".###.", "#...#", "#...#", "#...#", "#.#.#", "#..#.", ".##.#"),
    "R": ("####.", "#...#", "#...#", "####.", "#.#..", "#..#.", "#...#"),
    "S": (".####", "#....", "#....", ".###.", "....#", "....#", "####."),
    "T": ("#####", "..#..", "..#..", "..#..", "..#..", "..#..", "..#.."),
    "U": ("#...#", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."),
    "V": ("#...#", "#...#", "#...#", "#...#", "#...#", ".#.#.", "..#.."),
    "W": ("#...#", "#...#", "#...#", "#.#.#", "#.#.#", "##.##", "#...#"),
    "X": ("#...#", "#...#", ".#.#.", "..#..", ".#.#.", "#...#", "#...#"),
    "Y": ("#...#", "#...#", ".#.#.", "..#..", "..#..", "..#..", "..#.."),
    "Z": ("#####", "....#", "...#.", "..#..", ".#...", "#....", "#####"),
    "0": (".###.", "#...#", "#..##", "#.#.#", "##..#", "#...#", ".###."),
    "1": ("..#..", ".##..", "..#..", "..#..", "..#..", "..#..", ".###."),
    "2": (".###.", "#...#", "....#", "...#.", "..#..", ".#...", "#####"),
    "3": (".###.", "#...#", "....#", "..##.", "....#", "#...#", ".###."),
    "4": ("...#.", "..##.", ".#.#.", "#..#.", "#####", "...#.", "...#."),
    "5": ("#####", "#....", "#....", "####.", "....#", "#...#", ".###."),
    "6": ("..##.", ".#...", "#....", "####.", "#...#", "#...#", ".###."),
    "7": ("#####", "....#", "...#.", "..#..", ".#...", ".#...", ".#..."),
    "8": (".###.", "#...#", "#...#", ".###.", "#...#", "#...#", ".###."),
    "9": (".###.", "#...#", "#...#", ".####", "....#", "...#.", ".##.."),
    ".": (".....",) * 6 + (".##..",),
    ",": (".....",) * 5 + (".##..", "#...."),
    ":": (".....", ".##..", ".##..", ".....", ".##..", ".##..", "....."),
    "!": ("..#..", "..#..", "..#..", "..#..", "..#..", ".....", "..#.."),
    "?": (".###.", "#...#", "....#", "..##.", "..#..", ".....", "..#.."),
    "/": ("....#", "....#", "...#.", "..#..", ".#...", "#....", "#...."),
    "-": (".....", ".....", ".....", "#####", ".....", ".....", "....."),
    "_": (".....",) * 6 + ("#####",),
    "=": (".....", ".....", "#####", ".....", "#####", ".....", "....."),
    "+": (".....", "..#..", "..#..", "#####", "..#..", "..#..", "....."),
    "%": ("##..#", "##.#.", "..#..", "..#..", ".#...", "#..##", "#..##"),
    "(": ("..#..", ".#...", "#....", "#....", "#....", ".#...", "..#.."),
    ")": ("..#..", "...#.", "....#", "....#", "....#", "...#.", "..#.."),
    "[": (".###.", ".#...", ".#...", ".#...", ".#...", ".#...", ".###."),
    "]": (".###.", "...#.", "...#.", "...#.", "...#.", "...#.", ".###."),
    "<": ("...#.", "..#..", ".#...", "#....", ".#...", "..#..", "...#."),
    ">": (".#...", "..#..", "...#.", "....#", "...#.", "..#..", ".#..."),
    "#": (".#.#.", ".#.#.", "#####", ".#.#.", "#####", ".#.#.", ".#.#."),
    "*": (".....", "#.#.#", ".###.", "#####", ".###.", "#.#.#", "....."),
    "|": ("..#..",) * 7,
    "'": ("..#..", "..#..", ".....", ".....", ".....", ".....", "....."),
}


class Canvas:
    """Mutable RGB uint8 image with simple drawing helpers."""

    def __init__(self, image: np.ndarray):
        self.img = np.asarray(image)
        if self.img.ndim != 3 or self.img.shape[2] != 3:
            raise ValueError("Canvas requires an HxWx3 RGB array")
        self.height, self.width = self.img.shape[:2]

    def fill(self, color: Sequence[int]) -> "Canvas":
        self.img[:, :] = tuple(int(c) for c in color)
        return self

    def disc(self, cx: float, cy: float, radius: float,
             color: Sequence[int], alpha: float = 1.0) -> "Canvas":
        r = max(1, int(round(radius)))
        x0, x1 = max(0, int(cx) - r - 1), min(self.width, int(cx) + r + 2)
        y0, y1 = max(0, int(cy) - r - 1), min(self.height, int(cy) + r + 2)
        if x1 <= x0 or y1 <= y0:
            return self
        yy, xx = np.mgrid[y0:y1, x0:x1]
        mask = (xx - cx) ** 2 + (yy - cy) ** 2 <= radius ** 2
        self._blend(mask, slice(y0, y1), slice(x0, x1), color, alpha)
        return self

    def rect(self, x0: int, y0: int, x1: int, y1: int,
             color: Sequence[int], fill: bool = True, thickness: int = 1,
             alpha: float = 1.0) -> "Canvas":
        x0, x1 = int(round(x0)), int(round(x1))
        y0, y1 = int(round(y0)), int(round(y1))
        if fill:
            ax0, ax1 = max(0, x0), min(self.width, x1 + 1)
            ay0, ay1 = max(0, y0), min(self.height, y1 + 1)
            if ax1 > ax0 and ay1 > ay0:
                mask = np.ones((ay1 - ay0, ax1 - ax0), dtype=bool)
                self._blend(mask, slice(ay0, ay1), slice(ax0, ax1), color, alpha)
            return self
        t = max(1, thickness)
        self.rect(x0, y0, x1, y0 + t - 1, color, fill=True, alpha=alpha)
        self.rect(x0, y1 - t + 1, x1, y1, color, fill=True, alpha=alpha)
        self.rect(x0, y0, x0 + t - 1, y1, color, fill=True, alpha=alpha)
        self.rect(x1 - t + 1, y0, x1, y1, color, fill=True, alpha=alpha)
        return self

    def line(self, x0: float, y0: float, x1: float, y1: float,
             color: Sequence[int], thickness: int = 1, alpha: float = 1.0) -> "Canvas":
        length = float(np.hypot(x1 - x0, y1 - y0))
        steps = max(1, int(length / max(0.5, thickness * 0.6)))
        radius = max(0.6, thickness / 2.0)
        for i in range(steps + 1):
            q = i / steps
            self.disc(x0 + (x1 - x0) * q, y0 + (y1 - y0) * q, radius, color, alpha)
        return self

    def arrow(self, x0: float, y0: float, x1: float, y1: float,
              color: Sequence[int], thickness: int = 1, alpha: float = 1.0,
              head: float = 5.0) -> "Canvas":
        self.line(x0, y0, x1, y1, color, thickness, alpha)
        ang = float(np.arctan2(y1 - y0, x1 - x0))
        for delta in (np.pi * 0.82, -np.pi * 0.82):
            self.line(x1, y1, x1 + head * np.cos(ang + delta),
                      y1 + head * np.sin(ang + delta), color, thickness, alpha)
        return self

    def text(self, x: int, y: int, text: str, color: Sequence[int],
             scale: int = 1, alpha: float = 1.0) -> int:
        """Draw uppercase text; returns the x coordinate after the string."""
        cursor = int(x)
        for raw_char in str(text):
            char = raw_char.upper()
            glyph = _FONT.get(char, _FONT["?"])
            for row, pattern in enumerate(glyph):
                for col, cell in enumerate(pattern):
                    if cell != "#":
                        continue
                    px = cursor + col * scale
                    py = y + row * scale
                    self.rect(px, py, px + scale - 1, py + scale - 1,
                              color, fill=True, alpha=alpha)
            cursor += 6 * scale
        return cursor

    def text_width(self, text: str, scale: int = 1) -> int:
        return len(str(text)) * 6 * scale

    def overlay_mask(self, mask: np.ndarray, color: Sequence[int],
                     alpha: float = 0.5) -> "Canvas":
        """Alpha-blend a boolean HxW mask with ``color`` over the whole canvas."""
        self._blend(np.asarray(mask, dtype=bool), slice(None), slice(None),
                    color, alpha)
        return self

    def _blend(self, mask: np.ndarray, y_slice: slice, x_slice: slice,
               color: Sequence[int], alpha: float) -> None:
        region = self.img[y_slice, x_slice]
        if region.shape[:2] != mask.shape:
            return
        paint = np.asarray(color, dtype=np.float64)
        target = region.astype(np.float64)
        blended = target * (1.0 - alpha) + paint * alpha
        region[mask] = np.clip(blended[mask], 0, 255).astype(np.uint8)


def hstack_panels(panels: Sequence[np.ndarray], gap: int = 6,
                  background: tuple[int, int, int] = (255, 255, 255)) -> np.ndarray:
    """Horizontally stack same-height RGB panels with a gap."""
    height = max(p.shape[0] for p in panels)
    width = sum(p.shape[1] for p in panels) + gap * (len(panels) - 1)
    canvas = np.full((height, width, 3), background, dtype=np.uint8)
    cursor = 0
    for panel in panels:
        canvas[:panel.shape[0], cursor:cursor + panel.shape[1]] = panel
        cursor += panel.shape[1] + gap
    return canvas


def vstack_panels(panels: Sequence[np.ndarray], gap: int = 6,
                  background: tuple[int, int, int] = (255, 255, 255)) -> np.ndarray:
    """Vertically stack same-width RGB panels with a gap."""
    width = max(p.shape[1] for p in panels)
    height = sum(p.shape[0] for p in panels) + gap * (len(panels) - 1)
    canvas = np.full((height, width, 3), background, dtype=np.uint8)
    cursor = 0
    for panel in panels:
        canvas[cursor:cursor + panel.shape[0], :panel.shape[1]] = panel
        cursor += panel.shape[0] + gap
    return canvas
