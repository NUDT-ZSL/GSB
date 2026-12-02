"""Output writers and annotated heatmap/partition rendering."""

from __future__ import annotations

import csv
import json
import math
from pathlib import Path
from typing import Any, Iterable

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .config import CLASS_COLORS, CLASS_NAMES, METRIC_SCALES, SCALE_WEIGHTS
from .validation import Dataset, mileage_label


_FONT_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    try:
        return ImageFont.truetype(_FONT_PATH, size)
    except Exception:
        return ImageFont.load_default()


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
                    encoding="utf-8")


def _csv_value(value: Any) -> Any:
    if isinstance(value, (list, dict, tuple)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if isinstance(value, float):
        return f"{value:.10g}"
    return value


def write_csv(path: Path, rows: Iterable[dict[str, Any]], fields: list[str] | None = None) -> None:
    rows = list(rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    if fields is None:
        fields = list(rows[0].keys()) if rows else []
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({f: _csv_value(row.get(f, "")) for f in fields})


def _quality_rgb(q: np.ndarray) -> np.ndarray:
    q = np.clip(np.asarray(q, dtype=np.float64), 0.0, 1.0)
    stops = np.array([
        [188, 26, 26],    # poor
        [244, 132, 36],
        [250, 214, 43],
        [98, 190, 109],
        [26, 138, 79],    # good
    ], dtype=np.float64)
    pos = q * (len(stops) - 1)
    idx = np.clip(np.floor(pos).astype(int), 0, len(stops) - 2)
    frac = pos - idx
    rgb = stops[idx] * (1.0 - frac[..., None]) + stops[idx + 1] * frac[..., None]
    return np.clip(np.rint(rgb), 0, 255).astype(np.uint8)


def _mil_to_col(dataset: Dataset, mileage: float) -> float:
    return float(dataset.calibration["slope_px_per_m"] * mileage
                 + dataset.calibration["intercept_px"])


def _draw_ruler(draw: ImageDraw.ImageDraw, dataset: Dataset, left: int, top: int,
                width: int, height: int) -> None:
    origin = float(dataset.calibration["origin_mileage_m"])
    max_m = origin + width / float(dataset.calibration["slope_px_per_m"])
    first = int(math.ceil(origin / 10.0) * 10.0)
    for mileage in range(first, int(math.floor(max_m)) + 1, 10):
        col = _mil_to_col(dataset, float(mileage)) - _mil_to_col(dataset, origin)
        x = int(round(left + col))
        if x < left or x > left + width:
            continue
        major = mileage % 50 == 0
        tick = 13 if major else 7
        color = (238, 238, 238) if major else (172, 172, 172)
        draw.line([(x, top + height - tick), (x, top + height)], fill=color, width=1)
        if major:
            label = mileage_label(float(mileage))
            tw = draw.textlength(label, font=_font(11))
            draw.text((x - tw / 2, top + 1), label, fill=(245, 245, 245), font=_font(11))
    draw.line([(left, top + height - 1), (left + width, top + height - 1)],
              fill=(220, 220, 220), width=1)


def _legend(draw: ImageDraw.ImageDraw, x: int, y: int, width: int) -> None:
    draw.text((x, y), "quality:", fill=(232, 232, 232), font=_font(11))
    lx = x + 58
    for i in range(24):
        q = i / 23.0
        c = tuple(int(v) for v in _quality_rgb(np.full((1, 1), q))[0, 0])
        draw.rectangle([(lx + i * 8, y + 1), (lx + i * 8 + 7, y + 12)], fill=c)
    draw.text((lx + 200, y), "poor -> good", fill=(232, 232, 232), font=_font(11))
    sx = lx + 340
    for cls in ("blur", "misalignment", "brightness"):
        draw.rectangle([(sx, y + 1), (sx + 12, y + 12)], fill=CLASS_COLORS[cls])
        draw.text((sx + 17, y), cls, fill=(232, 232, 232), font=_font(10))
        sx += 108


def render_heatmap(dataset: Dataset, qmap: np.ndarray, title: str,
                   seam_x: list[int] | None = None) -> Image.Image:
    height, width = qmap.shape
    left_margin, right_margin = 84, 20
    top_title, ruler_h, bottom_legend = 25, 34, 28
    canvas = Image.new("RGB", (left_margin + width + right_margin,
                              top_title + ruler_h + height + bottom_legend),
                       (18, 21, 25))
    draw = ImageDraw.Draw(canvas)
    draw.text((12, 6), title, fill=(240, 240, 240), font=_font(15))
    draw.text((12, top_title + ruler_h + 8), "pixel row", fill=(190, 190, 190), font=_font(10))
    rgb = _quality_rgb(qmap)
    canvas.paste(Image.fromarray(rgb, mode="RGB"), (left_margin, top_title + ruler_h))
    _draw_ruler(draw, dataset, left_margin, top_title, width, ruler_h)
    _legend(draw, left_margin, top_title + ruler_h + height + 4, width)
    if seam_x:
        for x in seam_x:
            px = left_margin + int(x)
            draw.line([(px, top_title + ruler_h), (px, top_title + ruler_h + 7)],
                      fill=(255, 255, 255), width=2)
    return canvas


def render_multiscale_heatmaps(dataset: Dataset, per_scale: dict[str, np.ndarray],
                               combined: np.ndarray, scales: list[dict[str, Any]],
                               seam_x: list[int]) -> Image.Image:
    panels: list[Image.Image] = []
    for scale in scales:
        name = str(scale["name"])
        panels.append(render_heatmap(
            dataset, per_scale[name],
            f"{name.upper()} window={scale['window']}px stride={scale['stride']}px "
            f"({scale['granularity']})", seam_x))
    panels.append(render_heatmap(dataset, combined,
                                 "COMBINED quality (scale-weighted mean)", seam_x))
    width = max(p.width for p in panels)
    height = sum(p.height for p in panels)
    out = Image.new("RGB", (width, height), (18, 21, 25))
    y = 0
    for panel in panels:
        out.paste(panel, (0, y))
        y += panel.height
    return out


def save_mask(path: Path, labels: np.ndarray) -> None:
    rgb = np.zeros((*labels.shape, 3), dtype=np.uint8)
    for cls_id, cls_name in CLASS_NAMES.items():
        rgb[labels == cls_id] = CLASS_COLORS[cls_name]
    # Thin black boundaries make the four classes readable at full scale.
    from .classification import boundary_mask
    rgb[boundary_mask(labels)] = (8, 8, 8)
    Image.fromarray(rgb, mode="RGB").save(path, optimize=False)


def render_partition_overlay(dataset: Dataset, labels: np.ndarray,
                             seams: list[dict[str, Any]]) -> Image.Image:
    height, width = labels.shape
    pano = np.repeat(dataset.panorama[..., None], 3, axis=2).astype(np.float64)
    overlay = np.zeros_like(pano)
    for cls_id, cls_name in CLASS_NAMES.items():
        if cls_name == "clear":
            continue
        overlay[labels == cls_id] = CLASS_COLORS[cls_name]
    mask = labels != 0
    blended = pano.copy()
    blended[mask] = 0.38 * pano[mask] + 0.62 * overlay[mask]
    from .classification import boundary_mask
    blended[boundary_mask(labels)] = (20, 20, 20)

    left_margin, right_margin = 84, 20
    top_title, ruler_h, bottom_legend = 28, 34, 34
    canvas = Image.new("RGB", (left_margin + width + right_margin,
                              top_title + ruler_h + height + bottom_legend),
                       (18, 21, 25))
    canvas.paste(Image.fromarray(np.clip(blended, 0, 255).astype(np.uint8), mode="RGB"),
                 (left_margin, top_title + ruler_h))
    draw = ImageDraw.Draw(canvas)
    draw.text((12, 7), "PARTITION OVERLAY (clear grey; classes colored)", fill=(240, 240, 240),
              font=_font(15))
    _draw_ruler(draw, dataset, left_margin, top_title, width, ruler_h)
    for seam in seams:
        if seam.get("orientation", "vertical") != "vertical":
            continue
        x = left_margin + int(seam["x_column"])
        y0 = top_title + ruler_h + int(seam["y_start"])
        y1 = top_title + ruler_h + int(seam["y_end"])
        draw.line([(x, y0), (x, y1)], fill=(245, 245, 245), width=1)
    _legend(draw, left_margin, top_title + ruler_h + height + 7, width)
    return canvas


def flatten_grades(graded: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in graded:
        out.append({
            "seam_id": row["seam_id"],
            "segment_id": row["segment_id"],
            "x_column": row["x_column"],
            "y_start": row["y_start"],
            "y_end": row["y_end"],
            "mileage_label": row["mileage_label"],
            "mileage_m": row["mileage_m"],
            "grade": row["grade"],
            "priority_score": row["priority_score"],
            "displacement_px": row["displacement_px"],
            "subpixel_displacement_px": row["subpixel_displacement_px"],
            "displacement_confidence": row["displacement_confidence"],
            "brightness_delta_luma": row["brightness_delta_luma"],
            "brightness_confidence": row["brightness_confidence"],
            "hf_balance_ratio": row["hf_balance_ratio"],
            "cause": row["cause"],
            "primary_frame": row.get("primary_frame"),
            "secondary_frame": row.get("secondary_frame"),
            "reason_codes": row["reason_codes"],
            "reasons_zh": "；".join(row["reasons_zh"]),
            "criteria": row["criteria"],
        })
    return out


def scale_semantics() -> list[dict[str, Any]]:
    return [
        {
            "name": s["name"],
            "window_px": s["window"],
            "stride_px": s["stride"],
            "captures": s["granularity"],
            "weight": SCALE_WEIGHTS.get(str(s["name"]), 1.0),
        }
        for s in METRIC_SCALES
    ]
