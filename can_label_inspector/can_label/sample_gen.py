"""Fixed-seed synthetic packaging unfolded-label sample generator.

Generates, fully offline and deterministically:
  * ``image/label_unfolded.png``  -- flattened can label raster;
  * ``design/design.json``        -- curved paths + font metrics + sizes;
  * ``plates/{C,M,Y,K}.png``      -- separated plate grayscale results;
  * ``color_config.json``         -- plate paths + registration marks;
  * ``ground_truth.json``         -- embedded path and per-char box truth;
  * ``truth_text_mask.png``       -- exact rendered text stroke mask;
  * ``generation_params.json``    -- resolved parameters for rerun comparison.

Five cases: ``base`` (injects width/height/spacing/broken/missing defects) and
the four required degradation variants ``tight_spacing``, ``curvature_jump``,
``halftone`` and ``registration``.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from .geometry import (Curve, map_patch_rect_to_quad, quad_width_height,
                       warp_patch_to_quad)
from .glyphs import (BASELINE_UNIT_Y, EM_UNITS, advance_table,
                     glyph_box_units, ink_bounds_table, render_glyph_patch,
                     stroke_length_table)
from .jsonio import load_json, write_json
from .typography import (centered_start_arc, joint_alignment_start,
                         layout_chars)
from .design import curve_from_path

CASE_SEED_OFFSET = {
    "base": 0,
    "tight_spacing": 10_001,
    "curvature_jump": 20_002,
    "halftone": 30_003,
    "registration": 40_004,
}
PLATE_ORDER = ["C", "M", "Y", "K"]

GEN_DEFAULTS = {
    "seed": 20261204,
    "canvas": {"width": 1280, "height": 900},
    "supersample": 3,
    "background": [246, 241, 229],
    "plate_colors": {"C": [0, 122, 172], "M": [196, 24, 112],
                     "Y": [214, 162, 0], "K": [26, 26, 30]},
    "cases": ["base", "tight_spacing", "curvature_jump", "halftone",
              "registration"],
    "sample_dir": "samples",
    "output_dir": "output",
    "marks": {"radius": 11,
              "positions": [[70, 70], [1210, 70], [70, 830], [1210, 830]]},
}


def deep_merge(base, override):
    if isinstance(base, dict) and isinstance(override, dict):
        merged = copy.deepcopy(base)
        for key, value in override.items():
            merged[key] = deep_merge(merged.get(key), value) \
                if key in merged else copy.deepcopy(value)
        return merged
    return copy.deepcopy(override)


def load_generation_config(path):
    user = load_json(path)
    return deep_merge(GEN_DEFAULTS, user)


def _shift_coverage(array, dx, dy):
    out = np.zeros_like(array)
    h, w = array.shape
    xs0, xs1 = max(0, dx), min(w, w + dx)
    ys0, ys1 = max(0, dy), min(h, h + dy)
    sxs0, sys0 = max(0, -dx), max(0, -dy)
    if xs1 > xs0 and ys1 > ys0:
        out[ys0:ys1, xs0:xs1] = array[
            sys0:sys0 + (ys1 - ys0), sxs0:sxs0 + (xs1 - xs0)]
    return out


def _draw_registration_mark(draw, cx, cy, radius):
    r = int(radius)
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], outline=0, width=3)
    arm = r + 6
    draw.line([(cx - arm, cy), (cx + arm, cy)], fill=0, width=3)
    draw.line([(cx, cy - arm), (cx, cy + arm)], fill=0, width=3)
    draw.ellipse([cx - 2, cy - 2, cx + 2, cy + 2], fill=0)


def build_case_spec(case_name, cfg):
    if case_name not in cfg:
        raise KeyError(f"配置中缺少样本变体: {case_name}")
    section = cfg[case_name]
    width = int(cfg["canvas"]["width"])
    height = int(cfg["canvas"]["height"])
    spec = {
        "case": case_name,
        "seed": int(cfg["seed"]) + CASE_SEED_OFFSET[case_name],
        "canvas": [width, height],
        "ss": int(cfg.get("supersample", 3)),
        "background": list(cfg.get("background", [246, 241, 229])),
        "plate_colors": copy.deepcopy(cfg["plate_colors"]),
        "marks": copy.deepcopy(cfg["marks"]),
        "halftone": section.get("halftone"),
        "noise_specks": int(section.get("noise_specks", 0)),
        "plate_offsets": {k: [int(v[0]), int(v[1])]
                          for k, v in section.get("plate_offsets", {}).items()},
        "lines": [],
    }
    if case_name == "tight_spacing":
        template = section["template_path"]
        for k, (dy, text, plate) in enumerate(zip(
                section["baseline_dy"], section["texts"], section["plates"])):
            path = {
                "type": "quadratic",
                "p0": [template["p0"][0], template["p0"][1] + dy],
                "p1": [template["p1"][0], template["p1"][1] + dy],
                "p2": [template["p2"][0], template["p2"][1] + dy],
            }
            spec["lines"].append({
                "line_id": f"T{k + 1}", "text": text, "plate": plate,
                "font_size": float(section.get("font_size", 40)),
                "stroke_units": float(section.get("stroke_units", 11)),
                "tracking_units": float(section.get("tracking_units", 7)),
                "path": path, "char_overrides": {}, "extra_gaps": [],
            })
        return spec

    overrides_map = section.get("char_overrides", {})
    gaps_map = section.get("extra_gaps", {})
    default_track = float(section.get("tracking_units", 8))
    default_stroke = float(section.get("stroke_units", 11))
    for line_doc in section["lines"]:
        line_spec = copy.deepcopy(line_doc)
        line_spec.setdefault("tracking_units", default_track)
        line_spec.setdefault("stroke_units", default_stroke)
        line_spec["char_overrides"] = overrides_map.get(line_doc["line_id"], {})
        line_spec["extra_gaps"] = gaps_map.get(line_doc["line_id"], [])
        spec["lines"].append(line_spec)
    return spec


def render_case(spec, case_dir):
    case_dir = Path(case_dir)
    (case_dir / "image").mkdir(parents=True, exist_ok=True)
    (case_dir / "design").mkdir(parents=True, exist_ok=True)
    (case_dir / "plates").mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(spec["seed"])
    width, height = spec["canvas"]

    rgb = Image.new("RGB", (width, height), tuple(spec["background"]))
    decor = ImageDraw.Draw(rgb)
    decor.rectangle([0, 0, width, 96], fill=(238, 232, 214))
    decor.ellipse([-140, height - 280, 280, height + 140], fill=(232, 222, 196))
    decor.ellipse([width - 220, -140, width + 180, 180], fill=(235, 226, 202))
    decor.rectangle([0, height - 40, width, height], fill=(239, 233, 216))

    dot_count = 0
    halftone = spec.get("halftone")
    if halftone:
        x0, y0, x1, y1 = halftone["zone"]
        step = float(halftone["grid_step"])
        radius0 = float(halftone["radius"])
        jitter = float(halftone.get("radius_jitter", 0.0))
        color = tuple(int(v) for v in halftone["color"])
        row = 0
        gy = float(y0)
        while gy <= y1:
            gx = float(x0) + (0.5 * step if row % 2 else 0.0)
            while gx <= x1:
                cx = gx + float(rng.uniform(-1.6, 1.6))
                cy = gy + float(rng.uniform(-1.6, 1.6))
                radius = max(0.8, radius0 + float(rng.uniform(-jitter, jitter)))
                decor.ellipse([cx - radius, cy - radius, cx + radius, cy + radius],
                              fill=color)
                dot_count += 1
                gx += step
            gy += step
            row += 1

    speck_count = int(spec.get("noise_specks", 0))
    for _ in range(speck_count):
        sx = int(rng.integers(0, width))
        sy = int(rng.integers(0, height))
        shade = int(rng.integers(28, 118))
        size = int(rng.choice([1, 1, 2]))
        decor.rectangle([sx, sy, sx + size - 1, sy + size - 1],
                        fill=(shade, shade, min(255, shade + 6)))

    advance = advance_table()
    ink_bounds = ink_bounds_table()
    stroke_lengths = stroke_length_table()
    glyph_boxes = glyph_box_units(stroke_units=11.0)
    plate_cov = {name: np.zeros((height, width), dtype=float)
                 for name in PLATE_ORDER}
    truth_by_plate = {name: np.zeros((height, width), dtype=float)
                      for name in PLATE_ORDER}
    design_lines = []
    gt_lines = []
    injected = []

    for line_spec in spec["lines"]:
        line_id = line_spec["line_id"]
        text = line_spec["text"]
        plate_name = line_spec["plate"]
        font_size = float(line_spec["font_size"])
        stroke_units = float(line_spec.get("stroke_units", 11))
        tracking = float(line_spec.get("tracking_units", 8))
        path_doc = line_spec["path"]
        curve = curve_from_path(path_doc)
        extra_gaps = line_spec.get("extra_gaps", [])

        if line_spec.get("align_joint_after") is not None and \
                path_doc.get("type") == "multi_quadratic":
            first_seg_curve = Curve([np.asarray(path_doc["segments"][0], dtype=float)])
            start_arc = joint_alignment_start(
                curve, first_seg_curve.length, text, font_size, tracking,
                advance, int(line_spec["align_joint_after"]), extra_gaps)
        else:
            start_arc = centered_start_arc(
                curve.length, text, font_size, tracking, advance, extra_gaps)

        placed, _ = layout_chars(curve, text, font_size, tracking, advance,
                                 start_arc=start_arc, extra_gaps=extra_gaps)
        design_lines.append({
            "line_id": line_id, "text": text, "plate": plate_name,
            "font_size": font_size, "tracking_units": tracking,
            "path": path_doc, "start_arc": round(float(start_arc), 4),
        })
        gt_chars = []
        overrides = line_spec.get("char_overrides", {})
        for item in placed:
            design_index = item["design_index"]
            char = item["char"]
            override = overrides.get(str(design_index), {}) or {}
            patch, ink_bbox_patch, geom = render_glyph_patch(
                char, font_size, stroke_units=stroke_units,
                x_scale=float(override.get("x_scale", 1.0)),
                y_scale=float(override.get("y_scale", 1.0)),
                coverage_scale=float(override.get("coverage_scale", 1.0)),
                break_spec=override.get("break"),
                supersample=spec["ss"])
            patch_h, patch_w = patch.shape
            unit_scale = geom["scale"]
            ox, oy = geom["ox"], geom["oy"]
            s_q0 = item["s_start"] + ox * unit_scale
            s_q1 = s_q0 + patch_w
            d_top = (BASELINE_UNIT_Y - oy) * unit_scale
            d_bottom = d_top - patch_h
            p0, _, up0 = curve.frame_at_arc(
                float(np.clip(s_q0, 0.0, curve.length)))
            p1, _, up1 = curve.frame_at_arc(
                float(np.clip(s_q1, 0.0, curve.length)))
            quad = np.array([
                p0 + up0 * d_top,
                p1 + up1 * d_top,
                p1 + up1 * d_bottom,
                p0 + up0 * d_bottom,
            ], dtype=float)
            warped = warp_patch_to_quad(patch, quad, (height, width))
            plate_cov[plate_name] = np.maximum(plate_cov[plate_name], warped)
            truth_by_plate[plate_name] = np.maximum(
                truth_by_plate[plate_name], warped)

            if ink_bbox_patch is not None:
                tight_quad = map_patch_rect_to_quad(
                    ink_bbox_patch, quad, patch_w, patch_h)
            else:
                tight_quad = quad
            center = tight_quad.mean(axis=0)
            box_w, box_h = quad_width_height(tight_quad)
            tags = [override["defect"]] if override.get("defect") else []
            gt_chars.append({
                "char": char,
                "design_index": design_index,
                "quad": [[round(float(x), 3), round(float(y), 3)]
                         for x, y in tight_quad],
                "center": [round(float(center[0]), 3),
                           round(float(center[1]), 3)],
                "width_px": round(float(box_w), 3),
                "height_px": round(float(box_h), 3),
                "arc_center": round(float(item["s_center"]), 3),
                "injected_defects": tags,
            })
            if override.get("defect"):
                injected.append({
                    "line_id": line_id, "char_index": design_index,
                    "char": char, "type": override["defect"],
                    "parameters": {k: v for k, v in override.items()
                                   if k != "defect"},
                })
        for gap in extra_gaps:
            if gap.get("defect"):
                injected.append({
                    "line_id": line_id,
                    "after_char_index": int(gap["after_index"]),
                    "type": gap["defect"], "px": float(gap["px"]),
                })
        gt_lines.append({
            "line_id": line_id, "text": text, "plate": plate_name,
            "font_size": font_size, "path": path_doc,
            "start_arc": round(float(start_arc), 4), "chars": gt_chars,
        })

    # Render plate images with registration marks, then apply plate offsets.
    plate_paths = {}
    shifted_truth = np.zeros((height, width), dtype=float)
    mark_positions = spec["marks"]["positions"]
    mark_radius = float(spec["marks"].get("radius", 11))
    for plate_name in PLATE_ORDER:
        coverage = plate_cov[plate_name]
        plate_image = Image.fromarray(
            (np.clip(255.0 * (1.0 - coverage), 0, 255)).astype(np.uint8), "L")
        mark_draw = ImageDraw.Draw(plate_image)
        for position in mark_positions:
            _draw_registration_mark(mark_draw, int(position[0]),
                                    int(position[1]), mark_radius)
        offset = spec["plate_offsets"].get(plate_name, [0, 0])
        dx, dy = int(offset[0]), int(offset[1])
        if dx or dy:
            shifted_image = Image.new("L", (width, height), 255)
            shifted_image.paste(plate_image, (dx, dy))
            plate_image = shifted_image
            truth_by_plate[plate_name] = _shift_coverage(
                truth_by_plate[plate_name], dx, dy)
            for gt_line in gt_lines:
                if gt_line["plate"] == plate_name:
                    for gt_char in gt_line["chars"]:
                        gt_char["quad"] = [
                            [round(x + dx, 3), round(y + dy, 3)]
                            for x, y in gt_char["quad"]]
                        gt_char["center"] = [
                            round(gt_char["center"][0] + dx, 3),
                            round(gt_char["center"][1] + dy, 3)]
        plate_path = case_dir / "plates" / f"{plate_name}.png"
        plate_image.save(plate_path)
        plate_paths[plate_name] = f"plates/{plate_name}.png"
        shifted_truth = np.maximum(shifted_truth, truth_by_plate[plate_name])

    # Composite the flattened RGB unfolded image from background + plates.
    composite = np.asarray(rgb, dtype=np.float64)
    for plate_name in PLATE_ORDER:
        gray = np.asarray(
            Image.open(case_dir / "plates" / f"{plate_name}.png").convert("L"),
            dtype=np.float64) / 255.0
        coverage = 1.0 - gray
        color = np.asarray(spec["plate_colors"][plate_name], dtype=float)
        composite = composite * (1.0 - coverage[..., None]) \
            + color * coverage[..., None]
    Image.fromarray(np.clip(composite, 0, 255).astype(np.uint8), "RGB").save(
        case_dir / "image" / "label_unfolded.png")

    Image.fromarray((shifted_truth > 0.35).astype(np.uint8) * 255, "L").save(
        case_dir / "truth_text_mask.png")

    design_doc = {
        "schema": "can-label-design/v1",
        "case": spec["case"],
        "seed": spec["seed"],
        "canvas": {"width": width, "height": height},
        "font": {
            "family": "BuiltInVectorStroke",
            "units_per_em": EM_UNITS,
            "baseline_unit_y": BASELINE_UNIT_Y,
            "size": 50,
            "tracking_units": 8,
            "stroke_units": 11,
            "advance_table": advance,
            "ink_bounds": ink_bounds,
            "stroke_length_units": stroke_lengths,
            "glyph_box_units": glyph_boxes,
        },
        "lines": design_lines,
    }
    color_config = {
        "schema": "can-label-color-config/v1",
        "case": spec["case"],
        "reference_plate": "K",
        "plates": plate_paths,
        "plate_colors": spec["plate_colors"],
        "registration_marks": [
            {"id": f"RM{i + 1}", "x": int(p[0]), "y": int(p[1]),
             "radius": int(mark_radius), "search": 26}
            for i, p in enumerate(mark_positions)],
    }
    ground_truth = {
        "schema": "can-label-ground-truth/v1",
        "case": spec["case"],
        "seed": spec["seed"],
        "canvas": [width, height],
        "plate_offsets": spec["plate_offsets"],
        "halftone_dot_count": dot_count,
        "noise_speck_count": speck_count,
        "injected_defects": injected,
        "lines": gt_lines,
    }
    write_json(case_dir / "design" / "design.json", design_doc)
    write_json(case_dir / "color_config.json", color_config)
    write_json(case_dir / "ground_truth.json", ground_truth)
    write_json(case_dir / "generation_params.json",
               {"case": spec["case"], "spec": spec})
    return {
        "case": spec["case"],
        "case_dir": str(case_dir),
        "image": str(case_dir / "image" / "label_unfolded.png"),
        "design": str(case_dir / "design" / "design.json"),
        "plates_config": str(case_dir / "color_config.json"),
        "ground_truth": str(case_dir / "ground_truth.json"),
        "truth_mask": str(case_dir / "truth_text_mask.png"),
        "dot_count": dot_count,
        "speck_count": speck_count,
        "injected": injected,
    }


def generate_all(config_path=None, out_root=None, cases=None):
    if config_path is not None:
        cfg = load_generation_config(config_path)
        config_dir = Path(config_path).resolve().parent.parent
    else:
        cfg = deep_merge(GEN_DEFAULTS, {})
        config_dir = Path.cwd()
    if out_root is None:
        out_root = Path(cfg.get("sample_dir", "samples"))
        if not out_root.is_absolute():
            out_root = config_dir / out_root if config_path is not None \
                else Path.cwd() / out_root
    out_root = Path(out_root)
    selected = cases or cfg.get("cases", list(CASE_SEED_OFFSET))
    results = []
    for case_name in selected:
        spec = build_case_spec(case_name, cfg)
        results.append(render_case(spec, out_root / case_name))
    write_json(out_root / "generation_manifest.json",
               {"schema": "can-label-sample-manifest/v1",
                "config": str(config_path) if config_path else None,
                "seed": cfg["seed"], "cases": results})
    return cfg, results
