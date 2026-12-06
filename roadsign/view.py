"""路段晕渲与通视诊断视图：晕渲底图叠加标志、遮挡物与夜间亮度分级。

仅使用标准库（zlib/struct）写出 PNG，不依赖第三方绘图库。
"""
from __future__ import annotations

import struct
import zlib

import numpy as np

GRADE_COLORS = {"A": (40, 200, 40), "B": (160, 220, 40),
                "C": (240, 170, 20), "D": (220, 40, 40)}
OCCLUDER_COLOR = (230, 0, 230)
ROAD_COLOR = (120, 120, 120)
SIGHT_OK_COLOR = (60, 120, 255)
SIGHT_BLOCK_COLOR = (255, 60, 60)


def write_png(path, rgb):
    """rgb: uint8 (H, W, 3) 数组 -> PNG 文件。"""
    h, w, _ = rgb.shape
    raw = b"".join(b"\x00" + rgb[i].tobytes() for i in range(h))

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw, 6))
           + chunk(b"IEND", b""))
    with open(path, "wb") as f:
        f.write(png)


def _dot(img, px, py, color, r=2):
    h, w, _ = img.shape
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            if dx * dx + dy * dy > r * r:
                continue
            y, x = int(round(py)) + dy, int(round(px)) + dx
            if 0 <= y < h and 0 <= x < w:
                img[y, x] = color


def _line(img, x0, y0, x1, y1, color):
    steps = int(max(abs(x1 - x0), abs(y1 - y0))) * 2 + 1
    for i in range(steps + 1):
        t = i / steps
        x, y = x0 + (x1 - x0) * t, y0 + (y1 - y0) * t
        _dot(img, x, y, color, r=0)


def render(manifest, hillshade, shadow_mask, visibility_results, night_results,
           highlight_sign=None):
    """生成诊断视图 RGB 图与图例说明。"""
    n = manifest["grid"]["n"]
    img = (np.clip(hillshade, 0, 1) * 255).astype(np.uint8)
    img = np.repeat(img[:, :, None], 3, axis=2)
    img[shadow_mask] = (img[shadow_mask] * 0.35).astype(np.uint8)

    # 道路中心线
    for sp in manifest["sight_points"]:
        _dot(img, sp["x"], sp["y"], ROAD_COLOR, r=1)

    night_by_id = {r["sign_id"]: r for r in night_results}
    vis_by_id = {v["sign_id"]: v for v in visibility_results}

    # 遮挡物
    for vis in visibility_results:
        if vis["first_blocker"]:
            b = vis["first_blocker"]
            _dot(img, b["px"], b["py"], OCCLUDER_COLOR, r=3)

    # 高亮标志的视线
    if highlight_sign is not None and highlight_sign in vis_by_id:
        sign = manifest["signs"][highlight_sign]
        vis = vis_by_id[highlight_sign]
        for entry in vis["sightlines"]:
            sp = manifest["sight_points"][entry["sight_point_id"]]
            color = SIGHT_OK_COLOR if entry["visible"] else SIGHT_BLOCK_COLOR
            _line(img, sp["x"], sp["y"], sign["x"], sign["y"], color)

    # 标志（按夜间等级着色）
    for sign in manifest["signs"]:
        grade = night_by_id[sign["id"]]["grade"]
        _dot(img, sign["x"], sign["y"], GRADE_COLORS[grade], r=3)

    return img


def sign_report(manifest, visibility_results, night_results, recommendations, sign_id):
    """按标志编号查询遮挡来源与所用阈值项的文本报告。"""
    vis = next(v for v in visibility_results if v["sign_id"] == sign_id)
    night = next(r for r in night_results if r["sign_id"] == sign_id)
    recs = [r for r in recommendations if r["sign_id"] == sign_id]
    lines = [
        "标志 #%d" % sign_id,
        "  通视: %s（被挡视线 %d/%d）" % (
            "通视" if vis["visible"] else "受阻",
            vis["n_blocked"], vis["n_sight_points"]),
    ]
    if vis["first_blocker"]:
        b = vis["first_blocker"]
        lines.append("  首个遮挡物: %s 类型=%s 位置=(%.1f, %.1f) 高程=%.2f" % (
            vis["first_occluder_id"], b["type"], b["x"], b["y"], b["z"]))
    lines.append("  夜间: 等级=%s 最远可见=%.1fm 阈值项=%s(L>=%.1f, 要求>=%.0fm)" % (
        night["grade"], night["max_visible_distance"],
        night["threshold_item"], night["threshold"], night["required_distance"]))
    for r in recs:
        lines.append("  建议: %s 依据=%s" % (r["action_label"], r["evidence"]))
    return "\n".join(lines)
