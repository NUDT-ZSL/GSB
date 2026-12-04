"""诊断视图渲染：幅值谱标注、陷波掩码对照、布面修补叠加与总览仪表盘。"""

from __future__ import annotations

import os
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image, ImageDraw

from .imaging import find_cjk_font, gray_to_rgb, heatmap


COLOR_MAIN = (255, 70, 70)
COLOR_SYM = (90, 150, 255)
COLOR_HARM = (90, 230, 130)
COLOR_NOTCH = (255, 220, 60)
COLOR_MASK = (255, 60, 60)
COLOR_SEAM = (255, 255, 0)


def spectrum_base_rgb(mag_shifted: np.ndarray, gamma: float = 0.35) -> np.ndarray:
    """log 幅值谱归一化为灰度 RGB（暗背景亮谱线）。"""
    log_mag = np.log1p(np.asarray(mag_shifted, dtype=np.float64))
    scaled = log_mag / max(log_mag.max(), 1e-12)
    scaled = np.clip(scaled ** gamma, 0, 1)
    gray = (scaled * 255).astype(np.uint8)
    return gray_to_rgb(gray)


def _draw_marker(draw: ImageDraw.ImageDraw, cy: int, cx: int, color,
                 radius: int = 8, width: int = 2) -> None:
    draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius],
                 outline=color, width=width)
    draw.line([cx - radius - 4, cy, cx + radius + 4, cy], fill=color, width=1)
    draw.line([cx, cy - radius - 4, cx, cy + radius + 4], fill=color, width=1)


def _draw_tag(draw: ImageDraw.ImageDraw, cy: int, cx: int, text: str, color,
              font, image_size: Tuple[int, int], radius: int = 9,
              top_margin: int = 28) -> None:
    """在标记旁绘制带自适应黑底的紧凑标签，自动避开右/上边界。"""
    w, h = image_size
    text_w = draw.textlength(text, font=font)
    pad = 3
    box_w = int(text_w) + pad * 2
    box_h = 18
    if cx > w * 0.62:
        x1 = cx - radius - 6
        x0 = x1 - box_w
    else:
        x0 = cx + radius + 6
        x1 = x0 + box_w
    if cy < top_margin + 18:
        y0 = cy + radius + 4
        y1 = y0 + box_h
    else:
        y1 = cy - radius - 4
        y0 = y1 - box_h
    x0 = max(2, min(x0, w - box_w - 2))
    y0 = max(top_margin, min(y0, h - box_h - 2))
    y1 = y0 + box_h
    x1 = x0 + box_w
    draw.rectangle([x0, y0, x1, y1], fill=(0, 0, 0))
    draw.text((x0 + pad, y0 + 1), text, fill=color, font=font)


def render_spectrum(
    mag_shifted: np.ndarray,
    analysis: Dict,
    mask_shifted: Optional[np.ndarray] = None,
    radius_bins: Optional[float] = None,
    path: Optional[str] = None,
    title: str = "2D DFT 幅值谱（fftshift，log 幅度）",
) -> Image.Image:
    rgb = spectrum_base_rgb(mag_shifted)
    image = Image.fromarray(rgb, mode="RGB")
    draw = ImageDraw.Draw(image)
    font = find_cjk_font(15)
    title_font = find_cjk_font(20, bold=True)
    h, w = mag_shifted.shape

    if mask_shifted is not None:
        notch = mask_shifted == 0
        overlay = np.zeros_like(rgb)
        overlay[notch] = (60, 120, 255)
        blended = (0.55 * rgb + 0.45 * overlay).astype(np.uint8)
        image = Image.fromarray(blended, mode="RGB")
        draw = ImageDraw.Draw(image)

    dc_y, dc_x = analysis["dc_shifted_coord"]
    draw.ellipse([dc_x - 3, dc_y - 3, dc_x + 3, dc_y + 3], fill=(255, 255, 255))

    if radius_bins is not None:
        for cov in analysis.get("_notch_coverages", []):
            cy, cx = cov["center_shifted_yx"]
            r = int(round(radius_bins)) + 2
            draw.ellipse([cx - r, cy - r, cx + r, cy + r],
                         outline=COLOR_NOTCH, width=2)

    main = analysis.get("main_peak")
    if main:
        cy, cx = main["shifted_coord_yx"]
        _draw_marker(draw, cy, cx, COLOR_MAIN, radius=10, width=3)
        _draw_tag(draw, cy, cx, f"P 主峰({cy},{cx})", COLOR_MAIN, font, (w, h), radius=11)
        sy, sx = main["symmetric_shifted_coord_yx"]
        _draw_marker(draw, sy, sx, COLOR_SYM, radius=9, width=2)
        _draw_tag(draw, sy, sx, f"P' 对称峰({sy},{sx})", COLOR_SYM, font, (w, h), radius=10)

    for peak in analysis.get("peaks", [])[1:6]:
        cy, cx = peak["shifted_coord_yx"]
        role = peak.get("role", "other")
        if "harmonic" in role:
            color = COLOR_HARM
            order_tag = role.split("_")[-1]
            tag = f"H{order_tag} ({cy},{cx})"
        elif role == "symmetric_of_main":
            continue
        else:
            color = (200, 200, 200)
            tag = f"#{peak['rank']} ({cy},{cx})"
        _draw_marker(draw, cy, cx, color, radius=6, width=2)
        _draw_tag(draw, cy, cx, tag, color, font, (w, h), radius=7)

    draw.rectangle([0, 0, w, 26], fill=(0, 0, 0))
    draw.text((6, 3), title, fill=(255, 255, 255), font=title_font)
    small_font = find_cjk_font(13)
    draw.rectangle([0, h - 66, w, h], fill=(0, 0, 0))
    draw.text((6, h - 63),
              "红=主峰  蓝=对称峰  绿=谐波  黄圈=陷波范围  蓝染=掩码置零",
              fill=(220, 220, 220), font=small_font)
    if main:
        summary = (f"P={tuple(main['shifted_coord_yx'])} P'={tuple(main['symmetric_shifted_coord_yx'])} "
                   f"T={main['period_px']:.3f}px α={main['angle_deg']:.3f}° "
                   f"A={main['amplitude_gray']:.2f}gray R={radius_bins:g}bin"
                   if radius_bins is not None else
                   f"P={tuple(main['shifted_coord_yx'])} P'={tuple(main['symmetric_shifted_coord_yx'])} "
                   f"T={main['period_px']:.3f}px α={main['angle_deg']:.3f}° "
                   f"A={main['amplitude_gray']:.2f}gray")
        draw.text((6, h - 43), summary, fill=(255, 230, 120), font=small_font)
        harm_parts = []
        for cov in analysis.get("_notch_coverages", []):
            if cov["order"] <= 1:
                continue
            prime = "" if cov.get("member") == "self" else "'"
            harm_parts.append(f"H{cov['order']}{prime}{tuple(cov['center_shifted_yx'])}")
        harm_text = "  ".join(harm_parts)
        if harm_text:
            draw.text((6, h - 23), f"谐波/对称中心: {harm_text}",
                      fill=(140, 255, 170), font=small_font)
    if path:
        image.save(path)
    return image


def render_mask(mask_shifted: np.ndarray, path: str,
                coverages: Optional[Sequence[Dict]] = None,
                title: str = "对称陷波掩码（白=通带1，黑=陷波0）") -> Image.Image:
    gray = (np.asarray(mask_shifted) * 255).astype(np.uint8)
    image = Image.fromarray(gray, mode="L").convert("RGB")
    draw = ImageDraw.Draw(image)
    font = find_cjk_font(15)
    title_font = find_cjk_font(20, bold=True)
    h, w = gray.shape
    if coverages:
        for cov in coverages:
            cy, cx = cov["center_shifted_yx"]
            r = int(round(cov["radius_bins"])) + 2
            draw.ellipse([cx - r, cy - r, cx + r, cy + r],
                         outline=COLOR_NOTCH, width=2)
            prime = "" if cov.get("member") == "self" else "'"
            order = cov.get("order", 1)
            tag = (f"F{prime}" if order == 1 else f"H{order}{prime}")
            _draw_tag(draw, cy, cx, tag, COLOR_NOTCH, font, (w, h), radius=r + 1)
        legend_font = find_cjk_font(14)
        draw.rectangle([0, h - 22, w, h], fill=(0, 0, 0))
        draw.text((6, h - 20), "F=基频陷波  H2=二阶谐波陷波  撇号=零频对称峰",
                  fill=(255, 255, 255), font=legend_font)
    draw.rectangle([0, 0, w, 26], fill=(0, 0, 0))
    draw.text((6, 3), title, fill=(255, 255, 255), font=title_font)
    image.save(path)
    return image


def render_mask_spectrum_compare(
    mag_shifted: np.ndarray,
    mask_shifted: np.ndarray,
    analysis: Dict,
    coverages: Sequence[Dict],
    path: str,
) -> str:
    spectrum = render_spectrum(mag_shifted, analysis, mask_shifted=mask_shifted,
                               radius_bins=coverages[0]["radius_bins"] if coverages else None,
                               title="幅值谱 × 陷波掩码叠加")
    mask_img = render_mask(mask_shifted, os.path.join(os.path.dirname(path), "_tmp_mask.png"),
                           coverages=coverages)
    panel_h = max(spectrum.height, mask_img.height) + 40
    canvas = Image.new("RGB", (spectrum.width + mask_img.width + 30, panel_h), (30, 30, 30))
    canvas.paste(spectrum, (0, 40))
    canvas.paste(mask_img, (spectrum.width + 30, 40))
    draw = ImageDraw.Draw(canvas)
    font = find_cjk_font(22, bold=True)
    draw.text((8, 6), "左：幅值谱与陷波叠加对照    右：陷波掩码本身（零频居中、关于零频对称）",
              fill=(255, 255, 255), font=font)
    canvas.save(path)
    try:
        os.remove(os.path.join(os.path.dirname(path), "_tmp_mask.png"))
    except OSError:
        pass
    return path


def draw_mask_contour(draw: ImageDraw.ImageDraw, mask: np.ndarray,
                      color=COLOR_MASK, width: int = 2) -> None:
    h, w = mask.shape
    for y in range(h):
        row = mask[y]
        for x in range(w):
            if not row[x]:
                continue
            if x == 0 or y == 0 or x == w - 1 or y == h - 1 or \
               not mask[y - 1, x] or not mask[y + 1, x] or \
               not mask[y, x - 1] or not mask[y, x + 1]:
                draw.rectangle([x - 1, y - 1, x + 1, y + 1], fill=color)


def render_fabric_overlay(
    fabric_u8: np.ndarray,
    mask: np.ndarray,
    analysis: Optional[Dict] = None,
    seam_metrics: Optional[Dict] = None,
    path: Optional[str] = None,
    title: str = "布面定位叠加：修补区域 / 接缝热点 / 条纹方向",
) -> Image.Image:
    rgb = gray_to_rgb(fabric_u8)
    overlay = rgb.copy()
    tint = np.zeros_like(rgb)
    tint[mask] = (255, 40, 40)
    blended = (0.72 * rgb + 0.28 * tint).astype(np.uint8)
    image = Image.fromarray(blended, mode="RGB")
    draw = ImageDraw.Draw(image, "RGBA")
    draw_mask_contour(draw, mask, color=COLOR_MASK, width=2)

    font = find_cjk_font(15)
    title_font = find_cjk_font(20, bold=True)
    h, w = mask.shape

    if analysis and analysis.get("main_peak"):
        main = analysis["main_peak"]
        angle = main["angle_deg"]
        cx, cy = w / 2.0, h / 2.0
        length = min(h, w) * 0.42
        rad = np.deg2rad(angle)
        dx, dy = np.cos(rad), np.sin(rad)
        draw.line([cx - dx * length, cy - dy * length,
                   cx + dx * length, cy + dy * length],
                  fill=(0, 255, 255, 220), width=3)
        draw.ellipse([cx - 5, cy - 5, cx + 5, cy + 5], fill=(0, 255, 255))
        draw.text((10, h - 44),
                  f"青线=检出条纹方向 α={angle:.2f}°  T={main['period_px']:.2f}px",
                  fill=(0, 255, 255), font=font)

    if seam_metrics:
        tagged_centers: List[Tuple[int, int]] = []
        for edge in seam_metrics.get("worst_seam_edges", [])[:5]:
            y, x = edge["inner_mask_coord_yx"]
            r = 6
            draw.ellipse([x - r, y - r, x + r, y + r], outline=COLOR_SEAM, width=3)
            if all((y - ty) ** 2 + (x - tx) ** 2 > 48 ** 2 for ty, tx in tagged_centers):
                _draw_tag(draw, y, x, f"接缝跳变 {edge['jump_gray']}", COLOR_SEAM,
                          font, (w, h), radius=r + 2, top_margin=52)
                tagged_centers.append((y, x))

    draw.rectangle([0, 0, w, 28], fill=(0, 0, 0, 180))
    draw.text((6, 4), title, fill=(255, 255, 255), font=title_font)
    draw.text((6, 30), "红区=疵点掩码/修补区域  红轮廓=掩码边缘  黄圈=接缝跳变最大位置",
              fill=(255, 230, 230), font=font)
    if path:
        image.save(path)
    return image


def render_difference_panel(
    repaired_u8: np.ndarray,
    reference_u8: np.ndarray,
    mask: np.ndarray,
    path: str,
    vmax: float = 16.0,
    title: str = "修补区与无条纹参考的逐像素差异热力图",
) -> Image.Image:
    error = np.abs(repaired_u8.astype(np.int16) - reference_u8.astype(np.int16)).astype(np.float64)
    heat = heatmap(error, vmax=vmax)
    image = Image.fromarray(heat, mode="RGB")
    draw = ImageDraw.Draw(image)
    draw_mask_contour(draw, mask, color=(255, 255, 255), width=1)
    font = find_cjk_font(18, bold=True)
    draw.rectangle([0, 0, image.width, 28], fill=(0, 0, 0))
    draw.text((6, 4), title, fill=(255, 255, 255), font=font)
    image.save(path)
    return image


def compose_dashboard(
    entries: Sequence[Tuple[np.ndarray | Image.Image, str]],
    path: str,
    cols: int = 3,
    panel: int = 470,
    main_title: str = "织物条纹检测-去条纹-修补 诊断总览",
) -> str:
    """把多个面板（数组或 PIL 图）带标题拼成仪表盘。"""
    title_bar = 34
    rows = int(np.ceil(len(entries) / cols))
    canvas_w = cols * panel + (cols + 1) * 10
    canvas_h = rows * (panel + title_bar) + (rows + 1) * 10 + 44
    canvas = Image.new("RGB", (canvas_w, canvas_h), (24, 24, 28))
    draw = ImageDraw.Draw(canvas)
    title_font = find_cjk_font(26, bold=True)
    label_font = find_cjk_font(17, bold=True)
    draw.text((12, 8), main_title, fill=(255, 255, 255), font=title_font)

    for index, (content, label) in enumerate(entries):
        row, col = divmod(index, cols)
        x0 = 10 + col * (panel + 10)
        y0 = 52 + row * (panel + title_bar + 10)
        if isinstance(content, np.ndarray):
            if content.ndim == 2:
                content = gray_to_rgb(content)
            panel_img = Image.fromarray(content, mode="RGB")
        else:
            panel_img = content.convert("RGB")
        panel_img = panel_img.resize((panel, panel), Image.BILINEAR)
        draw.rectangle([x0, y0, x0 + panel, y0 + title_bar - 4], fill=(45, 45, 52))
        draw.text((x0 + 8, y0 + 6), label, fill=(255, 230, 120), font=label_font)
        canvas.paste(panel_img, (x0, y0 + title_bar))
        draw.rectangle([x0, y0, x0 + panel, y0 + title_bar + panel],
                       outline=(90, 90, 100), width=1)
    canvas.save(path)
    return path


def render_incremental_compare(
    local_u8: np.ndarray,
    full_u8: np.ndarray,
    delta: np.ndarray,
    path_local: str,
    path_full: str,
    path_diff: str,
    path_delta: str,
) -> Dict[str, str]:
    from .imaging import save_gray_u8

    save_gray_u8(local_u8, path_local)
    save_gray_u8(full_u8, path_full)
    diff = np.abs(local_u8.astype(np.int16) - full_u8.astype(np.int16))
    save_gray_u8(diff, path_diff)
    delta_vis = np.abs(delta)
    vmax = max(float(np.percentile(delta_vis, 99)), 1.0)
    Image.fromarray(heatmap(delta_vis, vmax=vmax)).save(path_delta)
    return {"local": path_local, "full": path_full, "diff": path_diff,
            "delta_heatmap": path_delta}
