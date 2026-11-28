from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .font import Face, FontBook
from .layout import LayoutGlyph, LayoutResult
from .marks import mark_geometry


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def image_png_bytes(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=False, compress_level=9)
    return buffer.getvalue()


@dataclass
class RenderedGlyph:
    layout_glyph: LayoutGlyph
    draw_x: int
    draw_y: int
    mask_size: tuple[int, int]
    mask_sha256: str
    atlas_bbox: tuple[int, int, int, int]

    def to_dict(self) -> dict[str, Any]:
        data = self.layout_glyph.to_dict()
        data.update(
            {
                "draw_x": self.draw_x,
                "draw_y": self.draw_y,
                "bitmap_size": list(self.mask_size),
                "bitmap_sha256": self.mask_sha256,
                "atlas_bbox": list(self.atlas_bbox),
            }
        )
        return data


@dataclass
class RenderResult:
    subtitle_id: str
    image_path: str | None
    image_sha256: str
    pixel_sha256: str
    image_size: tuple[int, int]
    content_bbox: tuple[int, int, int, int] | None
    glyphs: list[RenderedGlyph]

    def to_dict(self) -> dict[str, Any]:
        return {
            "subtitle_id": self.subtitle_id,
            "image_path": self.image_path,
            "image_sha256": self.image_sha256,
            "pixel_sha256": self.pixel_sha256,
            "image_size": list(self.image_size),
            "content_bbox": list(self.content_bbox) if self.content_bbox else None,
            "glyphs": [glyph.to_dict() for glyph in self.glyphs],
        }


def _atlas_bbox(
    image_bbox: tuple[int, int, int, int] | None,
    content_bbox: tuple[int, int, int, int] | None,
) -> tuple[int, int, int, int]:
    if image_bbox is None:
        origin = content_bbox[:2] if content_bbox else (0, 0)
        return origin[0], origin[1], origin[0], origin[1]
    if content_bbox is None:
        return image_bbox
    return (
        image_bbox[0] - content_bbox[0],
        image_bbox[1] - content_bbox[1],
        image_bbox[2] - content_bbox[0],
        image_bbox[3] - content_bbox[1],
    )


def render_image(
    layout: LayoutResult,
    font_book: FontBook | None = None,
    draw_guides: bool = False,
) -> tuple[Image.Image, RenderResult]:
    book = font_book or FontBook()
    face: Face = book.face(layout.style)
    width, height = layout.canvas_size
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image, "RGBA")

    if draw_guides:
        safe_x, safe_y, safe_width, safe_height = layout.style.safe_area
        draw.rectangle(
            (safe_x, safe_y, safe_x + safe_width, safe_y + safe_height),
            outline=(0, 180, 255, 110),
            width=1,
        )
        for line in layout.lines:
            draw.line(
                (line.x_start, line.baseline_y, line.x_end, line.baseline_y),
                fill=(255, 180, 0, 80),
                width=1,
            )

    rendered: list[RenderedGlyph] = []
    # Base glyphs are drawn before combining marks so a mark is never hidden by
    # its base when both occupy the same cell.
    ordered_glyphs = sorted(
        layout.glyphs,
        key=lambda glyph: (glyph.form == "transparent", glyph.line_number, glyph.visual_position),
    )
    for glyph in ordered_glyphs:
        draw_x = round(glyph.x)
        draw_y = glyph.baseline_y
        if glyph.form == "format":
            draw_y = glyph.baseline_y
        elif glyph.form == "transparent" and not glyph.missing and glyph.char in glyph.render_char:
            geometry = mark_geometry(glyph.char, layout.style.font_size)
            top_y = draw_y + geometry.top_offset
            colored = Image.new("RGBA", geometry.mask.size, layout.style.text_color)
            colored.putalpha(
                geometry.mask.point(
                    lambda value: layout.style.text_color[3] if value else 0
                )
            )
            # Build the outline first so the mark remains legible over footage.
            outline = geometry.mask.filter(
                ImageFilter.MaxFilter(max(3, layout.style.outline_width * 2 + 1))
            )
            outline_layer = Image.new("RGBA", geometry.mask.size, layout.style.outline_color)
            outline_layer.putalpha(
                outline.point(
                    lambda value: layout.style.outline_color[3] if value else 0
                )
            )
            image.alpha_composite(outline_layer, (draw_x, top_y))
            image.alpha_composite(colored, (draw_x, top_y))
            draw_y = top_y
        elif not glyph.char.isspace() and glyph.render_char.strip():
            draw.text(
                (draw_x, draw_y),
                glyph.render_char,
                font=face.font,
                fill=layout.style.text_color,
                anchor="ls",
                stroke_width=layout.style.outline_width,
                stroke_fill=layout.style.outline_color,
            )
        if glyph.form == "format":
            mask = Image.new("L", (0, 0), 0)
        elif glyph.form == "transparent" and not glyph.missing:
            geometry = mark_geometry(glyph.char, layout.style.font_size)
            mask = geometry.mask
        else:
            mask = face.font.getmask(glyph.render_char, mode="L")
        mask_bytes = mask.tobytes() if isinstance(mask, Image.Image) else bytes(mask)
        rendered.append(
            RenderedGlyph(
                layout_glyph=glyph,
                draw_x=draw_x,
                draw_y=draw_y,
                mask_size=mask.size,
                mask_sha256=_sha256(mask_bytes),
                atlas_bbox=(0, 0, 0, 0),
            )
        )

    content_bbox = image.getbbox()
    for glyph in rendered:
        glyph.atlas_bbox = _atlas_bbox(glyph.layout_glyph.ink_bbox, content_bbox)

    result = RenderResult(
        subtitle_id=layout.subtitle_id,
        image_path=None,
        image_sha256="",
        pixel_sha256=_sha256(
            np.asarray(image.convert("RGBA"), dtype=np.uint8).tobytes()
        ),
        image_size=(width, height),
        content_bbox=content_bbox,
        glyphs=rendered,
    )
    return image, result


def render_layout(
    layout: LayoutResult,
    output_path: str | Path | None = None,
    font_book: FontBook | None = None,
    draw_guides: bool = False,
) -> RenderResult:
    image, result = render_image(layout, font_book=font_book, draw_guides=draw_guides)
    png_bytes = image_png_bytes(image)
    result.image_sha256 = _sha256(png_bytes)
    if output_path is not None:
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(png_bytes)
        result.image_path = str(path)
    return result


def render_overlay(
    layout: LayoutResult,
    output_path: str | Path,
    font_book: FontBook | None = None,
) -> RenderResult:
    return render_layout(layout, output_path, font_book=font_book, draw_guides=False)
