"""Text and dependency-free PNG diagnostic views."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Iterable

from .geometry import point_in_polygon
from .raster import Canvas, Color, color_tuple

UNIT_PALETTE: list[Color] = [
    (214, 78, 66),
    (236, 152, 54),
    (72, 150, 196),
    (88, 172, 112),
    (151, 103, 186),
    (216, 108, 164),
    (108, 112, 112),
    (198, 178, 58),
    (48, 132, 128),
    (122, 86, 58),
]

BREAK_COLOR: Color = (184, 25, 38)
GRID_COLOR: Color = (210, 214, 218)
TEXT_COLOR: Color = (35, 40, 46)
FAINT_TEXT: Color = (90, 98, 106)


def _litho_map(dataset: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        item["code"]: item
        for item in dataset.get("lithologies", [])
        if isinstance(item, dict) and "code" in item
    }


def _active_columns(report: dict[str, Any], include_isolated: bool = True) -> list[dict[str, Any]]:
    columns = [column for column in report["standardized_columns"] if not column["quarantined"]]
    if not include_isolated:
        columns = [column for column in columns if not column["isolated"]]
    return sorted(columns, key=lambda column: (float(column["x"]), float(column["y"]), column["hole_id"]))


def _layer_at(column: dict[str, Any], depth: float) -> dict[str, Any] | None:
    for layer in column["layers"]:
        if float(layer["top"]) <= depth < float(layer["bottom"]):
            return layer
    if column["layers"] and abs(depth - float(column["layers"][-1]["bottom"])) < 1e-9:
        return column["layers"][-1]
    return None


def _max_depth(report: dict[str, Any]) -> float:
    depths = [
        float(layer["bottom"])
        for column in report["standardized_columns"]
        for layer in column["layers"]
    ]
    return max(depths, default=1.0)


def _legend(dataset: dict[str, Any], report: dict[str, Any], include_t: bool = True) -> list[str]:
    lithologies = _litho_map(dataset)
    lines = ["图例："]
    for code in sorted(lithologies):
        item = lithologies[code]
        lines.append(f"  {item.get('glyph', code[0])} = {code} {item.get('name', '')}")
    if include_t:
        lines.append("  T = 保留的尖灭楔形（三角形尖端）")
    lines.append(
        "隔离钻孔（不参与剖面）："
        + (", ".join(report["summary"]["quarantined_holes"]) or "无")
    )
    lines.append(
        "孤立单孔（仅地层柱）："
        + (", ".join(report["summary"]["isolated_holes"]) or "无")
    )
    lines.append(
        f"断裂点：{len(report['pair_validations'])} 个孔对，"
        f"{sum(len(pair['breaks']) for pair in report['pair_validations'])} 处；X=断裂高亮"
    )
    return lines


def _hole_header(columns: list[dict[str, Any]], slot_width: int = 12) -> list[str]:
    first = "    " + "".join(f"{column['hole_id']:>{slot_width}}" for column in columns)
    second = "    " + "".join(f"{'x=' + str(column['x']):>{slot_width}}" for column in columns)
    return [first.rstrip(), second.rstrip(), "-" * len(first.rstrip())]


def render_column_text(report: dict[str, Any], dataset: dict[str, Any], depth_step: float = 0.5) -> str:
    lithologies = _litho_map(dataset)
    columns = _active_columns(report, include_isolated=True)
    lines = ["钻孔地层柱视图", *_hole_header(columns)]
    max_depth = _max_depth(report)
    row_count = int(math.ceil(max_depth / depth_step))
    for row in range(row_count + 1):
        depth = row * depth_step
        cells = []
        for column in columns:
            layer = _layer_at(column, depth + depth_step / 2.0)
            glyph = " "
            if layer:
                glyph = lithologies.get(layer["litho"], {}).get("glyph", layer["litho"][0])
            cells.append(f"{glyph:^{12}}")
        lines.append(f"{depth:5.1f}m |" + "".join(cells).rstrip())
    lines.append("")
    lines.extend(_legend(dataset, report, include_t=False))
    return "\n".join(lines) + "\n"


def _section_geometry(report: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    polygons = [polygon for polygon in report["polygons"]]
    wedges = [wedge for wedge in report["wedges"] if wedge["status"] == "KEPT"]
    return polygons, wedges


def _render_matrix(
    report: dict[str, Any],
    dataset: dict[str, Any],
    *,
    unit_mode: bool,
) -> tuple[list[str], list[dict[str, Any]]]:
    columns = _active_columns(report, include_isolated=False)
    if len(columns) < 2:
        return ["剖面需要至少两个未隔离且有邻居的钻孔。"], columns
    min_x = min(float(column["x"]) for column in columns)
    max_x = max(float(column["x"]) for column in columns)
    if max_x - min_x < 1e-9:
        return ["所有剖面钻孔的 X 坐标相同，无法形成二维断面。"], columns
    width = 96
    depth_step = 0.5
    max_depth = _max_depth(report)
    rows = int(math.ceil(max_depth / depth_step))
    lithologies = _litho_map(dataset)
    polygons, wedges = _section_geometry(report)

    unit_for_node: dict[str, str] = {}
    for unit in report["connected_units"]:
        for node_id in unit["polygon_ids"] + unit["wedge_ids"]:
            unit_for_node[node_id] = unit["unit_id"]

    matrix: list[list[str]] = []
    for row in range(rows):
        depth = (row + 0.5) * depth_step
        line: list[str] = []
        for column_index in range(width):
            x = min_x + (max_x - min_x) * column_index / (width - 1)
            glyph = " "
            found_node = None
            for polygon in polygons:
                if point_in_polygon((x, depth), polygon["vertices"]):
                    found_node = polygon
                    break
            if found_node is None:
                for wedge in wedges:
                    if point_in_polygon((x, depth), wedge["vertices"]):
                        found_node = wedge
                        break
            if found_node is not None:
                if unit_mode:
                    unit_id = unit_for_node.get(found_node.get("polygon_id") or found_node.get("wedge_id"), "?")
                    glyph = unit_id[-1]
                elif "wedge_id" in found_node:
                    glyph = "T"
                else:
                    glyph = lithologies.get(found_node["litho_a"], {}).get(
                        "glyph", found_node["litho_a"][0]
                    )
            line.append(glyph)
        matrix.append(line)

    column_x = {column["hole_id"]: float(column["x"]) for column in columns}

    def character_position(x: float) -> int:
        return int(round((x - min_x) / (max_x - min_x) * (width - 1)))

    for pair_validation in report["pair_validations"]:
        pair = pair_validation["pair"]
        if pair[0] not in column_x or pair[1] not in column_x:
            continue
        left_char = character_position(column_x[pair[0]])
        right_char = character_position(column_x[pair[1]])
        for item in pair_validation["breaks"]:
            mark_depth = item.get("mark_depth")
            if mark_depth is None or item.get("code") not in {"W4001_BREAK_LITHO", "W4002_BREAK_DEPTH"}:
                continue
            row = min(rows - 1, max(0, int(float(mark_depth) / depth_step)))
            low, high = sorted((left_char, right_char))
            for column_index in range(max(0, low + 1), min(width - 1, high)):
                matrix[row][column_index] = "X"

    output: list[str] = []
    for row, line in enumerate(matrix):
        depth = row * depth_step
        output.append(f"{depth:5.1f}m |" + "".join(line) + "|")
    return output, columns


def render_section_text(report: dict[str, Any], dataset: dict[str, Any]) -> str:
    matrix, columns = _render_matrix(report, dataset, unit_mode=False)
    title = "多边形缝合视图（X=断裂点，T=尖灭楔形）"
    lines = [title, *_hole_header(columns), *matrix]
    lines.append("")
    lines.append("逐孔对错位与断裂：")
    for pair in report["pair_validations"]:
        break_text = "; ".join(
            item.get("message", "")
            for item in pair["breaks"]
        )
        lines.append(
            f"  {pair['pair'][0]}-{pair['pair'][1]} | 匹配 {pair['matched_layers']} 层"
            f" | 最大界面差 {pair['max_abs_depth_delta']:.3f}m"
            + (f" | {break_text}" if break_text else " | 无断裂")
        )
    lines.append("")
    lines.extend(_legend(dataset, report, include_t=True))
    return "\n".join(lines) + "\n"


def render_unit_text(report: dict[str, Any], dataset: dict[str, Any]) -> str:
    matrix, columns = _render_matrix(report, dataset, unit_mode=True)
    lines = ["连通单元视图（数字=单元编号末位）", *_hole_header(columns), *matrix]
    lines.append("")
    lines.append("连通单元成员与路径：")
    for unit in report["connected_units"]:
        paths = " / ".join(">".join(path) for path in unit["multi_hop_paths"][-2:])
        lines.append(
            f"  {unit['unit_id']} | 岩性 {','.join(unit['lithologies'])}"
            f" | 多边形 {len(unit['polygon_ids'])} | 楔形 {len(unit['wedge_ids'])}"
            f" | 多跳路径 {paths}"
        )
    lines.append("")
    lines.extend(_legend(dataset, report, include_t=True))
    return "\n".join(lines) + "\n"


def render_text(report: dict[str, Any], dataset: dict[str, Any], view: str) -> str:
    if view == "column":
        return render_column_text(report, dataset)
    if view == "section":
        return render_section_text(report, dataset)
    if view == "unit":
        return render_unit_text(report, dataset)
    raise ValueError(f"unknown view: {view}")


def _plot_transform(
    columns: list[dict[str, Any]],
    max_depth: float,
    plot: tuple[int, int, int, int],
) -> tuple[Any, Any]:
    left, top, right, bottom = plot
    if len(columns) >= 2:
        min_x = min(float(column["x"]) for column in columns)
        max_x = max(float(column["x"]) for column in columns)
    else:
        min_x = float(columns[0]["x"]) - 1.0
        max_x = float(columns[0]["x"]) + 1.0
    if max_x - min_x < 1e-9:
        max_x = min_x + 1.0

    def tx(x: float) -> float:
        return left + (float(x) - min_x) * (right - left) / (max_x - min_x)

    def ty(depth: float) -> float:
        return top + float(depth) * (bottom - top) / max(max_depth, 1.0)

    return tx, ty


def _draw_frame(canvas: Canvas, title: str, subtitle: str, plot: tuple[int, int, int, int]) -> None:
    canvas.rect(0, 0, canvas.width - 1, canvas.height - 1, (245, 246, 248), fill=True, width=1)
    canvas.text(28, 24, title, TEXT_COLOR, 2)
    canvas.text(28, 50, subtitle, FAINT_TEXT, 1)
    left, top, right, bottom = plot
    canvas.rect(left, top, right, bottom, (255, 255, 255), fill=True, width=1)
    canvas.line(left, bottom, right, bottom, GRID_COLOR, 1)


def _draw_legend(canvas: Canvas, report: dict[str, Any], dataset: dict[str, Any], x: int, y: int) -> None:
    lithologies = _litho_map(dataset)
    cursor = y
    for code in sorted(lithologies):
        color = color_tuple(lithologies[code].get("color", [180, 180, 180]))
        canvas.rect(x, cursor, x + 22, cursor + 12, color, fill=True)
        canvas.rect(x, cursor, x + 22, cursor + 12, TEXT_COLOR, fill=False, width=1)
        canvas.text(x + 30, cursor + 3, code, TEXT_COLOR, 1)
        cursor += 20
    canvas.marker(x + 10, cursor + 6, BREAK_COLOR, 5)
    canvas.text(x + 30, cursor + 3, "BREAK", BREAK_COLOR, 1)
    canvas.text(x, cursor + 24, "Q: " + ",".join(report["summary"]["quarantined_holes"]), FAINT_TEXT, 1)
    canvas.text(x, cursor + 36, "I: " + ",".join(report["summary"]["isolated_holes"]), FAINT_TEXT, 1)


def _draw_unit_legend(canvas: Canvas, report: dict[str, Any], x: int, y: int) -> None:
    cursor = y
    for unit_index, unit in enumerate(report["connected_units"]):
        color = UNIT_PALETTE[unit_index % len(UNIT_PALETTE)]
        canvas.rect(x, cursor, x + 22, cursor + 12, color, fill=True)
        canvas.rect(x, cursor, x + 22, cursor + 12, TEXT_COLOR, fill=False, width=1)
        canvas.text(x + 30, cursor + 3, f"{unit['unit_id']} {','.join(unit['lithologies'])}", TEXT_COLOR, 1)
        cursor += 20
    canvas.marker(x + 10, cursor + 6, BREAK_COLOR, 5)
    canvas.text(x + 30, cursor + 3, "BREAK", BREAK_COLOR, 1)


def _draw_depth_axis(canvas: Canvas, max_depth: float, plot: tuple[int, int, int, int], ty: Any) -> None:
    left, top, right, bottom = plot
    step = 2.0 if max_depth > 12 else 1.0
    depth = 0.0
    while depth <= max_depth + 1e-9:
        y = ty(depth)
        canvas.line(left - 8, y, left, y, GRID_COLOR, 1)
        text = f"{depth:g}"
        canvas.text(28, int(y) - 3, text, FAINT_TEXT, 1)
        depth += step


def render_column_png(report: dict[str, Any], dataset: dict[str, Any], path: str | Path) -> None:
    canvas = Canvas(1400, 760)
    plot = (165, 110, 1030, 690)
    _draw_frame(canvas, "BOREHOLE COLUMN VIEW", "standardized layers; quarantined holes excluded", plot)
    columns = _active_columns(report, include_isolated=True)
    max_depth = _max_depth(report)
    tx, ty = _plot_transform(columns, max_depth, plot)
    lithologies = _litho_map(dataset)
    left, top, right, bottom = plot
    _draw_depth_axis(canvas, max_depth, plot, ty)
    slot = (right - left) / max(1, len(columns))
    for index, column in enumerate(columns):
        center = left + (index + 0.5) * slot
        x0, x1 = center - 12, center + 12
        canvas.text(int(center - 15), top - 28, column["hole_id"], TEXT_COLOR, 1)
        for layer in column["layers"]:
            color = color_tuple(lithologies.get(layer["litho"], {}).get("color", [170, 170, 170]))
            y0, y1 = ty(layer["top"]), ty(layer["bottom"])
            canvas.rect(x0, y0, x1, y1, color, fill=True)
            canvas.rect(x0, y0, x1, y1, TEXT_COLOR, fill=False, width=1)
            if y1 - y0 > 13:
                canvas.text(int(x0 + 3), int((y0 + y1) / 2 - 3), layer["litho"], TEXT_COLOR, 1)
    _draw_legend(canvas, report, dataset, 1080, 120)
    canvas.write_png(path)


def _draw_break_markers(canvas: Canvas, report: dict[str, Any], tx: Any, ty: Any, plot: tuple[int, int, int, int]) -> None:
    left, top, right, bottom = plot
    for pair in report["pair_validations"]:
        pair_holes = pair["pair"]
        columns = {
            column["hole_id"]: float(column["x"])
            for column in report["standardized_columns"]
        }
        if pair_holes[0] not in columns or pair_holes[1] not in columns:
            continue
        mid_x = (columns[pair_holes[0]] + columns[pair_holes[1]]) / 2.0
        for item in pair["breaks"]:
            mark_depth = item.get("mark_depth")
            if mark_depth is None:
                continue
            x = tx(mid_x)
            y = ty(mark_depth)
            canvas.marker(x, y, BREAK_COLOR, 5)


def render_section_png(report: dict[str, Any], dataset: dict[str, Any], path: str | Path, unit_mode: bool = False) -> None:
    canvas = Canvas(1400, 760)
    plot = (165, 110, 1030, 690)
    title = "CONNECTED UNIT VIEW" if unit_mode else "STITCHED SECTION VIEW"
    subtitle = (
        "shared unit colour; red X marks an interface break"
        if unit_mode
        else "layer polygons; red X marks an interface break"
    )
    _draw_frame(canvas, title, subtitle, plot)
    columns = _active_columns(report, include_isolated=False)
    if len(columns) < 2:
        canvas.text(190, 200, "NOT ENOUGH ACTIVE HOLES FOR A SECTION", BREAK_COLOR, 1)
        if unit_mode:
            _draw_unit_legend(canvas, report, 1080, 120)
        else:
            _draw_legend(canvas, report, dataset, 1080, 120)
        canvas.write_png(path)
        return
    max_depth = _max_depth(report)
    tx, ty = _plot_transform(columns, max_depth, plot)
    lithologies = _litho_map(dataset)
    left, top, right, bottom = plot
    _draw_depth_axis(canvas, max_depth, plot, ty)
    unit_for_node: dict[str, int] = {}
    for unit_index, unit in enumerate(report["connected_units"]):
        for node_id in unit["polygon_ids"] + unit["wedge_ids"]:
            unit_for_node[node_id] = unit_index

    polygons, wedges = _section_geometry(report)
    for polygon in polygons:
        vertices = [(tx(point[0]), ty(point[1])) for point in polygon["vertices"]]
        color = (
            UNIT_PALETTE[unit_for_node.get(polygon["polygon_id"], 0) % len(UNIT_PALETTE)]
            if unit_mode
            else color_tuple(lithologies.get(polygon["litho_a"], {}).get("color", [180, 180, 180]))
        )
        canvas.polygon(vertices, color, outline=(48, 52, 58))
    for wedge in wedges:
        vertices = [(tx(point[0]), ty(point[1])) for point in wedge["vertices"]]
        color = (
            UNIT_PALETTE[unit_for_node.get(wedge["wedge_id"], 0) % len(UNIT_PALETTE)]
            if unit_mode
            else color_tuple(lithologies.get(wedge["litho"], {}).get("color", [180, 180, 180]))
        )
        canvas.polygon(vertices, color, outline=(48, 52, 58))

    for column in columns:
        x = tx(column["x"])
        canvas.line(x, top, x, bottom, (40, 44, 48), 1)
        canvas.text(int(x - 13), top - 26, column["hole_id"], TEXT_COLOR, 1)
    _draw_break_markers(canvas, report, tx, ty, plot)
    if unit_mode:
        _draw_unit_legend(canvas, report, 1080, 120)
    else:
        _draw_legend(canvas, report, dataset, 1080, 120)
    canvas.write_png(path)


def render_png(report: dict[str, Any], dataset: dict[str, Any], view: str, path: str | Path) -> None:
    if view == "column":
        render_column_png(report, dataset, path)
    elif view == "section":
        render_section_png(report, dataset, path, unit_mode=False)
    elif view == "unit":
        render_section_png(report, dataset, path, unit_mode=True)
    else:
        raise ValueError(f"unknown view: {view}")


def write_views(
    report: dict[str, Any],
    dataset: dict[str, Any],
    output_dir: str | Path,
    prefix: str,
    views: Iterable[str] = ("column", "section", "unit"),
    include_png: bool = True,
) -> list[Path]:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for view in views:
        text_path = output_dir / f"{prefix}_view_{view}.txt"
        text_path.write_text(render_text(report, dataset, view), encoding="utf-8")
        written.append(text_path)
        if include_png:
            png_path = output_dir / f"{prefix}_view_{view}.png"
            render_png(report, dataset, view, png_path)
            written.append(png_path)
    return written


__all__ = ["render_png", "render_text", "write_views"]
