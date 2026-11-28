from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from PIL import Image, ImageDraw


@dataclass(frozen=True)
class MarkGeometry:
    width: int
    height: int
    top_offset: int
    mask: Image.Image

    def mask_bbox(self) -> tuple[int, int, int, int] | None:
        return self.mask.getbbox()


_ABOVE = {
    "\u064b",
    "\u064c",
    "\u064e",
    "\u064f",
    "\u0651",
    "\u0652",
    "\u0653",
    "\u0654",
    "\u0655",
    "\u0656",
    "\u0657",
    "\u0658",
    "\u0670",
    "\u05b0",
    "\u05b2",
    "\u05b3",
    "\u05b6",
    "\u05b7",
    "\u05b8",
    "\u05b9",
    "\u05bc",
    "\u05c1",
    "\u05c2",
}

_BELOW = {
    "\u064d",
    "\u0650",
    "\u065a",
    "\u065b",
    "\u065c",
    "\u065d",
    "\u065e",
    "\u065f",
    "\u05b1",
    "\u05b4",
    "\u05b5",
    "\u05bb",
}


@lru_cache(maxsize=1024)
def mark_geometry(character: str, font_size: int) -> MarkGeometry:
    width = max(6, int(round(font_size * 0.34)))
    height = max(7, int(round(font_size * 0.34)))
    if character in _BELOW:
        top_offset = max(1, int(round(font_size * 0.02)))
    else:
        top_offset = -int(round(font_size * 0.55))
    image = Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(image)
    stroke = max(1, int(round(font_size * 0.055)))
    center_x = width // 2
    center_y = height // 2

    if character in {"\u064e", "\u0650", "\u064b", "\u064d"}:
        direction = 1 if character in {"\u064e", "\u064b"} else -1
        offset = 0 if character in {"\u064e", "\u0650"} else max(2, width // 5)
        for shift in ((0,) if offset == 0 else (-offset, offset)):
            draw.line(
                (
                    center_x + shift - width // 6,
                    center_y + direction * height // 5,
                    center_x + shift + width // 6,
                    center_y - direction * height // 5,
                ),
                fill=255,
                width=stroke,
            )
    elif character in {"\u064f", "\u064c"}:
        radius = max(2, width // 5)
        if character == "\u064c":
            draw.arc(
                (center_x - radius * 2, center_y - radius, center_x, center_y + radius),
                300,
                60,
                fill=255,
                width=stroke,
            )
            draw.arc(
                (center_x, center_y - radius, center_x + radius * 2, center_y + radius),
                120,
                240,
                fill=255,
                width=stroke,
            )
        else:
            draw.arc(
                (center_x - radius, center_y - radius * 2, center_x + radius, center_y),
                180,
                20,
                fill=255,
                width=stroke,
            )
    elif character == "\u0651":
        for shift in (-width // 5, width // 5):
            draw.line(
                (
                    center_x + shift - width // 5,
                    center_y + height // 5,
                    center_x + shift,
                    center_y - height // 5,
                ),
                fill=255,
                width=stroke,
            )
            draw.line(
                (
                    center_x + shift,
                    center_y - height // 5,
                    center_x + shift + width // 5,
                    center_y + height // 5,
                ),
                fill=255,
                width=stroke,
            )
    elif character == "\u0652":
        radius = max(2, width // 4)
        draw.ellipse(
            (center_x - radius, center_y - radius, center_x + radius, center_y + radius),
            outline=255,
            width=stroke,
        )
    elif character == "\u0670":
        draw.line(
            (center_x, center_y + height // 2, center_x, center_y - height // 2),
            fill=255,
            width=stroke,
        )
    elif character in {"\u05b0", "\u05b5", "\u05bb"}:
        count = 3 if character == "\u05bb" else 2
        for position in range(count):
            x = center_x + (position - (count - 1) / 2) * max(3, width // 3)
            draw.ellipse((x - stroke, center_y - stroke, x + stroke, center_y + stroke), fill=255)
    elif character == "\u05b4":
        draw.ellipse(
            (center_x - stroke, center_y - stroke, center_x + stroke, center_y + stroke),
            fill=255,
        )
    elif character in {"\u05b7", "\u05b8"}:
        draw.line(
            (
                center_x - width // 3,
                center_y,
                center_x + width // 3,
                center_y,
            ),
            fill=255,
            width=stroke,
        )
        if character == "\u05b8":
            draw.line(
                (
                    center_x - width // 3,
                    center_y,
                    center_x - width // 3,
                    center_y - height // 3,
                ),
                fill=255,
                width=stroke,
            )
    elif character in {"\u05b9", "\u05bc"}:
        draw.ellipse(
            (center_x - stroke, center_y - stroke, center_x + stroke, center_y + stroke),
            fill=255,
        )
    elif character in {"\u05c1", "\u05c2"}:
        x = center_x + (width // 5 if character == "\u05c1" else -width // 5)
        draw.ellipse((x - stroke, center_y - stroke, x + stroke, center_y + stroke), fill=255)
    else:
        radius = max(2, width // 5)
        draw.ellipse(
            (center_x - radius, center_y - radius, center_x + radius, center_y + radius),
            fill=255,
        )
    return MarkGeometry(width=width, height=height, top_offset=top_offset, mask=image)
