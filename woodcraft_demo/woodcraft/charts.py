"""用 Pillow 绘制逐帧偏差曲线与步骤覆盖时间线（教师定位漂移用）。"""
from __future__ import annotations

import os
from typing import Any, Sequence

from PIL import Image, ImageDraw


def draw_deviation_curve(evaluation: dict[str, Any], out_path: str) -> str:
    curve = evaluation["curve"]
    tolerance = float(evaluation["tolerance_px"])
    width, height = 980, 420
    margin_l, margin_r, margin_t, margin_b = 64, 24, 40, 56
    plot_w = width - margin_l - margin_r
    plot_h = height - margin_t - margin_b
    n = len(curve)
    max_dev = max([row["deviation_px"] for row in curve] + [tolerance * 1.25, 1.0])

    image = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    draw.text((margin_l, 12), "Tool endpoint deviation per frame (px)", fill=(20, 20, 20))

    def x_of(i: int) -> float:
        return margin_l + (i / max(1, n - 1)) * plot_w

    def y_of(dev: float) -> float:
        return margin_t + plot_h - (dev / max_dev) * plot_h

    for grid in range(5):
        dev = max_dev * grid / 4
        y = y_of(dev)
        draw.line([(margin_l, y), (margin_l + plot_w, y)], fill=(232, 232, 232), width=1)
        draw.text((8, y - 7), f"{dev:.1f}", fill=(90, 90, 90))
    draw.line([(margin_l, margin_t), (margin_l, margin_t + plot_h), (margin_l + plot_w, margin_t + plot_h)],
              fill=(40, 40, 40), width=2)

    y_tol = y_of(tolerance)
    for x in range(margin_l, margin_l + plot_w, 10):
        draw.line([(x, y_tol), (min(x + 5, margin_l + plot_w), y_tol)], fill=(210, 60, 60), width=2)
    draw.text((margin_l + plot_w - 150, y_tol - 18), f"tolerance {tolerance:.0f}px", fill=(210, 60, 60))

    palette = [(31, 119, 180), (255, 127, 14), (44, 160, 44), (214, 39, 40),
               (148, 103, 189), (140, 86, 75), (23, 190, 207)]
    step_colors: dict[int, tuple[int, int, int]] = {}
    for rec in evaluation["per_step"]:
        step_colors[rec["step_no"]] = palette[(rec["step_no"] - 1) % len(palette)]

    for rec in evaluation["per_step"]:
        no = rec["step_no"]
        color = step_colors[no]
        rows = [r for r in curve if r["step_no"] == no]
        if not rows:
            continue
        points = [(x_of(r["frame_index"]), y_of(r["deviation_px"])) for r in rows]
        draw.line(points, fill=color, width=2)
        peak_idx = rec.get("max_frame_index")
        if peak_idx is not None:
            peak_row = curve[peak_idx]
            px, py = x_of(peak_idx), y_of(peak_row["deviation_px"])
            draw.ellipse([px - 5, py - 5, px + 5, py + 5], fill=(214, 39, 40), outline=(0, 0, 0))
            draw.text((px + 7, py - 16), f"step{no} max f{rec['max_frame_no']}", fill=(180, 30, 30))

    legend_x = margin_l + 6
    legend_y = margin_t + 4
    row_h = 18
    panel_h = len(evaluation["per_step"]) * row_h + 8
    draw.rectangle([legend_x - 6, legend_y - 4, legend_x + 236, legend_y + panel_h],
                   fill=(255, 255, 255), outline=(214, 214, 214))
    for rec in evaluation["per_step"]:
        no = rec["step_no"]
        color = step_colors[no]
        label_y = legend_y + (no - 1) * row_h
        draw.rectangle([legend_x, label_y, legend_x + 14, label_y + 11], fill=color)
        draw.text((legend_x + 20, label_y - 1), f"step {no} {rec.get('tool_id', '')}", fill=(40, 40, 40))

    draw.text((margin_l, height - 24), "frame index (global, 0-based; frame_no = index+1)", fill=(90, 90, 90))
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    image.save(out_path, format="PNG")
    return out_path


def draw_coverage_timeline(coverage: dict[str, Any], total_frames: int, out_path: str) -> str:
    width, height = 980, 120 + 46 * max(1, len(coverage["items"]))
    margin_l, margin_r, margin_t = 150, 40, 30
    plot_w = width - margin_l - margin_r
    image = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    draw.text((12, 8), "Step coverage timeline (frame intervals)", fill=(20, 20, 20))
    status_color = {
        "covered": (44, 160, 44),
        "missing": (214, 39, 40),
        "out_of_order": (255, 127, 14),
    }
    for i, item in enumerate(coverage["items"]):
        y = margin_t + i * 46
        draw.text((12, y + 8), f"step {item['step_no']} {item.get('tool_id', '')}", fill=(30, 30, 30))
        draw.rectangle([margin_l, y + 6, margin_l + plot_w, y + 34], outline=(210, 210, 210))
        color = status_color.get(item["status"], (120, 120, 120))
        if item["status"] == "missing":
            draw.text((margin_l + 8, y + 10), "MISSING — no frame interval", fill=color)
        else:
            x0 = margin_l + (item["start_frame_index"] / max(1, total_frames)) * plot_w
            x1 = margin_l + ((item["end_frame_index"] + 1) / max(1, total_frames)) * plot_w
            draw.rectangle([x0, y + 6, max(x0 + 4, x1), y + 34], fill=color)
            draw.text((min(x1 + 6, width - 150), y + 10),
                      f"f{item['start_frame_no']}-{item['end_frame_no']}", fill=(40, 40, 40))
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    image.save(out_path, format="PNG")
    return out_path
