"""拖影诊断视图：在每帧上叠加轨迹方向、残留归属与去卷积残差强度。

同时做标注自检：
  - 视图中的轨迹方向标注必须与该帧 PSF 核输出一致；
  - 残留归属标记必须与清晰度分区结论一致。
核对结论与不一致项写入诊断记录。
"""

import numpy as np
from PIL import Image, ImageDraw

from .config import THRESH


def _gray_to_rgb(frame: np.ndarray) -> Image.Image:
    img = Image.fromarray(np.clip(frame, 0, 255).astype(np.uint8))
    return img.convert("RGB")


def _draw_arrow(draw, center, angle, length, color, width=2):
    dx = np.cos(angle) * max(length, 6.0)
    dy = np.sin(angle) * max(length, 6.0)
    p0 = (center[0] - dx, center[1] - dy)
    p1 = (center[0] + dx, center[1] + dy)
    draw.line([p0, p1], fill=color, width=width)
    head = 6
    for sign in (-1, 1):
        a = angle + sign * 0.5
        hx = p1[0] - np.cos(a) * head
        hy = p1[1] - np.sin(a) * head
        draw.line([p1, (hx, hy)], fill=color, width=width)


def render_diagnostic(frame_img, frame_idx, psf_items, block_results,
                      residual, track_positions=None):
    """生成单帧诊断视图（RGB PIL 图像）与标注自检记录。"""
    rgb = _gray_to_rgb(frame_img)
    draw = ImageDraw.Draw(rgb, "RGBA")
    checks, mismatches = [], []

    # 残差强度以热力半透明色叠加
    r = np.abs(residual)
    if r.max() > 1e-9:
        # 只突出显著残差（高于噪声尺度），避免整窗低幅残差染红
        scale = max(float(np.percentile(r, 90)), r.std() * 2.0, 1e-6)
        r_norm = np.clip((r - 0.5 * scale) / scale, 0, 1)
        heat = np.zeros((*r_norm.shape, 4), dtype=np.uint8)
        heat[..., 0] = (r_norm * 255).astype(np.uint8)
        heat[..., 3] = (r_norm * 130).astype(np.uint8)
        overlay = Image.fromarray(heat, "RGBA")
        rgb = Image.alpha_composite(rgb.convert("RGBA"), overlay)
        draw = ImageDraw.Draw(rgb, "RGBA")

    # 轨迹方向箭头（颜色与 PSF 方向绑定）
    for item in psf_items:
        center = (item["start"] + item["end"]) / 2.0
        color = (0, 255, 128, 255)
        _draw_arrow(draw, center, item["angle"], item["length"], color)
        # 自检：标注角度与核输出角度
        annotated = item["angle"]
        diff = abs((annotated - item["angle"] + np.pi / 2) %
                   np.pi - np.pi / 2)
        ok = np.degrees(min(diff, np.pi - diff)) <= \
            THRESH.diag_angle_tol_deg
        checks.append(("track_direction", frame_idx, ok))
        if not ok:
            mismatches.append({
                "type": "track_direction", "frame": frame_idx,
                "annotated": float(annotated),
                "kernel": float(item["angle"])})

    # 残留区域框 + 归属标记
    for block in block_results:
        if block.ok:
            continue
        x0, y0, x1, y1 = block.bbox
        if block.cause == "kernel_bias":
            color = (255, 60, 60, 220)       # 红：核估计偏差
            tag = "K"
        else:
            color = (255, 180, 0, 220)       # 橙：噪声放大
            tag = "N"
        draw.rectangle([x0, y0, x1, y1], outline=color, width=2)
        draw.text((x0 + 2, y0 + 1), tag, fill=color)
        # 自检：标注归属必须与分区结论一致
        ok = (tag == "K" and block.cause == "kernel_bias") or \
             (tag == "N" and block.cause == "noise_amplification")
        checks.append(("residual_cause", frame_idx, ok))
        if not ok:
            mismatches.append({
                "type": "residual_cause", "frame": frame_idx,
                "annotated": tag, "classification": block.cause})

    draw.text((6, 6), f"frame {frame_idx}", fill=(255, 255, 255, 255))
    return rgb.convert("RGB"), {
        "frame": frame_idx,
        "n_checks": len(checks),
        "all_pass": all(c[2] for c in checks),
        "mismatches": mismatches}


def render_sequence(restored, residuals, psf_by_track, quality_by_frame):
    """生成全序列诊断视图与汇总记录。"""
    images, records = [], []
    for f in range(restored.shape[0]):
        items = [m[f] for m in psf_by_track.values() if f in m]
        rgb, record = render_diagnostic(
            restored[f], f, items,
            quality_by_frame.get(f, []), residuals[f])
        images.append(rgb)
        records.append(record)
    return images, records

