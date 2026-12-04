"""Deterministic packaging dieline + artwork + registration-truth generator.

Same config + seed always produces byte-identical ``dieline.png`` and
``dieline.json``.  The sample is a classic 4-panel wrap-around tube with top /
bottom flaps and a glue flap.  Three degenerate art layouts are injected:

* ``cross_crease``  — brand roundel centred on vertical crease CV1 (two panels);
* ``near_crease``   — label chip close to crease CV2 with a known along-crease
                       placement shift (offset fault);
* ``corner_press``  — badge pressing the CV1 x HT0/HT1 fold corner (two crease
                       lines) plus two deliberately shifted corner marks whose
                       residual against the generator truth is known.
"""
from __future__ import annotations

import math
import os
import random
from typing import Any, Dict, Optional, Tuple

from PIL import Image, ImageDraw

from . import SCHEMA_VERSION
from .config import resolve_path
from .fonts import load_font
from .folding import evaluate_mark, evaluate_registration
from .model import save_spec
from .topology import build_registrations

GENERATOR_ID = "foldbench-generator/1"


def _cfg_get(cfg: Dict[str, Any], section: str, key: str, default: Any) -> Any:
    return cfg.get(section, {}).get(key, default)


def build_sample_spec(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Construct the full dieline spec (geometry + art + marks + truth)."""
    seed = int(cfg.get("seed", 20261205))
    rng = random.Random(seed)  # noqa: F841 - reserved for deterministic decoration
    canvas = cfg["canvas"]
    layout = cfg["layout"]
    inj = cfg.get("fault_injection", {})

    width = int(canvas["width"])
    height = int(canvas["height"])
    pw = float(layout["panel_width"])
    bh = float(layout["body_height"])
    x0 = float(layout["strip_x0"])
    yt = float(layout["body_y_top"])
    yb = yt + bh
    top_heights = [float(v) for v in layout["top_flap_heights"]]
    bottom_heights = [float(v) for v in layout["bottom_flap_heights"]]
    glue_w = float(layout["glue_width"])
    nominal_angle = float(layout.get("nominal_fold_angle_deg", 90.0))

    xs = [x0 + i * pw for i in range(5)]  # 300,580,860,1140,1420

    panels = []
    body_names = ["前面板", "右侧板", "后面板", "左侧板"]
    body_tints = ["#fdf2f2", "#eef6ff", "#f0fdf4", "#fff7ed"]
    for i in range(4):
        panels.append({
            "id": f"P{i}",
            "name": body_names[i],
            "role": "body",
            "bbox": [xs[i], yt, xs[i + 1], yb],
            "width": pw,
            "height": bh,
            "tint": body_tints[i],
            "edges": {
                "left": None if i == 0 else f"CV{i}",
                "right": f"CG" if i == 3 else f"CV{i + 1}",
                "top": f"HT{i}",
                "bottom": f"HB{i}",
            },
            "base_crease_id": "CV1" if i == 0 else (f"CV{i}" if i in (1, 2) else "CV3"),
        })
    for i in range(4):
        panels.append({
            "id": f"T{i}",
            "name": "上盖片",
            "role": "top_flap",
            "bbox": [xs[i], yt - top_heights[i], xs[i + 1], yt],
            "width": pw,
            "height": top_heights[i],
            "tint": "#f8fafc",
            "edges": {"bottom": f"HT{i}", "top": None, "left": None, "right": None},
            "base_crease_id": f"HT{i}",
        })
    for i in range(4):
        panels.append({
            "id": f"B{i}",
            "name": "下盖片",
            "role": "bottom_flap",
            "bbox": [xs[i], yb, xs[i + 1], yb + bottom_heights[i]],
            "width": pw,
            "height": bottom_heights[i],
            "tint": "#f8fafc",
            "edges": {"top": f"HB{i}", "bottom": None, "left": None, "right": None},
            "base_crease_id": f"HB{i}",
        })
    panels.append({
        "id": "G",
        "name": "粘口 GLUE",
        "role": "glue",
        "bbox": [xs[4], yt, xs[4] + glue_w, yb],
        "width": glue_w,
        "height": bh,
        "tint": "#f1f5f9",
        "edges": {"left": "CG", "right": None, "top": None, "bottom": None},
        "base_crease_id": "CG",
    })

    creases = [
        {"id": "CV1", "label": "竖折痕 CV1（P0|P1）", "kind": "vertical",
         "p0": [xs[1], yt], "p1": [xs[1], yb], "fold_angle_deg": nominal_angle,
         "adjacent_panels": ["P0", "P1"]},
        {"id": "CV2", "label": "竖折痕 CV2（P1|P2）", "kind": "vertical",
         "p0": [xs[2], yt], "p1": [xs[2], yb], "fold_angle_deg": nominal_angle,
         "adjacent_panels": ["P1", "P2"]},
        {"id": "CV3", "label": "竖折痕 CV3（P2|P3）", "kind": "vertical",
         "p0": [xs[3], yt], "p1": [xs[3], yb], "fold_angle_deg": nominal_angle,
         "adjacent_panels": ["P2", "P3"]},
        {"id": "CG", "label": "粘口折痕 CG（P3|G）", "kind": "vertical",
         "p0": [xs[4], yt], "p1": [xs[4], yb], "fold_angle_deg": nominal_angle,
         "adjacent_panels": ["P3", "G"]},
    ]
    for i in range(4):
        creases.append({
            "id": f"HT{i}", "label": f"上横折痕 HT{i}（P{i}|T{i}）", "kind": "horizontal",
            "p0": [xs[i], yt], "p1": [xs[i + 1], yt], "fold_angle_deg": nominal_angle,
            "adjacent_panels": [f"P{i}", f"T{i}"],
        })
        creases.append({
            "id": f"HB{i}", "label": f"下横折痕 HB{i}（P{i}|B{i}）", "kind": "horizontal",
            "p0": [xs[i], yb], "p1": [xs[i + 1], yb], "fold_angle_deg": nominal_angle,
            "adjacent_panels": [f"P{i}", f"B{i}"],
        })

    cross_cx, cross_cy = xs[1], (yt + yb) * 0.5
    near_x = xs[2] + float(inj.get("near_target_dist_v", 46.0))
    near_y_nominal = yt + 240.0
    near_shift_u = float(inj.get("near_shift_u_px", 16.0)) if inj.get("enabled", True) else 0.0
    corner = [xs[1], yt]
    shift_xy = inj.get("corner_mark_shift_xy", [11.0, 9.0]) if inj.get("enabled", True) else [0.0, 0.0]

    art_regions = [
        {
            "id": "ART_BRAND",
            "label": "主品牌徽章",
            "kind": "plain",
            "shape": {"type": "rect", "bbox": [322, 468, 496, 772]},
            "bbox": [322, 468, 496, 772],
            "color": [185, 28, 44],
            "anchor": [409, 620],
            "nominal_anchor": [409, 620],
            "crosses": [],
            "note": "P0 面板内主视觉，不跨折痕，作为正常对照。",
        },
        {
            "id": "ART_CROSS",
            "label": "跨折痕品牌圆标",
            "kind": "cross_crease",
            "shape": {"type": "ellipse", "cx": cross_cx, "cy": cross_cy,
                      "rx": float(inj.get("cross_motif_radius", 72.0)), "ry": 128.0},
            "bbox": [cross_cx - 72, cross_cy - 128, cross_cx + 72, cross_cy + 128],
            "color": [14, 116, 144],
            "anchor": [cross_cx, cross_cy],
            "nominal_anchor": [cross_cx, cross_cy],
            "crosses": ["CV1"],
            "note": "圆心严格落在 CV1 上，折叠后沿折边弯曲拉伸并产生垂直折边漂移。",
        },
        {
            "id": "ART_NEAR",
            "label": "贴边近缝标签",
            "kind": "near_crease",
            "shape": {"type": "rect",
                      "bbox": [near_x - 26, near_y_nominal + near_shift_u - 56,
                               near_x + 26, near_y_nominal + near_shift_u + 56]},
            "bbox": [near_x - 26, near_y_nominal + near_shift_u - 56,
                     near_x + 26, near_y_nominal + near_shift_u + 56],
            "color": [202, 138, 4],
            "anchor": [near_x, near_y_nominal + near_shift_u],
            "nominal_anchor": [near_x, near_y_nominal],
            "crosses": [],
            "note": f"距 CV2 垂直基准 {inj.get('near_target_dist_v', 46.0)}px，"
                    f"沿折边注入 {near_shift_u:.0f}px 已知偏移。",
        },
        {
            "id": "ART_CORNER",
            "label": "压折角徽章",
            "kind": "corner_press",
            "shape": {"type": "rect", "bbox": [corner[0] - 54, corner[1] - 54,
                                              corner[0] + 54, corner[1] + 54]},
            "bbox": [corner[0] - 54, corner[1] - 54, corner[0] + 54, corner[1] + 54],
            "color": [162, 28, 175],
            "anchor": list(corner),
            "nominal_anchor": list(corner),
            "crosses": ["CV1", "HT0", "HT1"],
            "note": "中心压住 CV1 与横折痕在 (580,320) 的折角，跨两条折痕线，"
                    "在多个面板-折痕登记中重复计量并标注归属。",
        },
    ]

    marks = _build_marks(panels, xs, yt, yb, shift_xy, bool(inj.get("enabled", True)))

    spec: Dict[str, Any] = {
        "schema": SCHEMA_VERSION,
        "generator": GENERATOR_ID,
        "seed": seed,
        "created_by": "foldbench.generator.build_sample_spec",
        "canvas": {"width": width, "height": height, "background": canvas.get("background", "#f6f1e7")},
        "units": "design_px",
        "config_snapshot": {k: v for k, v in cfg.items() if not str(k).startswith("_")},
        "panels": panels,
        "creases": creases,
        "art_regions": art_regions,
        "marks": marks,
        "generator_notes": [
            "所有坐标单位为稿面像素；同 config + seed 重跑输出一致。",
            "marks[].truth_uv 为生成器按解析边界与标称 90 度折痕模型给出的折叠真值。",
            "fault_injection 开启时，ART_NEAR 带已知沿折边偏移，M_P0_A/M_P0_B 带已知标记移位。",
        ],
    }

    _attach_ground_truth(spec, cfg)
    return spec


def _build_marks(panels, xs, yt, yb, shift_xy, inject: bool):
    marks = []

    def add(mid, pid, xy, nominal=None, injected_shift=None):
        nominal = list(nominal if nominal is not None else xy)
        xy_actual = list(xy)
        if injected_shift is not None:
            xy_actual = [xy_actual[0] + injected_shift[0], xy_actual[1] + injected_shift[1]]
        marks.append({
            "id": mid,
            "panel_id": pid,
            "kind": "reg",
            "xy": [round(v, 3) for v in xy_actual],
            "nominal_xy": [round(v, 3) for v in nominal],
            "injected_shift_xy": list(injected_shift) if injected_shift else [0.0, 0.0],
            "expected_residual_px": round(math.hypot(*(injected_shift or [0.0, 0.0])), 4),
            "truth_uv": None,  # filled below via frame math
        })

    # P0: two corner marks near the CV1 x HT0 fold corner; inject known shift.
    add("M_P0_A", "P0", [552, 352], injected_shift=shift_xy if inject else None)
    add("M_P0_B", "P0", [540, 380], injected_shift=shift_xy if inject else None)
    add("M_P1_A", "P1", [xs[1] + 28, yt + 32])
    add("M_P1_B", "P1", [xs[2] - 28, yb - 28])
    add("M_P2_A", "P2", [xs[2] + 28, yt + 32])
    add("M_P2_B", "P2", [xs[3] - 28, yb - 28])
    add("M_P3_A", "P3", [xs[3] + 28, yt + 32])
    add("M_P3_B", "P3", [xs[4] - 28, yb - 28])
    add("M_T0", "T0", [(xs[0] + xs[1]) / 2, yt - 130])
    add("M_T1", "T1", [(xs[1] + xs[2]) / 2, yt - 190])
    add("M_T2", "T2", [(xs[2] + xs[3]) / 2, yt - 190])
    add("M_T3", "T3", [(xs[3] + xs[4]) / 2, yt - 130])
    add("M_B0", "B0", [(xs[0] + xs[1]) / 2, yb + 110])
    add("M_B1", "B1", [(xs[1] + xs[2]) / 2, yb + 170])
    add("M_B2", "B2", [(xs[2] + xs[3]) / 2, yb + 170])
    add("M_B3", "B3", [(xs[3] + xs[4]) / 2, yb + 110])
    add("M_G1", "G", [xs[4] + 35, yt + 100])
    add("M_G2", "G", [xs[4] + 35, yb - 100])

    # Fill truth_uv with the generator reference frame mapping (nominal 90 deg).
    from .geometry import crease_frame, fold_perp_scale
    from .model import find_panel
    for mark in marks:
        panel = find_panel({"panels": panels}, mark["panel_id"])
        base_id = panel["base_crease_id"]
        crease_map = {
            "CV1": ([xs[1], yt], [xs[1], yb]), "CV2": ([xs[2], yt], [xs[2], yb]),
            "CV3": ([xs[3], yt], [xs[3], yb]), "CG": ([xs[4], yt], [xs[4], yb]),
            "HT0": ([xs[0], yt], [xs[1], yt]), "HT1": ([xs[1], yt], [xs[2], yt]),
            "HT2": ([xs[2], yt], [xs[3], yt]), "HT3": ([xs[3], yt], [xs[4], yt]),
            "HB0": ([xs[0], yb], [xs[1], yb]), "HB1": ([xs[1], yb], [xs[2], yb]),
            "HB2": ([xs[2], yb], [xs[3], yb]), "HB3": ([xs[3], yb], [xs[4], yb]),
        }
        p0, p1 = crease_map[base_id]
        crease_dict = {"id": base_id, "p0": p0, "p1": p1, "fold_angle_deg": 90.0}
        frame = crease_frame(crease_dict, panel["bbox"])
        u, v = frame.to_uv(mark["nominal_xy"])
        mark["truth_uv"] = [round(u, 4), round(v, 4)]
    return marks


def _attach_ground_truth(spec: Dict[str, Any], cfg: Dict[str, Any]) -> None:
    """Run the canonical metrics once and embed them as generator truth."""
    registrations = build_registrations(spec)
    reg_truth = {}
    for row in registrations:
        metric = evaluate_registration(spec, row, cfg)
        reg_truth[row["reg_id"]] = {
            "offset_u_px": metric["offset_u_px"],
            "offset_v_px": metric["offset_v_px"],
            "stretch_u": metric["stretch_u"],
            "stretch_v": metric["stretch_v"],
            "mapped_anchor_uv": metric["mapped_anchor_uv"],
        }
    mark_truth = {}
    for mark in spec["marks"]:
        result = evaluate_mark(spec, mark, cfg)
        mark_truth[mark["id"]] = {
            "residual_px": result["residual_px"],
            "computed_uv": result["computed_uv"],
            "truth_uv": result["truth_uv"],
        }
    spec["ground_truth"] = {
        "registration_metrics": reg_truth,
        "mark_residuals": mark_truth,
        "expected_injected": {
            "cross_region": "ART_CROSS",
            "near_region": "ART_NEAR",
            "corner_region": "ART_CORNER",
            "injected_mark_ids": ["M_P0_A", "M_P0_B"],
        },
    }


# ---------------------------------------------------------------------------
# Flat artwork rendering (vector records -> deterministic PNG)
# ---------------------------------------------------------------------------

def render_flat_image(spec: Dict[str, Any], cfg: Dict[str, Any]) -> Image.Image:
    canvas = spec["canvas"]
    width, height = int(canvas["width"]), int(canvas["height"])
    bg = canvas.get("background", "#f6f1e7")
    image = Image.new("RGBA", (width, height), _hex_to_rgb(bg) + (255,))
    draw = ImageDraw.Draw(image)

    _draw_header(draw, spec, cfg)
    _draw_margin_notes(draw, spec, cfg)

    for panel in spec["panels"]:
        _draw_panel_tint(draw, panel)
    for region in spec["art_regions"]:
        _draw_region(draw, region, cfg)
    for mark in spec["marks"]:
        _draw_mark(draw, mark)

    return image.convert("RGB")


def _hex_to_rgb(value: str) -> Tuple[int, int, int]:
    value = value.lstrip("#")
    if len(value) == 3:
        value = "".join(ch * 2 for ch in value)
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def _text_center(draw, xy, text, font, fill):
    x, y = xy
    box = draw.textbbox((0, 0), text, font=font)
    draw.text((x - (box[2] - box[0]) / 2, y - (box[3] - box[1]) / 2), text,
              font=font, fill=fill)


def _draw_header(draw, spec, cfg):
    font_title = load_font(38, bold=True)
    font_sub = load_font(20)
    draw.text((56, 24), "AURORA 极光彩盒 · 展开稿", font=font_title, fill=(15, 23, 42, 255))
    seed = spec.get("seed", cfg.get("seed", ""))
    sub = f"FoldBench 确定性生成  seed={seed}  画布 {spec['canvas']['width']}×{spec['canvas']['height']}px  单位:设计像素"
    draw.text((58, 72), sub, font=font_sub, fill=(71, 85, 105, 255))
    draw.line([(56, 104), (1744, 104)], fill=(148, 163, 184, 255), width=2)


def _draw_margin_notes(draw, spec, cfg):
    font = load_font(19)
    font_b = load_font(22, bold=True)
    # Left vertical brand strip.
    draw.rounded_rectangle([44, 330, 118, 910], radius=18, fill=(15, 23, 42, 255))
    gold = (245, 196, 81, 255)
    for i, ch in enumerate("AURORA"):
        _text_center(draw, (81, 380 + i * 88), ch, load_font(46, bold=True), gold)
    # Right info card.
    draw.rounded_rectangle([1524, 300, 1760, 950], radius=16,
                           fill=(255, 255, 255, 235), outline=(203, 213, 225, 255), width=2)
    draw.text((1548, 322), "退化布局注入", font=font_b, fill=(15, 23, 42, 255))
    legend = [
        ("#0e7490", "CROSS 跨折痕圆标"),
        ("#ca8a04", "NEAR 贴近折边"),
        ("#a21caf", "CORNER 压住折角"),
        ("#b91c1c", "BRAND 主品牌对照"),
    ]
    y = 372
    for hex_color, text in legend:
        draw.rounded_rectangle([1548, y, 1578, y + 30], radius=6,
                               fill=_hex_to_rgb(hex_color) + (255,))
        draw.text((1590, y + 3), text, font=font, fill=(51, 65, 85, 255))
        y += 52
    draw.text((1548, y + 6), "定位十字 = 注册标记", font=font, fill=(71, 85, 105, 255))
    draw.text((1548, y + 34), "真值见 dieline.json", font=font, fill=(71, 85, 105, 255))
    # Footer.
    footer = ("折痕 CV1/CV2/CV3/CG · HT0–HT3 · HB0–HB3  |  "
              "折叠形变、偏移/拉伸/残差由 FoldBench 工作台计算")
    _text_center(draw, (spec["canvas"]["width"] / 2, 1196), footer,
                 load_font(20), (100, 116, 139, 255))


def _draw_panel_tint(draw, panel):
    x0, y0, x1, y1 = panel["bbox"]
    tint = _hex_to_rgb(panel.get("tint", "#ffffff"))
    draw.rectangle([x0, y0, x1, y1], fill=tint + (255,))
    # faint deterministic decoration: large soft corner discs
    role = panel["role"]
    if role == "body":
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        draw.ellipse([cx - 118, cy - 118, cx + 118, cy + 118],
                     outline=(255, 255, 255, 120), width=10)


def _draw_region(draw, region, cfg):
    color = tuple(region.get("color", [100, 116, 139])) + (255,)
    kind = region["kind"]
    shape = region["shape"]
    if shape["type"] == "rect":
        x0, y0, x1, y1 = shape["bbox"]
        radius = 22 if kind != "near_crease" else 14
        draw.rounded_rectangle([x0, y0, x1, y1], radius=radius, fill=color)
        if kind == "ART_BRAND" or region["id"] == "ART_BRAND":
            draw.rounded_rectangle([x0 + 18, y0 + 18, x1 - 18, y1 - 18], radius=16,
                                   outline=(245, 196, 81, 255), width=5)
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2 - 40
            draw.ellipse([cx - 52, cy - 52, cx + 52, cy + 52], fill=(245, 196, 81, 255))
            draw.ellipse([cx - 38, cy - 38, cx + 38, cy + 38], fill=color)
            _text_center(draw, (cx, cy + 2), "A", load_font(54, bold=True), (255, 255, 255, 255))
            _text_center(draw, ((x0 + x1) / 2, y1 - 122), "AURORA",
                         load_font(27, bold=True), (255, 255, 255, 255))
            _text_center(draw, ((x0 + x1) / 2, y1 - 72), "极光礼盒",
                         load_font(26, bold=True), (245, 196, 81, 255))
        elif kind == "corner_press":
            cx, cy = region["anchor"]
            draw.rounded_rectangle([cx - 38, cy - 38, cx + 38, cy + 38], radius=12,
                                  outline=(255, 255, 255, 255), width=4)
            draw.rounded_rectangle([cx - 22, cy - 22, cx + 22, cy + 22], radius=8,
                                   outline=(245, 196, 81, 255), width=3)
            _text_center(draw, (cx, cy - 44), "折角", load_font(26, bold=True),
                         (255, 255, 255, 255))
            _text_center(draw, (cx, cy + 46), "CORNER", load_font(18, bold=True),
                         (255, 255, 255, 255))
        elif kind == "near_crease":
            cx, cy = region["anchor"]
            _text_center(draw, (cx, cy - 26), "贴", load_font(26, bold=True), (255, 255, 255, 255))
            _text_center(draw, (cx, cy + 2), "边", load_font(26, bold=True), (255, 255, 255, 255))
            draw.ellipse([cx - 12, cy + 30, cx + 12, cy + 54], outline=(255, 255, 255, 255), width=3)
    elif shape["type"] == "ellipse":
        cx, cy, rx, ry = shape["cx"], shape["cy"], shape["rx"], shape["ry"]
        draw.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=color)
        draw.ellipse([cx - rx - 7, cy - ry - 7, cx + rx + 7, cy + ry + 7],
                     outline=(245, 196, 81, 255), width=7)
        draw.ellipse([cx - rx + 22, cy - ry + 26, cx + rx - 22, cy + ry - 26],
                     outline=(255, 255, 255, 220), width=3)
        draw.ellipse([cx - 30, cy - 30, cx + 30, cy + 30], fill=(245, 196, 81, 255))
        _text_center(draw, (cx, cy - 2), "★", load_font(34, bold=True), color)
        _text_center(draw, (cx, cy - 78), "CROSS", load_font(30, bold=True), (255, 255, 255, 255))
        _text_center(draw, (cx, cy + 78), "跨缝", load_font(28, bold=True), (245, 196, 81, 255))


def _draw_mark(draw, mark):
    x, y = mark["xy"]
    dark = (17, 24, 39, 255)
    draw.ellipse([x - 13, y - 13, x + 13, y + 13], fill=(255, 255, 255, 235))
    draw.ellipse([x - 9, y - 9, x + 9, y + 9], outline=dark, width=2)
    draw.line([(x - 17, y), (x - 5, y)], fill=dark, width=2)
    draw.line([(x + 5, y), (x + 17, y)], fill=dark, width=2)
    draw.line([(x, y - 17), (x, y - 5)], fill=dark, width=2)
    draw.line([(x, y + 5), (x, y + 17)], fill=dark, width=2)
    draw.ellipse([x - 2, y - 2, x + 2, y + 2], fill=(220, 38, 38, 255))


def generate_sample(cfg: Dict[str, Any], out_dir: Optional[str] = None) -> Dict[str, Any]:
    """Generate spec + PNG into ``out_dir`` (default config sample dir)."""
    out_dir = out_dir or resolve_path(cfg["storage"]["sample_dir"])
    os.makedirs(out_dir, exist_ok=True)
    spec = build_sample_spec(cfg)
    image = render_flat_image(spec, cfg)
    spec_path = os.path.join(out_dir, "dieline.json")
    png_path = os.path.join(out_dir, "dieline.png")
    save_spec(spec, spec_path)
    image.save(png_path, format="PNG")
    return {"spec": spec, "image": image, "spec_path": spec_path, "png_path": png_path,
            "dir": out_dir}
