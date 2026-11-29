"""Deterministic synthetic glyph geometry for multilingual subtitle strings.

The renderer must stay reproducible on a bare Linux/WSL box, so it cannot
depend on installed system fonts.  Latin/digit characters use a fixed 5x7
bitmap font; any other code point derives its bitmap purely from a hash of
the code point, so the same string always rasterizes to the same paths while
non-Latin scripts (Cyrillic, Arabic, CJK ...) get script-appropriate widths.
"""

from __future__ import annotations

import numpy as np

from .model import PathElement, TextSpec, Contour, Segment
from . import rand

FONT_W = 5
FONT_H = 7

_GLYPHS: dict[str, tuple[int, ...]] = {
    " ": (0, 0, 0, 0, 0, 0, 0),
    "A": (0x0E, 0x11, 0x11, 0x1F, 0x11, 0x11, 0x11),
    "B": (0x1E, 0x11, 0x11, 0x1E, 0x11, 0x11, 0x1E),
    "C": (0x0E, 0x11, 0x10, 0x10, 0x10, 0x11, 0x0E),
    "D": (0x1C, 0x12, 0x11, 0x11, 0x11, 0x12, 0x1C),
    "E": (0x1F, 0x10, 0x10, 0x1E, 0x10, 0x10, 0x1F),
    "F": (0x1F, 0x10, 0x10, 0x1E, 0x10, 0x10, 0x10),
    "G": (0x0E, 0x11, 0x10, 0x17, 0x11, 0x11, 0x0F),
    "H": (0x11, 0x11, 0x11, 0x1F, 0x11, 0x11, 0x11),
    "I": (0x0E, 0x04, 0x04, 0x04, 0x04, 0x04, 0x0E),
    "J": (0x07, 0x02, 0x02, 0x02, 0x02, 0x12, 0x0C),
    "K": (0x11, 0x12, 0x14, 0x18, 0x14, 0x12, 0x11),
    "L": (0x10, 0x10, 0x10, 0x10, 0x10, 0x10, 0x1F),
    "M": (0x11, 0x1B, 0x15, 0x15, 0x11, 0x11, 0x11),
    "N": (0x11, 0x19, 0x15, 0x13, 0x11, 0x11, 0x11),
    "O": (0x0E, 0x11, 0x11, 0x11, 0x11, 0x11, 0x0E),
    "P": (0x1E, 0x11, 0x11, 0x1E, 0x10, 0x10, 0x10),
    "Q": (0x0E, 0x11, 0x11, 0x11, 0x15, 0x12, 0x0D),
    "R": (0x1E, 0x11, 0x11, 0x1E, 0x14, 0x12, 0x11),
    "S": (0x0F, 0x10, 0x10, 0x0E, 0x01, 0x01, 0x1E),
    "T": (0x1F, 0x04, 0x04, 0x04, 0x04, 0x04, 0x04),
    "U": (0x11, 0x11, 0x11, 0x11, 0x11, 0x11, 0x0E),
    "V": (0x11, 0x11, 0x11, 0x11, 0x11, 0x0A, 0x04),
    "W": (0x11, 0x11, 0x11, 0x15, 0x15, 0x1B, 0x11),
    "X": (0x11, 0x11, 0x0A, 0x04, 0x0A, 0x11, 0x11),
    "Y": (0x11, 0x11, 0x0A, 0x04, 0x04, 0x04, 0x04),
    "Z": (0x1F, 0x01, 0x02, 0x04, 0x08, 0x10, 0x1F),
    "0": (0x0E, 0x11, 0x13, 0x15, 0x19, 0x11, 0x0E),
    "1": (0x04, 0x0C, 0x04, 0x04, 0x04, 0x04, 0x0E),
    "2": (0x0E, 0x11, 0x01, 0x02, 0x04, 0x08, 0x1F),
    "3": (0x1F, 0x02, 0x04, 0x02, 0x01, 0x11, 0x0E),
    "4": (0x02, 0x06, 0x0A, 0x12, 0x1F, 0x02, 0x02),
    "5": (0x1F, 0x10, 0x1E, 0x01, 0x01, 0x11, 0x0E),
    "6": (0x06, 0x08, 0x10, 0x1E, 0x11, 0x11, 0x0E),
    "7": (0x1F, 0x01, 0x02, 0x04, 0x08, 0x08, 0x08),
    "8": (0x0E, 0x11, 0x11, 0x0E, 0x11, 0x11, 0x0E),
    "9": (0x0E, 0x11, 0x11, 0x0F, 0x01, 0x02, 0x0C),
    ".": (0x00, 0x00, 0x00, 0x00, 0x00, 0x0C, 0x0C),
    ",": (0x00, 0x00, 0x00, 0x00, 0x0C, 0x04, 0x08),
    "-": (0x00, 0x00, 0x00, 0x1F, 0x00, 0x00, 0x00),
    ":": (0x00, 0x0C, 0x0C, 0x00, 0x0C, 0x0C, 0x00),
    "!": (0x04, 0x04, 0x04, 0x04, 0x04, 0x00, 0x04),
    "?": (0x0E, 0x11, 0x01, 0x02, 0x04, 0x00, 0x04),
    "/": (0x01, 0x02, 0x02, 0x04, 0x08, 0x08, 0x10),
    "(": (0x02, 0x04, 0x08, 0x08, 0x08, 0x04, 0x02),
    ")": (0x08, 0x04, 0x02, 0x02, 0x02, 0x04, 0x08),
}


def _fallback_bitmap(char: str) -> tuple[int, ...]:
    key = np.uint64(ord(char) * 0x9E3779B1)
    bits = rand.splitmix64(key)
    rows: list[int] = []
    value = int(bits)
    for row in range(FONT_H):
        pattern = (value >> (row * FONT_W)) & 0x1F
        # Guarantee an inked core so no language renders as blank.
        if row in (2, 3, 4):
            pattern |= 0x07
        rows.append(pattern)
    return tuple(rows)


def glyph_bitmap(char: str) -> tuple[int, ...]:
    upper = char.upper()
    if upper in _GLYPHS:
        return _GLYPHS[upper]
    return _fallback_bitmap(char)


def script_cells(char: str) -> int:
    code = ord(char)
    if code < 0x80:
        return 1
    if 0x3040 <= code <= 0x30FF or 0x4E00 <= code <= 0x9FFF \
            or 0xAC00 <= code <= 0xD7AF:
        return 2
    if 0x0600 <= code <= 0x06FF or 0xFB50 <= code <= 0xFEFF:
        return 1
    return 1


def _rect_contour(x: float, y: float, w: float, h: float) -> Contour:
    return Contour(
        role="outer",
        orientation_hint="cw",
        segments=(
            Segment(type="M", to=(x, y)),
            Segment(type="L", to=(x + w, y)),
            Segment(type="L", to=(x + w, y + h)),
            Segment(type="L", to=(x, y + h)),
            Segment(type="Z", to=(x, y)),
        ),
    )


def text_to_element(spec: TextSpec) -> PathElement:
    """Convert a text spec to a closed-path element made of ink rectangles."""
    scale = spec.font_size / FONT_H
    cell = scale * 0.8
    advance = scale
    cursor_x = float(spec.origin[0])
    baseline_y = float(spec.origin[1])
    contours: list[Contour] = []
    for char in spec.text:
        if char == " ":
            cursor_x += advance
            continue
        bitmap = glyph_bitmap(char)
        width_cells = script_cells(char)
        for row, pattern in enumerate(bitmap):
            for col in range(FONT_W):
                if pattern & (1 << (FONT_W - 1 - col)):
                    x = cursor_x + col * cell
                    y = baseline_y + row * cell
                    contours.append(
                        _rect_contour(x, y, cell * width_cells, cell)
                    )
        cursor_x += advance * (FONT_W * 0.85) * width_cells + scale * 0.25
    return PathElement(
        id=f"text::{spec.id}",
        kind="text",
        z=1000,
        fill=spec.color,
        fill_rule="nonzero",
        contours=tuple(contours),
    )


def text_extent(spec: TextSpec) -> float:
    """Horizontal advance width of a single-line subtitle."""
    scale = spec.font_size / FONT_H
    width = 0.0
    for char in spec.text:
        if char == " ":
            width += scale
            continue
        width += scale * (FONT_W * 0.85) * script_cells(char) + scale * 0.25
    return width


def glyph_cells(spec: TextSpec):
    """Yield ``(char, x_start, x_end, y_top, y_bottom)`` per inked glyph.

    Coordinates mirror :func:`text_to_element` so contrast sampling lines up
    with the rasterized glyph coverage.
    """
    scale = spec.font_size / FONT_H
    cell = scale * 0.8
    advance = scale
    cursor_x = float(spec.origin[0])
    baseline_y = float(spec.origin[1])
    for char in spec.text:
        start = cursor_x
        width_cells = script_cells(char)
        if char != " ":
            end = cursor_x + FONT_W * cell * width_cells
            yield char, start, end, baseline_y, baseline_y + FONT_H * cell
        cursor_x += advance * (FONT_W * 0.85) * width_cells + scale * 0.25
