from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .config import FIXED_SEED
from .geometry import polygon_centroid, rect_polygon
from .mapping import build_analytic_baseline, find_fold, fold_frame_for_panel


@dataclass
class GeneratedSample:
    spec: dict[str, Any]
    pattern: np.ndarray


def load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    ]
    for candidate in candidates:
        if Path(candidate).exists():
            try:
                return ImageFont.truetype(candidate, size)
            except Exception:
                pass
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _cross_fold_case(seed: int) -> dict[str, Any]:
    width, height = 520, 320
    panels = [
        {"id": "P_LEFT", "role": "left_face",
         "polygon": rect_polygon(0, 0, 260, 320),
         "target_width": 240, "target_height": 300,
         "reference_fold_id": "F_CROSS"},
        {"id": "P_RIGHT", "role": "right_face",
         "polygon": rect_polygon(260, 0, 520, 320),
         "target_width": 240, "target_height": 300,
         "reference_fold_id": "F_CROSS"},
    ]
    folds = [
        {"id": "F_CROSS", "name_zh": "跨折面竖折线",
         "points": [[260, 0], [260, 320]],
         "panel_ids": ["P_LEFT", "P_RIGHT"], "angle_deg": 90.0,
         "note": "保护区中心和关键文字压在折线 x=260 上"},
    ]
    zones = [
        {"id": "Z_CROSS", "label": "跨折面主标识保护区", "kind": "cross_fold",
         "polygon": rect_polygon(205, 115, 315, 205),
         "expected_panel_ids": ["P_LEFT", "P_RIGHT"]},
    ]
    key_texts = [
        {"id": "TXT_CROSS", "text": "A1", "center": [260, 160],
         "font_size": 58, "fill": [18, 28, 72], "stroke_width": 3,
         "stroke_fill": [255, 246, 220]},
    ]
    events = [
        {"id": "EVT_CROSS_SIZE", "type": "target_size", "case_id": "cross_fold",
         "panel_id": "P_LEFT", "target_width": 270, "target_height": 310,
         "description": "目标折面尺寸变化：P_LEFT 重采样尺寸改为 270x310"},
        {"id": "EVT_CROSS_ANGLE", "type": "fold_angle", "case_id": "cross_fold",
         "fold_id": "F_CROSS", "angle_deg": 105.0,
         "description": "折叠形变：F_CROSS 折角由 90° 变为 105°"},
    ]
    return {
        "case_id": "cross_fold",
        "title_zh": "跨折面保护区退化布局",
        "seed": seed,
        "width": width, "height": height,
        "coordinate_unit": "pixel_geometry",
        "panels": panels,
        "fold_lines": folds,
        "protection_zones": zones,
        "key_texts": key_texts,
        "key_anchors": [],
        "phase_fixtures": [],
        "deformation_events": events,
    }


def _edge_touch_case(seed: int) -> dict[str, Any]:
    width, height = 420, 560
    panels = [
        {"id": "P_TOP", "role": "top_face",
         "polygon": rect_polygon(0, 0, 420, 280),
         "target_width": 400, "target_height": 260,
         "reference_fold_id": "F_EDGE"},
        {"id": "P_BOTTOM", "role": "bottom_face",
         "polygon": rect_polygon(0, 280, 420, 560),
         "target_width": 400, "target_height": 260,
         "reference_fold_id": "F_EDGE"},
    ]
    folds = [
        {"id": "F_EDGE", "name_zh": "贴边横折线",
         "points": [[0, 280], [420, 280]],
         "panel_ids": ["P_TOP", "P_BOTTOM"], "angle_deg": 82.0,
         "note": "保护区一条边与折线重合"},
    ]
    zones = [
        {"id": "Z_EDGE", "label": "贴折边关键信息保护区", "kind": "edge_touch",
         "polygon": rect_polygon(120, 200, 300, 280),
         "expected_panel_ids": ["P_TOP"]},
    ]
    key_anchors = [
        {"id": "KEY_EDGE", "label": "贴边文字 E7", "zone_id": "Z_EDGE",
         "panel_id": "P_TOP", "source_center": [210, 240],
         "color_rgb": [224, 49, 64], "color_tolerance": 55, "glyph": "E7",
         "glyph_size": 24, "radius": 13},
    ]
    phase_fixtures = [
        {"id": "PHASE_EDGE_01", "fold_id": "F_EDGE",
         "reference_panel_id": "P_TOP", "shifted_panel_id": "P_BOTTOM",
         "shift_px": 14.0, "mark_offset_px": 8.0, "radius": 5,
         "positions_u": [40, 80, 340, 380],
         "note": "下折面登记标记沿缝正向错位 14 px，用于相位判定真值"},
    ]
    events = [
        {"id": "EVT_EDGE_SIZE", "type": "target_size", "case_id": "edge_touch",
         "panel_id": "P_BOTTOM", "target_width": 420, "target_height": 280,
         "description": "目标折面尺寸变化：P_BOTTOM 改为 420x280"},
        {"id": "EVT_EDGE_ANGLE", "type": "fold_angle", "case_id": "edge_touch",
         "fold_id": "F_EDGE", "angle_deg": 96.0,
         "description": "折叠形变：F_EDGE 折角由 82° 变为 96°"},
    ]
    return {
        "case_id": "edge_touch",
        "title_zh": "贴折边保护区退化布局",
        "seed": seed,
        "width": width, "height": height,
        "coordinate_unit": "pixel_geometry",
        "panels": panels,
        "fold_lines": folds,
        "protection_zones": zones,
        "key_texts": [],
        "key_anchors": key_anchors,
        "phase_fixtures": phase_fixtures,
        "deformation_events": events,
    }


def _corner_press_case(seed: int) -> dict[str, Any]:
    width, height = 400, 400
    panels = [
        {"id": "P_LEFT", "role": "left_corner_face",
         "polygon": rect_polygon(0, 120, 120, 400),
         "target_width": 120, "target_height": 280,
         "reference_fold_id": "F_C1"},
        {"id": "P_TOP", "role": "top_corner_face",
         "polygon": rect_polygon(120, 0, 400, 120),
         "target_width": 280, "target_height": 120,
         "reference_fold_id": "F_C2"},
        {"id": "P_MAIN", "role": "main_corner_face",
         "polygon": rect_polygon(120, 120, 400, 400),
         "target_width": 280, "target_height": 260,
         "reference_fold_id": "F_C1"},
    ]
    folds = [
        {"id": "F_C1", "name_zh": "压折角竖折线",
         "points": [[120, 120], [120, 400]],
         "panel_ids": ["P_LEFT", "P_MAIN"], "angle_deg": 90.0},
        {"id": "F_C2", "name_zh": "压折角横折线",
         "points": [[120, 120], [400, 120]],
         "panel_ids": ["P_TOP", "P_MAIN"], "angle_deg": 110.0},
    ]
    zones = [
        {"id": "Z_CORNER", "label": "压折角三折面保护区", "kind": "corner_press",
         "polygon": rect_polygon(70, 70, 170, 170),
         "expected_panel_ids": ["P_LEFT", "P_TOP", "P_MAIN"]},
    ]
    key_anchors = [
        {"id": "KEY_CORNER", "label": "压折角关键文字 K9", "zone_id": "Z_CORNER",
         "panel_id": "P_MAIN", "source_center": [156, 156],
         "color_rgb": [224, 49, 64], "color_tolerance": 55, "glyph": "K9",
         "glyph_size": 22, "radius": 11,
         "placement_note": "关键图形相对主折面保护区中心存在确定性偏移，用于位移超差判定"},
    ]
    events = [
        {"id": "EVT_CORNER_SIZE", "type": "target_size", "case_id": "corner_press",
         "panel_id": "P_MAIN", "target_width": 300, "target_height": 280,
         "description": "目标折面尺寸变化：P_MAIN 改为 300x280"},
        {"id": "EVT_CORNER_ANGLE", "type": "fold_angle", "case_id": "corner_press",
         "fold_id": "F_C2", "angle_deg": 125.0,
         "description": "折叠形变：F_C2 折角由 110° 变为 125°"},
    ]
    return {
        "case_id": "corner_press",
        "title_zh": "压折角保护区退化布局",
        "seed": seed,
        "width": width, "height": height,
        "coordinate_unit": "pixel_geometry",
        "panels": panels,
        "fold_lines": folds,
        "protection_zones": zones,
        "key_texts": [],
        "key_anchors": key_anchors,
        "phase_fixtures": [],
        "deformation_events": events,
    }


def draw_deterministic_pattern(spec: dict[str, Any], seed: int) -> np.ndarray:
    width = int(spec["width"])
    height = int(spec["height"])
    case_index = {"cross_fold": 11, "edge_touch": 29, "corner_press": 47}.get(spec["case_id"], 7)
    rng = np.random.default_rng(seed + case_index * 1009)

    y_grid, x_grid = np.mgrid[0:height, 0:width].astype(np.float64)
    x_norm = x_grid / max(1, width - 1)
    y_norm = y_grid / max(1, height - 1)
    base = np.zeros((height, width, 3), dtype=np.float64)
    base[..., 0] = 238.0 - 20.0 * x_norm + 9.0 * np.sin(y_grid / 31.0 + rng.uniform(0, 6))
    base[..., 1] = 232.0 - 12.0 * x_norm + 7.0 * np.cos(x_grid / 37.0 + rng.uniform(0, 6))
    base[..., 2] = 214.0 - 24.0 * x_norm + 6.0 * np.sin((x_grid + y_grid) / 53.0)
    base += rng.normal(0.0, 2.2, size=(height, width, 1))
    pattern = np.clip(base, 0, 255).astype(np.uint8)
    image = Image.fromarray(pattern, mode="RGB")

    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    overlay_draw = ImageDraw.Draw(overlay)
    stripe_colors = [(37, 99, 235, 58), (245, 158, 11, 72),
                     (16, 185, 129, 52), (239, 68, 68, 48),
                     (124, 58, 237, 45)]
    for index in range(8):
        y0 = int(rng.integers(-40, height))
        thickness = int(rng.integers(16, 42))
        slope = int(rng.integers(-90, 91))
        color = stripe_colors[index % len(stripe_colors)]
        overlay_draw.polygon(
            [(0, y0), (width, max(0, min(height, y0 + slope))),
             (width, max(0, min(height, y0 + slope + thickness))),
             (0, min(height, y0 + thickness))],
            fill=color,
        )
    for _ in range(14):
        cx = int(rng.integers(18, max(19, width - 18)))
        cy = int(rng.integers(18, max(19, height - 18)))
        radius = int(rng.integers(8, 30))
        color = stripe_colors[int(rng.integers(0, len(stripe_colors)))]
        overlay_draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius],
                             outline=color, width=int(rng.integers(2, 6)))
    image = Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")
    draw = ImageDraw.Draw(image)

    for text_spec in spec.get("key_texts", []):
        cx, cy = (float(text_spec["center"][0]), float(text_spec["center"][1]))
        font = load_font(int(text_spec.get("font_size", 40)))
        text = str(text_spec["text"])
        bbox = draw.textbbox((0, 0), text, font=font,
                             stroke_width=int(text_spec.get("stroke_width", 0)))
        text_width = bbox[2] - bbox[0]
        text_height = bbox[3] - bbox[1]
        draw.text(
            (cx - text_width / 2 - bbox[0], cy - text_height / 2 - bbox[1]),
            text, font=font,
            fill=tuple(text_spec.get("fill", [20, 20, 20])),
            stroke_width=int(text_spec.get("stroke_width", 0)),
            stroke_fill=tuple(text_spec.get("stroke_fill", [255, 255, 255])),
        )

    for anchor in spec.get("key_anchors", []):
        cx, cy = (float(anchor["source_center"][0]), float(anchor["source_center"][1]))
        radius = int(anchor.get("radius", 12))
        color = tuple(int(v) for v in anchor.get("color_rgb", [224, 49, 64]))
        draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius],
                     fill=color, outline=(80, 10, 20), width=3)
        glyph = str(anchor.get("glyph", ""))
        if glyph:
            font = load_font(int(anchor.get("glyph_size", 22)))
            bbox = draw.textbbox((0, 0), glyph, font=font)
            tw = bbox[2] - bbox[0]
            th = bbox[3] - bbox[1]
            draw.text((cx - tw / 2 - bbox[0], cy - th / 2 - bbox[1]),
                       glyph, font=font, fill=(255, 255, 255))

    for fixture in spec.get("phase_fixtures", []):
        fold = find_fold(spec, str(fixture["fold_id"]))
        reference_panel = next(p for p in spec["panels"]
                               if str(p["id"]) == str(fixture["reference_panel_id"]))
        shifted_panel = next(p for p in spec["panels"]
                             if str(p["id"]) == str(fixture["shifted_panel_id"]))
        frame_a = fold_frame_for_panel(reference_panel, fold)
        frame_b = fold_frame_for_panel(shifted_panel, fold)
        offset = float(fixture.get("mark_offset_px", 8.0))
        shift = float(fixture.get("shift_px", 0.0))
        radius = int(fixture.get("radius", 5))
        for u_value in fixture.get("positions_u", []):
            u = float(u_value)
            for frame, u_position in ((frame_a, u), (frame_b, u + shift)):
                point = (frame.origin + frame.axis * u_position
                         + frame.inward_normal * offset)
                px, py = float(point[0]), float(point[1])
                draw.ellipse([px - radius, py - radius, px + radius, py + radius],
                             fill=(18, 32, 74), outline=(255, 255, 255), width=2)

    return np.asarray(image.convert("RGB"), dtype=np.uint8)


def generate_case(case_id: str, seed: int = FIXED_SEED) -> GeneratedSample:
    builders = {
        "cross_fold": _cross_fold_case,
        "edge_touch": _edge_touch_case,
        "corner_press": _corner_press_case,
    }
    if case_id not in builders:
        raise KeyError(f"Unknown case_id: {case_id}. Expected one of {sorted(builders)}")
    spec = builders[case_id](seed)
    pattern = draw_deterministic_pattern(spec, seed)
    centroids = {
        zone["id"]: [round(value, 6) for value in polygon_centroid(zone["polygon"])]
        for zone in spec["protection_zones"]
    }
    baseline = build_analytic_baseline(spec)
    phase_truth = [
        {
            "fold_id": fixture["fold_id"],
            "shifted_panel_id": fixture["shifted_panel_id"],
            "shift_px": float(fixture["shift_px"]),
            "positions_u": list(fixture["positions_u"]),
        }
        for fixture in spec.get("phase_fixtures", [])
    ]
    spec["ground_truth"] = {
        "seed": int(seed),
        "protection_centroid_truth": centroids,
        "fold_mapping_baseline": baseline,
        "phase_truth": phase_truth,
        "key_anchor_truth": [
            {"id": anchor["id"], "panel_id": anchor["panel_id"],
             "source_center": anchor["source_center"],
             "color_rgb": anchor["color_rgb"]}
            for anchor in spec.get("key_anchors", [])
        ],
    }
    return GeneratedSample(spec=spec, pattern=pattern)


def generate_all_samples(seed: int = FIXED_SEED) -> dict[str, GeneratedSample]:
    return {case_id: generate_case(case_id, seed)
            for case_id in ("cross_fold", "edge_touch", "corner_press")}
