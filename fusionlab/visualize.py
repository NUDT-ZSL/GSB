"""可视化图层导出（Pillow）。

所有图像均消费同一次 ``pipeline.run_pipeline`` 产生的内存数组：
- ``fused_base.png``：平滑权重逐级重构的融合底图；
- ``weight_map_l0.png``：第 0 级逐像素声学权重热力图；
- ``overlay_combined.png``：融合底图 + 权重热力层 + 标注边缘 + 偏差位置/方向；
- ``overlay_deviations.png`` / ``overlay_weight.png``：分项图层；
- ``overview_comparison.png``：可见光 / 伪彩 / 朴素平均 / 原始权重融合 /
  平滑权重融合 / 权重图六联对照。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Sequence

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .filters import WEIGHT_COLORMAP, apply_colormap
from .fuse import to_uint8


def _font(size: int = 14) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for candidate in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ):
        try:
            return ImageFont.truetype(candidate, size)
        except Exception:
            continue
    return ImageFont.load_default()


def save_uint8_png(array_uint8: np.ndarray, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(np.asarray(array_uint8, dtype=np.uint8), mode=_mode(array_uint8)).save(path)


def _mode(array: np.ndarray) -> str:
    if array.ndim == 2:
        return "L"
    if array.shape[2] == 3:
        return "RGB"
    if array.shape[2] == 4:
        return "RGBA"
    raise ValueError(f"无法确定图像模式: shape={array.shape}")


def save_gray_png(values01: np.ndarray, path: Path) -> None:
    save_uint8_png((np.clip(values01, 0, 1) * 255 + 0.5).astype(np.uint8), path)


def save_weight_png(weight: np.ndarray, path: Path) -> None:
    color = apply_colormap(weight, WEIGHT_COLORMAP)
    save_uint8_png(color, path)


def _resize_rgb(array_uint8: np.ndarray, size: int) -> Image.Image:
    return Image.fromarray(array_uint8, mode="RGB").resize((size, size), Image.BILINEAR)


def _resize_mask(mask: np.ndarray, size: int) -> np.ndarray:
    return np.asarray(
        Image.fromarray(mask.astype(np.uint8) * 255, mode="L").resize((size, size), Image.NEAREST),
        dtype=bool,
    )


def draw_overlay(
    fused_rgb01: np.ndarray,
    weight_l0: np.ndarray | None,
    deviation_records: Sequence[Dict[str, Any]],
    edge_mask: np.ndarray | None,
    path: Path,
    scale: int = 2,
    show_weight: bool = True,
    show_deviations: bool = True,
    title: str = "",
) -> None:
    n = fused_rgb01.shape[0]
    big = n * scale
    base = _resize_rgb(to_uint8(fused_rgb01), big)
    canvas = base.convert("RGB")

    if show_weight and weight_l0 is not None:
        heat_small = apply_colormap(weight_l0, WEIGHT_COLORMAP)
        heat = Image.fromarray(heat_small, mode="RGB").resize((big, big), Image.BILINEAR)
        canvas = Image.blend(canvas, heat, 0.40)

    draw = ImageDraw.Draw(canvas, "RGBA")

    if edge_mask is not None:
        edge_big = _resize_mask(edge_mask, big)
        arr = np.asarray(canvas).copy()
        arr[edge_big] = (0, 255, 0)
        canvas = Image.fromarray(arr, mode="RGB")
        draw = ImageDraw.Draw(canvas, "RGBA")

    if show_deviations:
        ordered = sorted(deviation_records, key=lambda r: -r["magnitude_px"])
        labeled = [r for r in ordered if r.get("resolved", True)][:6]
        labeled_ids = {id(r) for r in labeled}
        font = _font(12)
        for record in deviation_records:
            ax, ay = record["annot_x"] * scale, record["annot_y"] * scale
            fx, fy = record["fused_x"] * scale, record["fused_y"] * scale
            out_of_tol = record.get("is_out_of_tolerance", record["magnitude_px"] > 2.0)
            resolved = record.get("resolved", True)
            if not resolved:
                marker_color = (255, 165, 0, 255)  # 剖面搜索边界/拐角歧义
            elif out_of_tol:
                marker_color = (255, 60, 60, 255)  # 可信且超出像素容差
            else:
                marker_color = (0, 230, 255, 255)   # 容差内偏差
            line_color = (255, 230, 0, 230)
            if record["magnitude_px"] >= 0.75:
                draw.line([(ax, ay), (fx, fy)], fill=line_color, width=max(1, scale // 2))
            radius = 4 if scale <= 1 else 5
            draw.ellipse([fx - radius, fy - radius, fx + radius, fy + radius],
                         outline=marker_color, width=2)
            draw.ellipse([ax - 2, ay - 2, ax + 2, ay + 2], fill=(0, 255, 0, 255))
            if id(record) in labeled_ids:
                label = record["segment_id"].replace("dome_tank.", "dome.")
                draw.text((fx + 6, fy - 8), label, fill=(255, 255, 255, 255), font=font,
                          stroke_width=2, stroke_fill=(0, 0, 0, 255))

    # 图例条放在图像下方独立区域，避免遮挡设施底部结构
    legend_lines = [
        "green = annotated structure edge",
        "cyan circle = deviation <= tolerance",
        "red circle = confident deviation > tolerance",
        "orange circle = profile unresolved (junction/boundary)",
        "yellow vector = edge shift (annot -> fused)",
    ]
    if show_weight:
        legend_lines.append("heat = acoustic weight w_a (blue visible -> red acoustic)")
    font = _font(13)
    bar_height = 20 * len(legend_lines) + (24 if title else 8)
    bar_height += 10
    sheet = Image.new("RGB", (big, big + bar_height), (12, 12, 16))
    sheet.paste(canvas.convert("RGB"), (0, 0))
    draw = ImageDraw.Draw(sheet, "RGB")
    y = big + 6
    if title:
        draw.text((8, y), title, fill=(255, 255, 255), font=_font(15))
        y += 22
    for line in legend_lines:
        draw.text((8, y), line, fill=(235, 235, 235), font=font)
        y += 20

    path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(path)


def export_overview(
    visible: np.ndarray,
    acoustic_rgb: np.ndarray,
    naive_base: np.ndarray,
    fused_raw: np.ndarray,
    fused_smooth: np.ndarray,
    weight_l0: np.ndarray,
    path: Path,
) -> None:
    """六联对照总览图（带英文标签条，避免中文字体缺失）。"""
    n = visible.shape[0]
    cell = n
    header = 30
    panels = [
        ("1 Visible (soft gray)", to_uint8(np.repeat(visible[..., None], 3, axis=2))),
        ("2 Acoustic pseudo-color (low-res)", np.asarray(acoustic_rgb, dtype=np.uint8)),
        ("3 Naive 0.5 average (halo)", to_uint8(naive_base)),
        ("4 Fusion raw weights", to_uint8(fused_raw)),
        ("5 Fusion smoothed weights", to_uint8(fused_smooth)),
        ("6 Weight w_a (red=acoustic)", apply_colormap(weight_l0, WEIGHT_COLORMAP)),
    ]
    cols, rows = 3, 2
    sheet = Image.new("RGB", (cols * cell, rows * (cell + header)), (24, 24, 28))
    draw = ImageDraw.Draw(sheet)
    font = _font(14)
    for index, (label, image_array) in enumerate(panels):
        col = index % cols
        row = index // cols
        x0 = col * cell
        y0 = row * (cell + header)
        panel = Image.fromarray(image_array, mode="RGB").resize((cell, cell), Image.BILINEAR)
        sheet.paste(panel, (x0, y0 + header))
        draw.text((x0 + 6, y0 + 7), label, fill=(255, 255, 255), font=font)
        draw.rectangle([x0, y0 + header, x0 + cell - 1, y0 + header + cell - 1],
                       outline=(90, 90, 100), width=1)
    path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(path)


def export_input_assets(scene: Any, out_dir: Path) -> Dict[str, Path]:
    inputs = out_dir / "inputs"
    paths: Dict[str, Path] = {}
    paths["visible_png"] = inputs / "visible.png"
    save_gray_png(scene.visible, paths["visible_png"])
    paths["acoustic_pseudocolor_png"] = inputs / "acoustic_pseudocolor.png"
    save_uint8_png(scene.acoustic_rgb, paths["acoustic_pseudocolor_png"])
    paths["acoustic_intensity_png"] = inputs / "acoustic_intensity.png"
    save_gray_png(scene.acoustic_intensity, paths["acoustic_intensity_png"])
    paths["acoustic_lowres_png"] = inputs / "acoustic_lowres.png"
    save_uint8_png(scene.acoustic_rgb_lowres, paths["acoustic_lowres_png"])
    edge_rgb = np.zeros((scene.size, scene.size, 3), dtype=np.uint8)
    edge_rgb[scene.edge_mask] = (0, 255, 0)
    paths["edge_annotation_png"] = inputs / "edge_annotation.png"
    save_uint8_png(edge_rgb, paths["edge_annotation_png"])
    anomaly_base = to_uint8(np.repeat(scene.acoustic_intensity[..., None], 3, axis=2))
    overlay = anomaly_base.copy()
    overlay[scene.anomaly_mask] = (
        0.55 * overlay[scene.anomaly_mask] + 0.45 * np.array([255, 40, 40])
    ).astype(np.uint8)
    paths["anomaly_truth_png"] = inputs / "anomaly_truth.png"
    save_uint8_png(overlay, paths["anomaly_truth_png"])
    return paths
