"""PIL renderers for the three workbench views and exported artifacts."""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from PIL import Image, ImageDraw

from .fonts import load_font
from .model import find_region


def _color(cfg: Dict[str, Any], key: str, default: str) -> Tuple[int, int, int]:
    hex_value = cfg.get("ui", {}).get("colors", {}).get(key, default)
    hex_value = hex_value.lstrip("#")
    return tuple(int(hex_value[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def _fit_size(src_w: int, src_h: int, max_w: int, max_h: int) -> Tuple[int, int, float]:
    scale = min(max_w / src_w, max_h / src_h, 2.0)
    return max(1, int(src_w * scale)), max(1, int(src_h * scale)), scale


def _draw_shape_outline(draw: ImageDraw.ImageDraw, region: Dict[str, Any], fill, width: int = 4):
    shape = region["shape"]
    if shape["type"] == "rect":
        draw.rectangle(shape["bbox"], outline=fill, width=width)
    elif shape["type"] == "ellipse":
        cx, cy, rx, ry = shape["cx"], shape["cy"], shape["rx"], shape["ry"]
        draw.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], outline=fill, width=width)
    elif shape["type"] == "polygon":
        points = [tuple(p) for p in shape["points"]]
        draw.polygon(points, outline=fill)


def _transform_shape(shape: Dict[str, Any], scale: float, ox: float, oy: float,
                     expand: float = 0.0) -> Dict[str, Any]:
    """Map a flat-coordinate shape into board/view pixel coordinates."""
    kind = shape.get("type", "rect")
    if kind == "rect":
        x0, y0, x1, y1 = shape["bbox"]
        return {"type": "rect",
                "bbox": [ox + x0 * scale - expand, oy + y0 * scale - expand,
                         ox + x1 * scale + expand, oy + y1 * scale + expand]}
    if kind == "ellipse":
        return {"type": "ellipse",
                "cx": ox + shape["cx"] * scale, "cy": oy + shape["cy"] * scale,
                "rx": shape["rx"] * scale + expand, "ry": shape["ry"] * scale + expand}
    if kind == "polygon":
        return {"type": "polygon",
                "points": [[ox + p[0] * scale, oy + p[1] * scale] for p in shape["points"]]}
    return dict(shape)


def _shape_bbox(region: Dict[str, Any]):
    shape = region["shape"]
    if shape["type"] == "rect":
        return list(shape["bbox"])
    if shape["type"] == "ellipse":
        return [shape["cx"] - shape["rx"], shape["cy"] - shape["ry"],
                shape["cx"] + shape["rx"], shape["cy"] + shape["ry"]]
    pts = shape["points"]
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return [min(xs), min(ys), max(xs), max(ys)]


def _defect_class_map(defects: List[Dict[str, Any]]) -> Dict[str, Dict[str, str]]:
    """Map reg_id -> worst class and mark id -> residual class."""
    rank = {"offset": 0, "stretch": 1, "residual": 2}
    reg_map: Dict[str, Dict[str, str]] = {}
    for d in defects:
        key = d.get("reg_id") or d.get("defect_id")
        current = reg_map.get(key)
        if current is None or rank[d["class"]] > rank[current["class"]]:
            reg_map[key] = {"class": d["class"], "panel_id": d["panel_id"],
                             "region_id": d.get("region_id", "")}
    return reg_map


# ---------------------------------------------------------------------------
# Left: flat dieline with panel segmentation overlay
# ---------------------------------------------------------------------------

def render_flat_view(spec: Dict[str, Any], image: Image.Image, cfg: Dict[str, Any],
                     defects: Optional[List[Dict[str, Any]]] = None,
                     selected_panel: Optional[str] = None,
                     selected_reg: Optional[str] = None,
                     target_size: Optional[Tuple[int, int]] = None) -> Tuple[Image.Image, Dict[str, Any]]:
    canvas = spec["canvas"]
    base = image.convert("RGBA").copy()
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    defects = defects or []
    class_map = _defect_class_map(defects)

    panel_color = _color(cfg, "panel_edge", "#3b82f6")
    crease_color = _color(cfg, "crease", "#dc2626")
    selected_color = (250, 204, 21, 255)

    for panel in spec["panels"]:
        x0, y0, x1, y1 = panel["bbox"]
        is_sel = panel["id"] == selected_panel
        draw.rectangle([x0, y0, x1, y1], outline=selected_color if is_sel else panel_color + (220,),
                       width=6 if is_sel else 3)
        label = panel["id"]
        font = load_font(22, bold=True)
        box = draw.textbbox((0, 0), label, font=font)
        tw, th = box[2] - box[0], box[3] - box[1]
        chip_w, chip_h = tw + 18, th + 12
        draw.rectangle([x0 + 6, y0 + 6, x0 + 6 + chip_w, y0 + 6 + chip_h],
                      fill=(255, 255, 255, 225), outline=panel_color + (255,), width=2)
        draw.text((x0 + 15, y0 + 9), label, font=font, fill=(30, 41, 59, 255))

    for crease in spec["creases"]:
        p0, p1 = crease["p0"], crease["p1"]
        draw.line([tuple(p0), tuple(p1)], fill=crease_color + (235,), width=4)
        mx, my = (p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2
        font = load_font(20, bold=True)
        text = crease["id"]
        box = draw.textbbox((0, 0), text, font=font)
        tw, th = box[2] - box[0], box[3] - box[1]
        draw.rectangle([mx - tw / 2 - 5, my - th / 2 - 4, mx + tw / 2 + 5, my + th / 2 + 4],
                      fill=(255, 255, 255, 220))
        draw.text((mx - tw / 2, my - th / 2 - 1), text, font=font, fill=crease_color + (255,))

    kind_colors = {
        "cross_crease": _color(cfg, "cross_region", "#0891b2"),
        "near_crease": _color(cfg, "near_region", "#ca8a04"),
        "corner_press": _color(cfg, "corner_region", "#c026d3"),
        "plain": _color(cfg, "plain_region", "#64748b"),
    }
    for region in spec["art_regions"]:
        color = kind_colors.get(region.get("kind", "plain"), (100, 116, 139))
        is_sel = selected_reg and (selected_reg.startswith(region["id"]))
        width = 7 if is_sel else 4
        _draw_shape_outline(draw, region, color + (255,), width=width)
        rb = _shape_bbox(region)
        draw.text((rb[0] + 4, rb[1] - 26), region["id"], font=load_font(20, bold=True),
                  fill=color + (255,))

    for defect in defects:
        if defect["class"] == "residual" and defect.get("region_kind") == "mark":
            mark = next((m for m in spec["marks"] if m["id"] == defect["region_id"]), None)
            if mark:
                x, y = mark["xy"]
                color = _color(cfg, "residual", "#8b5cf6")
                draw.ellipse([x - 22, y - 22, x + 22, y + 22], outline=color + (255,), width=5)

    composed = Image.alpha_composite(base, overlay).convert("RGB")
    meta = {"canvas_size": (canvas["width"], canvas["height"]),
            "panel_rects": {p["id"]: list(p["bbox"]) for p in spec["panels"]}}
    if target_size:
        tw, th, _ = _fit_size(composed.width, composed.height, target_size[0], target_size[1])
        composed = composed.resize((tw, th), Image.LANCZOS)
        meta["display_size"] = (tw, th)
    return composed, meta


# ---------------------------------------------------------------------------
# Center: folded deformed preview contact sheet
# ---------------------------------------------------------------------------

def render_contact_sheet(panels: Dict[str, Dict[str, Any]], spec: Dict[str, Any],
                         cfg: Dict[str, Any], selected_panel: Optional[str] = None,
                         target_width: int = 1500) -> Tuple[Image.Image, Dict[str, Any]]:
    panel_order = [p["id"] for p in spec["panels"]]
    cols = 4
    cell_w = 392
    label_h = 42
    info_h = 46
    pad = 18
    rows = (len(panel_order) + cols - 1) // cols
    sheet_w = cols * cell_w + (cols + 1) * pad
    cell_h = 360
    sheet_h = rows * (cell_h + pad) + pad + 70
    sheet = Image.new("RGB", (sheet_w, sheet_h), (241, 245, 249))
    draw = ImageDraw.Draw(sheet)
    font_title = load_font(26, bold=True)
    font_label = load_font(20, bold=True)
    font_small = load_font(16)
    draw.text((pad, 14), "折叠后图案形变预览（按折痕基准逐面板映射 + 跨折痕局部弯曲）",
              font=font_title, fill=(15, 23, 42))
    tile_rects: Dict[str, List[int]] = {}

    for index, pid in enumerate(panel_order):
        row, col = divmod(index, cols)
        cx = pad + col * (cell_w + pad)
        cy = 70 + pad + row * (cell_h + pad)
        result = panels.get(pid)
        is_sel = pid == selected_panel
        border = (234, 179, 8) if is_sel else (148, 163, 184)
        draw.rounded_rectangle([cx, cy, cx + cell_w, cy + cell_h], radius=14,
                               fill=(255, 255, 255), outline=border, width=5 if is_sel else 2)
        draw.text((cx + 12, cy + 8),
                  f"{pid} {result.get('panel_name', '') if result else ''}",
                  font=font_label, fill=(15, 23, 42))
        if result and result.get("preview_image") is not None:
            tile = result["preview_image"]
            max_tw = cell_w - 24
            max_th = cell_h - label_h - info_h - 12
            scale = min(max_tw / tile.width, max_th / tile.height)
            tw, th = max(1, int(tile.width * scale)), max(1, int(tile.height * scale))
            tile_resized = tile.resize((tw, th), Image.LANCZOS)
            tx = cx + (cell_w - tw) // 2
            ty = cy + label_h + 6 + (max_th - th) // 2
            sheet.paste(tile_resized, (tx, ty), tile_resized)
            tile_rects[pid] = [cx, cy, cx + cell_w, cy + cell_h]
            summ = result.get("summary", {})
            line1 = (f"基准 {result.get('base_crease_id')}   最大偏移 "
                     f"{summ.get('max_abs_offset_px', 0)}px")
            line2 = (f"拉伸偏差 {summ.get('max_stretch_deviation', 0)}   "
                     f"标记残差 {summ.get('max_mark_residual_px', 0)}px")
            draw.text((cx + 12, cy + cell_h - info_h + 4), line1,
                      font=font_small, fill=(71, 85, 105))
            draw.text((cx + 12, cy + cell_h - info_h + 24), line2,
                      font=font_small, fill=(71, 85, 105))
        else:
            draw.text((cx + 20, cy + 120), "无预览（未计算）", font=font_label, fill=(100, 116, 139))
            tile_rects[pid] = [cx, cy, cx + cell_w, cy + cell_h]

    meta = {"tile_rects": tile_rects, "sheet_size": sheet.size}
    if target_width and sheet.width > target_width:
        scale = target_width / sheet.width
        new_size = (target_width, int(sheet.height * scale))
        sheet = sheet.resize(new_size, Image.LANCZOS)
        meta["display_scale"] = scale
        meta["display_tile_rects"] = {
            pid: [int(v * scale) for v in box] for pid, box in tile_rects.items()}
    else:
        meta["display_scale"] = 1.0
        meta["display_tile_rects"] = tile_rects
    return sheet, meta


# ---------------------------------------------------------------------------
# Right: color-coded diagnosis board
# ---------------------------------------------------------------------------

def render_board_view(spec: Dict[str, Any], cfg: Dict[str, Any],
                      defects: Optional[List[Dict[str, Any]]] = None,
                      selected_panel: Optional[str] = None,
                      selected_reg: Optional[str] = None,
                      target_size: Optional[Tuple[int, int]] = None) -> Tuple[Image.Image, Dict[str, Any]]:
    defects = defects or []
    class_map = _defect_class_map(defects)
    board_w, board_h = 1500, 1050
    board = Image.new("RGB", (board_w, board_h), (248, 250, 252))
    draw = ImageDraw.Draw(board)
    font_title = load_font(30, bold=True)
    font = load_font(20)
    font_b = load_font(22, bold=True)
    draw.text((30, 22), "错位诊断视图 —— 按容差类别着色", font=font_title, fill=(15, 23, 42))

    colors = {
        "offset": _color(cfg, "offset", "#e5484d"),
        "stretch": _color(cfg, "stretch", "#f5a623"),
        "residual": _color(cfg, "residual", "#8b5cf6"),
        "panel": _color(cfg, "panel_edge", "#3b82f6"),
        "crease": _color(cfg, "crease", "#dc2626"),
    }
    legend_x = 30
    legend_y = 72
    for key, label in (("offset", "偏移超差"), ("stretch", "拉伸超差"), ("residual", "定位残差超差")):
        draw.rounded_rectangle([legend_x, legend_y, legend_x + 26, legend_y + 26], radius=6,
                               fill=colors[key])
        draw.text((legend_x + 34, legend_y + 1), label, font=font_b, fill=(30, 41, 59))
        legend_x += 300

    # Scale the dieline layout into the board area.
    canvas = spec["canvas"]
    area = (30, 120, board_w - 30, board_h - 150)
    scale = min((area[2] - area[0]) / canvas["width"], (area[3] - area[1]) / canvas["height"])
    off_x = area[0] + ((area[2] - area[0]) - canvas["width"] * scale) / 2
    off_y = area[1] + ((area[3] - area[1]) - canvas["height"] * scale) / 2

    def tr(x, y):
        return (off_x + x * scale, off_y + y * scale)

    panel_rects: Dict[str, List[int]] = {}
    for panel in spec["panels"]:
        x0, y0, x1, y1 = panel["bbox"]
        px0, py0 = tr(x0, y0)
        px1, py1 = tr(x1, y1)
        is_sel = panel["id"] == selected_panel
        fill = _hex_to_rgb(panel.get("tint", "#ffffff"))
        draw.rectangle([px0, py0, px1, py1], fill=fill + (255,),
                       outline=(250, 204, 21) if is_sel else colors["panel"],
                       width=6 if is_sel else 2)
        panel_rects[panel["id"]] = [int(px0), int(py0), int(px1), int(py1)]
        draw.text((px0 + 4, py0 + 2), panel["id"], font=font_b, fill=(30, 41, 59))

    for crease in spec["creases"]:
        (x0, y0), (x1, y1) = crease["p0"], crease["p1"]
        draw.line([tr(x0, y0), tr(x1, y1)], fill=colors["crease"], width=3)

    # Region overlays colored by triggered tolerance class.
    region_hit: Dict[str, List[int]] = {}
    for region in spec["art_regions"]:
        rb = _shape_bbox(region)
        # Find defects attached to this region's registrations.
        related = [d for d in defects if d.get("region_id") == region["id"]]
        classes = {d["class"] for d in related}
        if not classes:
            outline = _kind_color(cfg, region.get("kind", "plain"))
            tshape = _transform_shape(region["shape"], scale, off_x, off_y)
            _draw_shape_outline(draw, {"shape": tshape}, outline + (255,), width=3)
        else:
            # draw one colored outline per class (stacked offsets) + fill tint
            for i, cls in enumerate(sorted(classes)):
                col = colors[cls]
                tshape = _transform_shape(region["shape"], scale, off_x, off_y, expand=i * 5)
                _draw_shape_outline(draw, {"shape": tshape}, col + (255,), width=5)
            outline = colors[sorted(classes)[0]]
        (rx0, ry0) = tr(rb[0], rb[1])
        (rx1, ry1) = tr(rb[2], rb[3])
        region_hit[region["id"]] = [int(rx0), int(ry0), int(rx1), int(ry1)]
        label = region["id"]
        draw.text((rx0, max(ry0 - 26, 120)), label, font=font_b, fill=outline + (255,))

    # Residual marks as purple crosses.
    for defect in defects:
        if defect["class"] == "residual" and defect.get("region_kind") == "mark":
            mark = next((m for m in spec["marks"] if m["id"] == defect["region_id"]), None)
            if mark:
                mx, my = tr(mark["xy"][0], mark["xy"][1])
                r = 12
                draw.ellipse([mx - r, my - r, mx + r, my + r], outline=colors["residual"], width=4)
                draw.line([(mx - 18, my), (mx + 18, my)], fill=colors["residual"], width=3)
                draw.line([(mx, my - 18), (mx, my + 18)], fill=colors["residual"], width=3)

    # Footer summary.
    counts = {"offset": 0, "stretch": 0, "residual": 0}
    for d in defects:
        counts[d["class"]] = counts.get(d["class"], 0) + 1
    footer = (f"错位项合计 {len(defects)} ｜ 偏移 {counts['offset']}  拉伸 {counts['stretch']}  "
              f"残差 {counts['residual']} ｜ 黄色框=当前选中面板")
    draw.text((30, board_h - 46), footer, font=font_b, fill=(30, 41, 59))

    meta = {"panel_rects": panel_rects, "region_rects": region_hit,
            "board_size": board.size, "diagram_scale": scale}
    if target_size:
        tw, th, _ = _fit_size(board_w, board_h, target_size[0], target_size[1])
        board = board.resize((tw, th), Image.LANCZOS)
        meta["display_size"] = (tw, th)
        ds = tw / board_w
        meta["display_panel_rects"] = {k: [int(v * ds) for v in box] for k, box in panel_rects.items()}
        meta["display_region_rects"] = {k: [int(v * ds) for v in box] for k, box in region_hit.items()}
    else:
        meta["display_size"] = board.size
        meta["display_panel_rects"] = panel_rects
        meta["display_region_rects"] = region_hit
    return board, meta


def _kind_color(cfg, kind):
    key = {"cross_crease": "cross_region", "near_crease": "near_region",
           "corner_press": "corner_region", "plain": "plain_region"}.get(kind, "plain_region")
    return _color(cfg, key, "#64748b")


def _hex_to_rgb(value: str) -> Tuple[int, int, int]:
    value = value.lstrip("#")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]
