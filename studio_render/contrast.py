"""Local luminance contrast and multilingual readability (requirement 3).

Contrast is the WCAG 2.x relative-luminance ratio measured between each
glyph's foreground color and the background beneath its ink cells.  Glyphs
that extend past the safe area are evaluated against real frame pixels, so a
long subtitle tail outside the safe area still participates in the verdict.
"""

from __future__ import annotations

import numpy as np

from .model import Project, TextSpec
from . import text as text_mod

# Rows of the 5x7 bitmap font treated as the readable "x-height" core.
CORE_ROW_START = 2
CORE_ROW_END = 5


def readable_threshold(font_size: int) -> float:
    """WCAG-style minimum ratio: large type 3:1, small type 4.5:1."""
    return 3.0 if font_size >= 18 else 4.5


def contrast_grade(ratio: float) -> str:
    if ratio >= 7.0:
        return "AAA"
    if ratio >= 4.5:
        return "AA"
    if ratio >= 3.0:
        return "AA_large"
    return "fail"


def _srgb_to_linear(channel: np.ndarray) -> np.ndarray:
    normalized = channel.astype(np.float64) / 255.0
    return np.where(normalized <= 0.04045,
                    normalized / 12.92,
                    ((normalized + 0.055) / 1.055) ** 2.4)


def relative_luminance(rgb: np.ndarray) -> np.ndarray:
    linear = _srgb_to_linear(rgb)
    return 0.2126 * linear[..., 0] + 0.7152 * linear[..., 1] \
        + 0.0722 * linear[..., 2]


def contrast_ratio(fg_rgb: np.ndarray, bg_rgb: np.ndarray) -> np.ndarray:
    lum_fg = relative_luminance(fg_rgb)
    lum_bg = relative_luminance(bg_rgb)
    lighter = np.maximum(lum_fg, lum_bg)
    darker = np.minimum(lum_fg, lum_bg)
    return (lighter + 0.05) / (darker + 0.05)


def _mean_background(frame: np.ndarray, x0: int, y0: int,
                     x1: int, y1: int,
                     ink_mask: np.ndarray | None = None) -> np.ndarray:
    h, w = frame.shape[:2]
    cx0 = max(0, min(w - 1, int(np.floor(x0))))
    cx1 = max(cx0 + 1, min(w, int(np.ceil(x1))))
    cy0 = max(0, min(h - 1, int(np.floor(y0))))
    cy1 = max(cy0 + 1, min(h, int(np.ceil(y1))))
    region = frame[cy0:cy1, cx0:cx1, :3]
    if ink_mask is not None:
        mask = ink_mask[cy0:cy1, cx0:cx1] < 0.5
        region = region[mask]
    if region.size == 0:
        return np.zeros(3, dtype=np.float64)
    return region.reshape(-1, 3).mean(axis=0)


def analyze_text(spec: TextSpec, composite_frame: np.ndarray,
                 safe_area: tuple[int, int, int, int]) -> dict:
    sx0, sy0, sx1, sy1 = safe_area
    threshold = readable_threshold(spec.font_size)
    height, width = composite_frame.shape[:2]
    scale = spec.font_size / text_mod.FONT_H
    failures = []
    ratios = []
    outside_entries = 0
    full_ink = text_mod.text_to_element(spec)
    from .raster import rasterize_element
    ink_coverage, _ = rasterize_element(
        full_ink, width, height, (0, 0, width, height)
    )

    for index, (char, x_start, x_end, y_top, y_bottom) in enumerate(
        text_mod.glyph_cells(spec)
    ):
        core_y0 = y_top + CORE_ROW_START * scale * 0.8
        core_y1 = y_top + CORE_ROW_END * scale * 0.8
        # Exclude the glyph's own ink cells so the measured backdrop is what
        # the text is painted over (bar/card/texture), not the foreground.
        bg = _mean_background(composite_frame, x_start, core_y0,
                              x_end, core_y1, ink_coverage)
        fg = np.asarray(spec.color[:3], dtype=np.float64)
        ratio = float(contrast_ratio(fg, bg))
        ratios.append(ratio)
        outside = x_end > sx1 or x_start < sx0 or core_y1 > sy1 \
            or core_y0 < sy0
        if outside:
            outside_entries += 1
        if ratio < threshold:
            failures.append({
                "glyph_index": index,
                "character": char,
                "position": {
                    "x": round(float(x_start), 3),
                    "y": round(float(core_y0), 3),
                    "outside_safe_area": bool(outside),
                },
                "contrast_ratio": round(ratio, 4),
                "required_ratio": threshold,
            })

    average = float(np.mean(ratios)) if ratios else 0.0
    minimum = float(np.min(ratios)) if ratios else 0.0
    grade = contrast_grade(minimum)
    return {
        "text_id": spec.id,
        "lang": spec.lang,
        "text": spec.text,
        "font_size": spec.font_size,
        "threshold_ratio": threshold,
        "min_contrast_ratio": round(minimum, 4),
        "avg_contrast_ratio": round(average, 4),
        "grade": grade,
        "readable": minimum >= threshold,
        "glyphs_outside_safe_area": outside_entries,
        "failures": failures,
    }


def analyze_project(project: Project, composite_frame: np.ndarray) -> list[dict]:
    return [analyze_text(spec, composite_frame, project.frame.safe_area)
            for spec in project.texts]
