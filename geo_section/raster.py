"""Tiny RGB raster and PNG encoder using only the Python standard library."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path
from typing import Iterable, Sequence

Color = tuple[int, int, int]
Point = tuple[float, float]

_FONT_5X7: dict[str, tuple[str, ...]] = {
    " ": ("     ", "     ", "     ", "     ", "     ", "     ", "     "),
    "A": ("01110", "10001", "10001", "11111", "10001", "10001", "10001"),
    "B": ("11110", "10001", "10001", "11110", "10001", "10001", "11110"),
    "C": ("01110", "10001", "10000", "10000", "10000", "10001", "01110"),
    "D": ("11110", "10001", "10001", "10001", "10001", "10001", "11110"),
    "E": ("11111", "10000", "10000", "11110", "10000", "10000", "11111"),
    "F": ("11111", "10000", "10000", "11110", "10000", "10000", "10000"),
    "G": ("01110", "10001", "10000", "10111", "10001", "10001", "01110"),
    "H": ("10001", "10001", "10001", "11111", "10001", "10001", "10001"),
    "I": ("11111", "00100", "00100", "00100", "00100", "00100", "11111"),
    "J": ("00111", "00010", "00010", "00010", "00010", "10010", "01100"),
    "K": ("10001", "10010", "10100", "11000", "10100", "10010", "10001"),
    "L": ("10000", "10000", "10000", "10000", "10000", "10000", "11111"),
    "M": ("10001", "11011", "10101", "10101", "10001", "10001", "10001"),
    "N": ("10001", "11001", "10101", "10011", "10001", "10001", "10001"),
    "O": ("01110", "10001", "10001", "10001", "10001", "10001", "01110"),
    "P": ("11110", "10001", "10001", "11110", "10000", "10000", "10000"),
    "Q": ("01110", "10001", "10001", "10001", "10101", "10010", "01101"),
    "R": ("11110", "10001", "10001", "11110", "10100", "10010", "10001"),
    "S": ("01111", "10000", "10000", "01110", "00001", "00001", "11110"),
    "T": ("11111", "00100", "00100", "00100", "00100", "00100", "00100"),
    "U": ("10001", "10001", "10001", "10001", "10001", "10001", "01110"),
    "V": ("10001", "10001", "10001", "10001", "10001", "01010", "00100"),
    "W": ("10001", "10001", "10001", "10101", "10101", "11011", "10001"),
    "X": ("10001", "10001", "01010", "00100", "01010", "10001", "10001"),
    "Y": ("10001", "10001", "01010", "00100", "00100", "00100", "00100"),
    "Z": ("11111", "00001", "00010", "00100", "01000", "10000", "11111"),
    "0": ("01110", "10001", "10011", "10101", "11001", "10001", "01110"),
    "1": ("00100", "01100", "00100", "00100", "00100", "00100", "01110"),
    "2": ("01110", "10001", "00001", "00010", "00100", "01000", "11111"),
    "3": ("11110", "00001", "00001", "01110", "00001", "00001", "11110"),
    "4": ("00010", "00110", "01010", "10010", "11111", "00010", "00010"),
    "5": ("11111", "10000", "11110", "00001", "00001", "10001", "01110"),
    "6": ("01110", "10000", "10000", "11110", "10001", "10001", "01110"),
    "7": ("11111", "00001", "00010", "00100", "01000", "01000", "01000"),
    "8": ("01110", "10001", "10001", "01110", "10001", "10001", "01110"),
    "9": ("01110", "10001", "10001", "01111", "00001", "00001", "01110"),
    "-": ("00000", "00000", "00000", "11111", "00000", "00000", "00000"),
    ".": ("00000", "00000", "00000", "00000", "00000", "00110", "00110"),
    ":": ("00000", "00110", "00110", "00000", "00110", "00110", "00000"),
    "/": ("00001", "00010", "00010", "00100", "01000", "01000", "10000"),
    "(": ("00010", "00100", "01000", "01000", "01000", "00100", "00010"),
    ")": ("01000", "00100", "00010", "00010", "00010", "00100", "01000"),
    "[": ("01110", "01000", "01000", "01000", "01000", "01000", "01110"),
    "]": ("01110", "00010", "00010", "00010", "00010", "00010", "01110"),
    "_": ("00000", "00000", "00000", "00000", "00000", "00000", "11111"),
    "=": ("00000", "00000", "11111", "00000", "11111", "00000", "00000"),
    "+": ("00000", "00100", "00100", "11111", "00100", "00100", "00000"),
    "|": ("00100", "00100", "00100", "00100", "00100", "00100", "00100"),
    "*": ("00000", "10101", "01110", "11111", "01110", "10101", "00000"),
}


class Canvas:
    def __init__(self, width: int, height: int, background: Color = (255, 255, 255)):
        self.width = int(width)
        self.height = int(height)
        self.background = tuple(int(value) for value in background[:3])
        self.pixels = bytearray(self.background * (self.width * self.height))

    def _set(self, x: int, y: int, color: Color) -> None:
        if 0 <= x < self.width and 0 <= y < self.height:
            offset = (y * self.width + x) * 3
            self.pixels[offset : offset + 3] = bytes(tuple(max(0, min(255, int(v))) for v in color[:3]))

    def line(self, x0: int, y0: int, x1: int, y1: int, color: Color, width: int = 1) -> None:
        x0, y0, x1, y1 = int(x0), int(y0), int(x1), int(y1)
        dx = abs(x1 - x0)
        sx = 1 if x0 < x1 else -1
        dy = -abs(y1 - y0)
        sy = 1 if y0 < y1 else -1
        error = dx + dy
        radius = max(0, int(width) - 1)
        while True:
            for oy in range(-radius, radius + 1):
                for ox in range(-radius, radius + 1):
                    self._set(x0 + ox, y0 + oy, color)
            if x0 == x1 and y0 == y1:
                break
            e2 = 2 * error
            if e2 >= dy:
                error += dy
                x0 += sx
            if e2 <= dx:
                error += dx
                y0 += sy

    def rect(self, x0: float, y0: float, x1: float, y1: float, color: Color, fill: bool = True, width: int = 1) -> None:
        left, right = sorted((int(round(x0)), int(round(x1))))
        top, bottom = sorted((int(round(y0)), int(round(y1))))
        if fill:
            for y in range(max(0, top), min(self.height - 1, bottom) + 1):
                for x in range(max(0, left), min(self.width - 1, right) + 1):
                    self._set(x, y, color)
        else:
            self.line(left, top, right, top, color, width)
            self.line(right, top, right, bottom, color, width)
            self.line(right, bottom, left, bottom, color, width)
            self.line(left, bottom, left, top, color, width)

    def polygon(self, vertices: Sequence[Sequence[float]], color: Color, outline: Color | None = None, width: int = 1) -> None:
        points = [(float(point[0]), float(point[1])) for point in vertices]
        if len(points) < 3:
            return
        min_y = max(0, int(min(point[1] for point in points)))
        max_y = min(self.height - 1, int(max(point[1] for point in points)) + 1)
        for y in range(min_y, max_y + 1):
            scan_y = y + 0.5
            intersections: list[float] = []
            count = len(points)
            for index in range(count):
                x1, y1 = points[index]
                x2, y2 = points[(index + 1) % count]
                if (y1 > scan_y) != (y2 > scan_y):
                    intersections.append((x2 - x1) * (scan_y - y1) / (y2 - y1) + x1)
            intersections.sort()
            for index in range(0, len(intersections) - 1, 2):
                left = max(0, int(math_ceil(intersections[index])))
                right = min(self.width - 1, int(intersections[index + 1]))
                for x in range(left, right + 1):
                    self._set(x, y, color)
        if outline is not None:
            for index in range(len(points)):
                x1, y1 = points[index]
                x2, y2 = points[(index + 1) % len(points)]
                self.line(int(x1), int(y1), int(x2), int(y2), outline, width)

    def marker(self, x: float, y: float, color: Color, radius: int = 6) -> None:
        cx, cy = int(round(x)), int(round(y))
        self.line(cx - radius, cy - radius, cx + radius, cy + radius, color, 2)
        self.line(cx - radius, cy + radius, cx + radius, cy - radius, color, 2)

    def text(self, x: int, y: int, value: str, color: Color, scale: int = 1) -> None:
        cursor = int(x)
        scale = max(1, int(scale))
        for character in str(value).upper():
            glyph = _FONT_5X7.get(character, _FONT_5X7["?"] if "?" in _FONT_5X7 else _FONT_5X7[" "])
            for row, bits in enumerate(glyph):
                for column, bit in enumerate(bits):
                    if bit == "1":
                        for sy in range(scale):
                            for sx in range(scale):
                                self._set(cursor + column * scale + sx, int(y) + row * scale + sy, color)
            cursor += 6 * scale

    def write_png(self, path: str | Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        raw = bytearray()
        stride = self.width * 3
        for row in range(self.height):
            raw.append(0)
            raw.extend(self.pixels[row * stride : (row + 1) * stride])
        signature = b"\x89PNG\r\n\x1a\n"

        def chunk(kind: bytes, payload: bytes) -> bytes:
            return (
                struct.pack(">I", len(payload))
                + kind
                + payload
                + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)
            )

        ihdr = struct.pack(">IIBBBBB", self.width, self.height, 8, 2, 0, 0, 0)
        data = signature + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b"")
        path.write_bytes(data)


def math_ceil(value: float) -> int:
    integer = int(value)
    return integer if value <= integer else integer + 1


def color_tuple(value: Iterable[int]) -> Color:
    channels = list(value)
    return (int(channels[0]), int(channels[1]), int(channels[2]))


__all__ = ["Canvas", "Color", "color_tuple"]

