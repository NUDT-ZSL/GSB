"""固定种子巡检记录单样本生成器。

产出（data/samples/<page_id>/）：
- scan.png                合成扫描图（纸张+印刷表单+手写文字+朱红章+折痕+扫描噪声）
- meta.json               页面规格、种子、目标笔画与印章/折痕参数
- seal_gt.png             印章区域真值（印章层 alpha 掩膜）
- text_gt.png             手写笔画归属真值（全部手写笔画掩膜，含章下被遮段）
- attribution_gt.png      逐像素归属标签 0背景 1文字 2印章 3交叉重叠
- attribution_gt_color.png 归属真值着色图（便于人工核对）
- crease_gt.png           折痕掩膜真值
- background_gt.png       无折痕/无章/无手写的干净纸面（含浅色印刷表单）
- seal_layer.png          印章独立层（RGBA，留档参考）
- crossing_gt.json        交叉目标笔画轨道真值（中心线/粗细/两侧关系）
另有 data/assets/ 下纸张纹理参考与笔顺样例资产，data/samples/manifest.json 清单。
"""
from __future__ import annotations

import argparse
import hashlib
import math
import random
from dataclasses import asdict
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from . import GENERATOR_SEED
from .config import (
    ASSETS_DIR,
    BAD_FIXTURES_DIR,
    EXEMPLAR_JSON_PATH,
    EXEMPLAR_SHEET_PATH,
    MANIFEST_PATH,
    PAGE_H,
    PAGE_W,
    PAPER_BASE_RGB,
    PAPER_REF_PATH,
    SAMPLES_DIR,
    ensure_dirs,
)
from .imaging import edt_distance, save_mask, save_rgb, write_json
from .strokes import StrokeCanvas, build_exemplar_assets


# ---------------------------------------------------------------- 纸张

def make_paper(h: int, w: int, rng: np.random.Generator, base: tuple[int, int, int] = PAPER_BASE_RGB) -> np.ndarray:
    """生成带多尺度色斑、细颗粒与纤维丝的纸张纹理 uint8 RGB。"""
    img = np.empty((h, w, 3), dtype=np.float32)
    img[:] = np.asarray(base, dtype=np.float32)
    img += rng.normal(0.0, 1.9, (h, w, 1)).astype(np.float32)
    for gh, gw, amp in ((max(2, h // 130), max(2, w // 130), 7.5),
                        (max(4, h // 46), max(4, w // 46), 3.2)):
        low = rng.normal(0.0, 1.0, (gh, gw)).astype(np.float32)
        up = np.asarray(
            Image.fromarray(low, mode="F").resize((w, h), Image.BILINEAR),
            dtype=np.float32,
        )
        up = (up - up.mean()) / (up.std() + 1e-6) * amp
        img += up[..., None]
    gy = np.linspace(-4.0, 4.0, h, dtype=np.float32)[:, None]
    gx = np.linspace(-3.0, 3.0, w, dtype=np.float32)[None, :]
    img += (gy + gx)[..., None]
    out = np.clip(np.round(img), 0, 255).astype(np.uint8)
    pil = Image.fromarray(out, mode="RGB")
    draw = ImageDraw.Draw(pil)
    prng = random.Random(int(rng.integers(0, 1 << 30)))
    for _ in range(260):
        x, y = prng.uniform(0, w), prng.uniform(0, h)
        length = prng.uniform(18, 95)
        ang = prng.uniform(-0.25, 0.25) + (math.pi / 2 if prng.random() < 0.25 else 0)
        dx, dy = math.cos(ang) * length, math.sin(ang) * length
        delta = prng.choice([-14, -10, -7, 6, 9, 12])
        col = tuple(int(np.clip(c + delta + prng.randint(-2, 2), 0, 255)) for c in base)
        draw.line([(x, y), (x + dx, y + dy)], fill=col, width=1)
    return np.asarray(pil, dtype=np.uint8)


def build_paper_reference() -> dict[str, Any]:
    ensure_dirs()
    rng = np.random.default_rng(GENERATOR_SEED + 777)
    ref = make_paper(512, 512, rng, base=(244, 240, 231))
    save_rgb(PAPER_REF_PATH, ref)
    stats = {
        "path": str(PAPER_REF_PATH.relative_to(Path.cwd())) if False else PAPER_REF_PATH.name,
        "seed": GENERATOR_SEED + 777,
        "size": [512, 512],
        "base_rgb": [244, 240, 231],
        "mean_lab_L": float(np.asarray(Image.fromarray(ref).convert("L")).mean()),
        "std_lab_L": float(np.asarray(Image.fromarray(ref).convert("L")).std()),
        "note": "纸张纹理参考样本，供背景块匹配填充检索",
    }
    write_json(ASSETS_DIR / "paper_texture_ref.json", stats)
    return stats


# ---------------------------------------------------------------- 折痕

def crease_field(h: int, w: int, p0: tuple[float, float], p1: tuple[float, float]):
    """返回 (shade 亮度扰动 float HxW, mask 折痕带 bool, dist 到折线距离)。"""
    line_img = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(line_img)
    d.line([p0, p1], fill=255, width=2)
    line_mask = np.asarray(line_img, dtype=np.uint8) > 0
    dist = edt_distance(~line_mask)  # 到折痕中心线的距离
    shade = (
        21.0 * np.exp(-((dist / 2.1) ** 2))
        - 15.0 * np.exp(-(((dist - 4.6) / 3.1) ** 2))
        - 17.0 * np.exp(-((dist / 0.8) ** 2))
    ).astype(np.float32)
    mask = dist < 6.5
    return shade, mask, dist


def apply_shade(rgb: np.ndarray, shade: np.ndarray) -> np.ndarray:
    delta = shade[..., None] * np.asarray([1.0, 0.97, 0.90], dtype=np.float32)
    return np.clip(rgb.astype(np.float32) + delta, 0, 255).astype(np.uint8)


# ---------------------------------------------------------------- 印章

def star_polygon(cx: float, cy: float, r_outer: float, r_inner: float, rotation: float = -math.pi / 2):
    pts = []
    for i in range(10):
        r = r_outer if i % 2 == 0 else r_inner
        a = rotation + i * math.pi / 5.0
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def build_seal(cx: float, cy: float, radius: float, seed: int,
               chars: str = "验收合格") -> tuple[Image.Image, np.ndarray, dict[str, Any]]:
    """构造朱红实心印面章（深色环/星/arc 字为印面纹样），返回 RGBA 层与 GT 掩膜。"""
    rng = random.Random(seed)
    nrng = np.random.default_rng(seed)
    mask_img = Image.new("L", (PAGE_W, PAGE_H), 0)
    md = ImageDraw.Draw(mask_img)
    phase = rng.uniform(0, 6.28)
    poly = []
    for i in range(260):
        a = 2 * math.pi * i / 260
        r = radius * (1.0 + 0.012 * math.sin(3 * a + phase) + rng.uniform(-0.006, 0.006))
        poly.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    md.polygon(poly, fill=236)

    alpha = np.asarray(mask_img, dtype=np.float32)
    noise_low = nrng.integers(0, 255, (max(2, PAGE_H // 9), max(2, PAGE_W // 9)), dtype=np.uint8)
    mottle = np.asarray(
        Image.fromarray(noise_low, mode="L").resize((PAGE_W, PAGE_H), Image.BILINEAR)
        .filter(ImageFilter.GaussianBlur(16)),
        dtype=np.float32,
    ) / 255.0
    alpha *= 0.80 + 0.20 * mottle
    # 盖章缺墨斑点与局部晕缺
    md2 = ImageDraw.Draw(mask_img)
    for _ in range(int(radius * radius * 0.0011)):
        a = rng.uniform(0, 2 * math.pi)
        rr = radius * math.sqrt(rng.random()) * 0.98
        x, y = cx + rr * math.cos(a), cy + rr * math.sin(a)
        s = rng.uniform(0.8, 2.2)
        md2.ellipse([x - s, y - s, x + s, y + s], fill=0)
    for _ in range(5):
        a = rng.uniform(0, 2 * math.pi)
        rr = radius * rng.uniform(0.1, 0.8)
        x, y = cx + rr * math.cos(a), cy + rr * math.sin(a)
        s = rng.uniform(4.0, 9.0)
        md2.ellipse([x - s, y - s * 0.7, x + s, y + s * 0.7], fill=int(rng.uniform(60, 120)))
    mask_arr = np.asarray(mask_img, dtype=np.float32)
    alpha = np.clip(mask_arr * (0.80 + 0.20 * mottle), 0.0, 255.0)
    seal_gt = alpha > 40

    rgb = np.zeros((PAGE_H, PAGE_W, 3), dtype=np.float32)
    red = np.asarray((198, 40, 34), dtype=np.float32)
    var = nrng.normal(0, 5.0, (PAGE_H, PAGE_W, 1)).astype(np.float32)
    for c in range(3):
        rgb[..., c] = np.where(seal_gt, red[c] + var[..., 0], 0)
    seal_img = Image.fromarray(np.dstack([np.clip(rgb, 0, 255).astype(np.uint8),
                                          alpha.astype(np.uint8)]), mode="RGBA")

    motif = Image.new("RGBA", (PAGE_W, PAGE_H), (0, 0, 0, 0))
    mdraw = ImageDraw.Draw(motif)
    dark = (166, 26, 22, 255)
    mdraw.ellipse([cx - radius + 9, cy - radius + 9, cx + radius - 9, cy + radius - 9],
                   outline=dark, width=max(4, int(radius * 0.055)))
    mdraw.polygon(star_polygon(cx, cy, radius * 0.25, radius * 0.105), fill=dark)
    r_char = radius * 0.60
    cell = radius * 0.34
    rotations = []
    for i, ch in enumerate(chars):
        theta = math.radians(270 + (i - (len(chars) - 1) / 2) * 33)
        px = cx + r_char * math.cos(theta)
        py = cy + r_char * math.sin(theta)
        tile = Image.new("RGBA", (int(cell + 16), int(cell + 16)), (0, 0, 0, 0))
        td = ImageDraw.Draw(tile)
        from .strokes import glyph_polylines, paint_polyline
        for gp in glyph_polylines(ch, 8, 8, cell):
            paint_polyline(td, gp, width=cell * 0.105, fill=dark, rng=rng, wobble=0.4, width_var=0.08)
        rot_deg = math.degrees(theta) - 270.0  # 字形顶部朝向外缘
        rotations.append(round(rot_deg, 2))
        tile = tile.rotate(rot_deg, resample=Image.BICUBIC, expand=True)
        motif.paste(tile, (int(px - tile.width / 2), int(py - tile.height / 2)), tile)
    seal_img = Image.alpha_composite(seal_img, motif)
    final_alpha = np.asarray(seal_img.split()[3], dtype=np.uint8)
    seal_gt = final_alpha > 40
    info = {"cx": round(cx, 2), "cy": round(cy, 2), "radius": radius,
            "chars": chars, "arc_rotations_deg": rotations, "seed": seed}
    return seal_img, seal_gt, info


def composite_rgba(base_rgb: np.ndarray, overlay: Image.Image) -> np.ndarray:
    """把 RGBA 图层按 alpha 合成到 uint8 RGB 底图上。"""
    base = Image.fromarray(base_rgb, mode="RGB").convert("RGBA")
    base.alpha_composite(overlay)
    return np.asarray(base.convert("RGB"), dtype=np.uint8)


# ---------------------------------------------------------------- 页面规格

def T(ch: str, scale: float = 1.0):
    return ("c", ch, scale)


def LAT(text: str, size: int):
    return ("l", text, size)


PAGE_SPECS: list[dict[str, Any]] = [
    {
        "page_id": "P01_seal_on_stroke",
        "scenario": "seal_covers_stroke",
        "seed": 2026120501,
        "code": "K-0427", "date_tokens": [LAT("11", 30), T("月"), LAT("18", 30), T("日")],
        "inspector": [T("周"), T("明")], "weather": [T("晴")],
        "route": [T("东"), T("山"), T("步"), T("道"), T("三"), T("段")],
        "desc_lines": [
            [T("边"), T("坡"), T("塌"), T("方"), T("，", 0.55), T("碎"), T("石"), T("滚"), T("落")],
            [T("挡"), T("住"), T("台"), T("阶"), T("，", 0.55), T("已"), T("清"), T("理")],
        ],
        "handle_lines": [
            [T("已"), T("设"), T("警"), T("戒"), T("线")],
            [T("建"), T("议"), T("尽"), T("快"), T("修"), T("复")],
        ],
        "acceptor": [T("周"), T("明")],
        "targets": [
            {"sid": "target_underline", "tag": "crossing_long_stroke",
             "pts": [[168, 824], [258, 816], [356, 825], [468, 817], [562, 823]], "width": 9.0},
        ],
        "seal": {"cx": 365, "cy": 820, "radius": 108, "seed": 1101},
        "crease": {"p0": [1120, -20], "p1": [1058, PAGE_H + 20]},
    },
    {
        "page_id": "P02_seal_blank",
        "scenario": "seal_blank_only",
        "seed": 2026120502,
        "code": "K-0431", "date_tokens": [LAT("11", 30), T("月"), LAT("20", 30), T("日")],
        "inspector": [T("李"), T("海")], "weather": [T("阴")],
        "route": [T("西"), T("河"), T("步"), T("道"), T("二"), T("段")],
        "desc_lines": [
            [T("护"), T("栏"), T("锈"), T("蚀"), T("，", 0.55)],
            [T("排"), T("水"), T("沟"), T("堵"), T("塞")],
            [T("护"), T("栏"), T("已"), T("锈"), T("蚀")],
        ],
        "handle_lines": [
            [T("已"), T("设"), T("警"), T("示"), T("标"), T("志")],
            [T("建"), T("议"), T("尽"), T("快"), T("更"), T("换")],
        ],
        "acceptor": [T("李"), T("海")],
        "targets": [],
        "seal": {"cx": 1000, "cy": 1150, "radius": 95, "seed": 1202},
        "crease": {"p0": [118, -20], "p1": [182, PAGE_H + 20]},
    },
    {
        "page_id": "P03_crease_through_seal",
        "scenario": "crease_through_seal",
        "seed": 2026120503,
        "code": "K-0435", "date_tokens": [LAT("11", 30), T("月"), LAT("22", 30), T("日")],
        "inspector": [T("王"), T("强")], "weather": [T("雨")],
        "route": [T("北"), T("山"), T("步"), T("道"), T("一"), T("段")],
        "desc_lines": [
            [T("台"), T("阶"), T("裂"), T("缝"), T("，", 0.55)],
            [T("长"), T("约"), T("三"), T("米"), T("，", 0.55)],
        ],
        "handle_lines": [
            [T("停"), T("止"), T("通"), T("行")],
            [T("尽"), T("快"), T("修"), T("复")],
        ],
        "acceptor": [T("王"), T("强")],
        "targets": [],
        "seal": {"cx": 640, "cy": 692, "radius": 105, "seed": 1303},
        "crease": {"p0": [-20, 836], "p1": [PAGE_W + 20, 556]},
    },
    {
        "page_id": "P04_whole_stroke_hidden",
        "scenario": "whole_stroke_covered_review",
        "seed": 2026120504,
        "code": "K-0440", "date_tokens": [LAT("11", 30), T("月"), LAT("25", 30), T("日")],
        "inspector": [T("周"), T("明")], "weather": [T("晴")],
        "route": [T("南"), T("山"), T("步"), T("道"), T("三"), T("段")],
        "desc_lines": [
            [T("边"), T("坡"), T("滑"), T("塌"), T("，", 0.55)],
            [T("待"), T("复"), T("查")],
        ],
        "handle_lines": [
            [T("现"), T("场"), T("已"), T("警"), T("戒")],
        ],
        "acceptor": [T("周"), T("明")],
        "targets": [
            {"sid": "hidden_heng", "tag": "fully_covered_short_stroke",
             "pts": [[878, 720], [900, 717], [922, 721]], "width": 8.0, "hidden": True},
        ],
        "seal": {"cx": 900, "cy": 640, "radius": 100, "seed": 1404},
        "crease": {"p0": [700, -20], "p1": [762, PAGE_H + 20]},
    },
    {
        "page_id": "P05_two_stroke_crossing",
        "scenario": "two_strokes_under_seal",
        "seed": 2026120505,
        "code": "K-0442", "date_tokens": [LAT("11", 30), T("月"), LAT("26", 30), T("日")],
        "inspector": [T("李"), T("海")], "weather": [T("阴")],
        "route": [T("东"), T("坡"), T("步"), T("道"), T("四"), T("段")],
        "desc_lines": [
            [T("台"), T("阶"), T("裂"), T("缝"), T("两"), T("处")],
            [T("护"), T("栏"), T("锈"), T("蚀")],
        ],
        "handle_lines": [
            [T("建"), T("议"), T("立"), T("即"), T("修"), T("复")],
        ],
        "acceptor": [T("李"), T("海")],
        "targets": [
            {"sid": "cross_h", "tag": "crossing_horizontal",
             "pts": [[400, 760], [660, 756], [920, 760]], "width": 9.0},
            {"sid": "cross_v", "tag": "crossing_vertical",
             "pts": [[660, 520], [657, 760], [660, 1000]], "width": 9.0},
        ],
        "seal": {"cx": 660, "cy": 700, "radius": 110, "seed": 1505},
        "crease": {"p0": [300, -20], "p1": [360, PAGE_H + 20]},
    },
]


# P04/P05 用到的补充字（字库已含大部分；"南/现/场/立/即/四" 在下方确保存在）
EXTRA_GLYPH_NEEDED = ["南", "现", "场", "立", "即", "四"]


# ---------------------------------------------------------------- 排版

def draw_token_line(canvas: StrokeCanvas, tokens: list[tuple], x: float, y: float,
                    cell: float, *, style: str = "hand", color=(27, 25, 23), alpha=236,
                    prefix: str = "line", char_index_start: int = 0) -> float:
    cursor = x
    ci = char_index_start
    for tok in tokens:
        kind = tok[0]
        if kind == "l":
            _, text, size = tok
            canvas.add_latin(text, cursor, y + cell * 0.18, size, color=color, alpha=alpha)
            cursor += len(text) * size * 0.62 + 10
        else:
            _, ch, scale = tok
            gc = cell * scale
            gy = y + (cell - gc) * 0.5 if scale < 1 else y
            canvas.add_glyph(ch, cursor, gy, gc, style=style, color=color, alpha=alpha,
                             sid_prefix=prefix, char_index=ci)
            ci += 1
            cursor += gc * 1.04 + cell * 0.06
    return cursor


def build_print_layer() -> StrokeCanvas:
    """预印表单：标题、字段标签、横线（浅灰，避免进入黑色墨迹种子）。"""
    canvas = StrokeCanvas(PAGE_W, PAGE_H, seed=GENERATOR_SEED + 1)
    gray = (112, 110, 104)
    gray_alpha = 132
    light = (172, 168, 160)
    light_alpha = 140
    title = "步道巡检记录单"
    cell = 58
    total = len(title) * cell * 1.06
    x0 = (PAGE_W - total) / 2
    draw_token_line(canvas, [T(c) for c in title], x0, 78, cell, style="print",
                    color=(82, 80, 76), alpha=118, prefix="title")
    labels = [
        ("编号：", 90, 200, 30), ("日期：", 640, 200, 30),
        ("巡检员：", 90, 285, 30), ("天气：", 640, 285, 30),
        ("路段：", 90, 370, 30), ("隐患描述：", 90, 460, 30),
        ("处理意见：", 90, 960, 30), ("验收人：", 90, 1300, 30),
    ]
    for text, x, y, c in labels:
        draw_token_line(canvas, [T(ch, 0.86 if ch == "：" else 1.0) for ch in text],
                        x, y, c, style="print", color=gray, alpha=gray_alpha, prefix="label")
    for y in (258, 432, 932, 1272):
        canvas.add_polyline([(90, y), (PAGE_W - 90, y)], width=2.4, sid=f"rule-{y}",
                           color=light, alpha=light_alpha, role="print_rule", wobble=0.0, width_var=0.0)
    canvas.add_polyline([(90, 1420), (PAGE_W - 90, 1420)], width=1.6, sid="rule-foot",
                         color=light, alpha=100, role="print_rule", wobble=0.0, width_var=0.0)
    return canvas


def add_ink_grain(canvas: StrokeCanvas, rng: np.random.Generator) -> None:
    """对手写层 alpha 做细微颗粒调制，模拟墨迹渗化与扫描颗粒。"""
    arr = np.asarray(canvas.rgba, dtype=np.uint8).copy()
    a = arr[..., 3].astype(np.float32)
    grain = rng.normal(1.0, 0.05, a.shape).astype(np.float32)
    a = np.clip(a * grain, 0, 255)
    arr[..., 3] = a.astype(np.uint8)
    canvas.rgba = Image.fromarray(arr, mode="RGBA")


# ---------------------------------------------------------------- 单页生成

def build_page(spec: dict[str, Any], assets: dict[str, str]) -> dict[str, Any]:
    page_id = spec["page_id"]
    page_dir = SAMPLES_DIR / page_id
    page_dir.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(spec["seed"])

    paper = make_paper(PAGE_H, PAGE_W, rng)
    print_canvas = build_print_layer()
    scan = composite_rgba(paper, print_canvas.rgba)
    background_gt = scan.copy()  # 干净背景真值：纸张 + 浅色印刷表单

    hand = StrokeCanvas(PAGE_W, PAGE_H, seed=spec["seed"] + 7)
    draw_token_line(hand, [LAT(spec["code"], 30)], 205, 196, 34, prefix="code")
    draw_token_line(hand, spec["date_tokens"], 748, 196, 34, prefix="date")
    draw_token_line(hand, spec["inspector"], 250, 280, 38, prefix="inspector")
    draw_token_line(hand, spec["weather"], 748, 280, 38, prefix="weather")
    draw_token_line(hand, spec["route"], 190, 365, 38, prefix="route")
    for li, line in enumerate(spec["desc_lines"]):
        draw_token_line(hand, line, 110, 520 + li * 118, 60, prefix=f"desc{li}")
    for li, line in enumerate(spec["handle_lines"]):
        draw_token_line(hand, line, 110, 1030 + li * 82, 40, prefix=f"handle{li}")
    draw_token_line(hand, spec["acceptor"], 230, 1295, 38, prefix="acceptor")

    crossing_tracks = []
    for t in spec.get("targets", []):
        rec = hand.add_polyline(
            np.asarray(t["pts"], dtype=np.float64), t["width"], sid=t["sid"],
            role="hand_target", tag=t["tag"], wobble=1.1, width_var=0.16,
        )
        crossing_tracks.append({
            "track_id": t["sid"],
            "role": t["tag"],
            "hidden_full": bool(t.get("hidden", False)),
            "width_px": rec.width_px,
            "pts_px": [[round(float(x), 2), round(float(y), 2)] for x, y in rec.pts_px[::3]],
        })
    add_ink_grain(hand, rng)
    scan = composite_rgba(scan, hand.rgba)
    text_gt = hand.mask

    seal_info = spec["seal"]
    seal_img, seal_gt, seal_meta = build_seal(
        seal_info["cx"], seal_info["cy"], seal_info["radius"], seal_info["seed"],
    )
    scan = composite_rgba(scan, seal_img)
    seal_img.save(page_dir / "seal_layer.png")

    crease = spec["crease"]
    shade, crease_gt, crease_dist = crease_field(
        PAGE_H, PAGE_W, tuple(crease["p0"]), tuple(crease["p1"]),
    )
    scan = apply_shade(scan, shade)
    scan = np.asarray(Image.fromarray(scan, mode="RGB").filter(ImageFilter.GaussianBlur(0.45)),
                      dtype=np.uint8)
    scan = np.clip(scan.astype(np.float32) + rng.normal(0, 1.5, scan.shape).astype(np.float32),
                   0, 255).astype(np.uint8)

    attribution = np.zeros((PAGE_H, PAGE_W), dtype=np.uint8)
    attribution[text_gt] = 1
    attribution[seal_gt & ~text_gt] = 2
    attribution[seal_gt & text_gt] = 3
    color_map = np.array([[255, 255, 255], [20, 20, 20], [198, 40, 34], [40, 70, 200]], dtype=np.uint8)
    attr_color = color_map[attribution]

    save_rgb(page_dir / "scan.png", scan)
    save_mask(page_dir / "seal_gt.png", seal_gt)
    save_mask(page_dir / "text_gt.png", text_gt)
    save_gray_png(page_dir / "attribution_gt.png", attribution)
    save_rgb(page_dir / "attribution_gt_color.png", attr_color)
    save_mask(page_dir / "crease_gt.png", crease_gt)
    save_rgb(page_dir / "background_gt.png", background_gt)

    crossing_gt = {
        "schema": "crossing_gt/v1",
        "page_id": page_id,
        "scenario": spec["scenario"],
        "seal": seal_meta,
        "crease_endpoints": crease,
        "tracks": crossing_tracks,
        "label_legend": {"0": "background", "1": "handwriting stroke (text ownership)",
                         "2": "seal only", "3": "text+seal overlap conflict"},
    }
    write_json(page_dir / "crossing_gt.json", crossing_gt)
    meta = {
        "schema_version": "1.0",
        "page_id": page_id,
        "scenario": spec["scenario"],
        "seed": spec["seed"],
        "generator": "trail_archive.synthetic",
        "generator_version": "1.0.0",
        "width": PAGE_W,
        "height": PAGE_H,
        "paths": {
            "scan": "scan.png",
            "seal_gt": "seal_gt.png",
            "text_gt": "text_gt.png",
            "attribution_gt": "attribution_gt.png",
            "attribution_gt_color": "attribution_gt_color.png",
            "crease_gt": "crease_gt.png",
            "background_gt": "background_gt.png",
            "seal_layer": "seal_layer.png",
            "crossing_gt": "crossing_gt.json",
        },
        "seal_spec": seal_meta,
        "crease_spec": crease,
        "targets": spec.get("targets", []),
        "assets": assets,
        "reproducibility": "全部随机数由 page seed 派生；重复运行字节级一致",
    }
    write_json(page_dir / "meta.json", meta)
    return {"page_id": page_id, "dir": str(page_dir.relative_to(SAMPLES_DIR.parent.parent)),
            "scan": "scan.png", "meta": "meta.json", "scenario": spec["scenario"],
            "seed": spec["seed"]}


def save_gray_png(path: Path, arr: np.ndarray) -> None:
    Image.fromarray(arr, mode="L").save(path)


def build_bad_fixtures() -> None:
    BAD_FIXTURES_DIR.mkdir(parents=True, exist_ok=True)
    (BAD_FIXTURES_DIR / "corrupt_scan.png").write_bytes(b"NOT-A-REAL-PNG-FILE\n" + bytes(range(64)))
    write_json(BAD_FIXTURES_DIR / "bad_manifest_decode.json", {
        "schema_version": "1.0",
        "pages": [{"page_id": "BAD_DECODE", "dir": "../bad_fixtures", "scan": "corrupt_scan.png"}],
    })
    write_json(BAD_FIXTURES_DIR / "bad_manifest_schema.json", {
        "schema_version": "1.0",
        "pages": [{"dir": "P01_seal_on_stroke", "scan": "scan.png"}],
    })
    write_json(BAD_FIXTURES_DIR / "bad_meta_schema.json", {
        "schema_version": "1.0",
        "width": PAGE_W,
    })


def generate_all(seed: int = GENERATOR_SEED, only: list[str] | None = None) -> dict[str, Any]:
    ensure_dirs()
    build_paper_reference()
    build_exemplar_assets(ASSETS_DIR, seed=seed)
    build_bad_fixtures()

    # 确保补充字存在（南/现/场/立/即/四 已在字库中，这里做断言）
    from .glyphs import GLYPHS
    for ch in EXTRA_GLYPH_NEEDED:
        if ch not in GLYPHS:
            raise KeyError(f"字库缺少场景用字: {ch}")

    assets = {
        "paper_texture_ref": str(PAPER_REF_PATH.relative_to(Path.cwd())) if False else PAPER_REF_PATH.name,
        "stroke_exemplars_json": EXEMPLAR_JSON_PATH.name,
        "stroke_exemplars_sheet": EXEMPLAR_SHEET_PATH.name,
    }
    entries = []
    for spec in PAGE_SPECS:
        if only and spec["page_id"] not in only:
            continue
        entries.append(build_page(spec, assets))
    manifest = {
        "schema_version": "1.0",
        "generator_seed": seed,
        "generator_version": "1.0.0",
        "page_count": len(entries),
        "assets": assets,
        "pages": entries,
    }
    write_json(MANIFEST_PATH, manifest)
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成固定种子步道巡检记录单样本与真值")
    parser.add_argument("--seed", type=int, default=GENERATOR_SEED)
    parser.add_argument("--only", nargs="*", default=None, help="仅生成指定 page_id")
    args = parser.parse_args(argv)
    manifest = generate_all(seed=args.seed, only=args.only)
    print(f"[generate] 已生成 {manifest['page_count']} 页样本 -> {SAMPLES_DIR}")
    for p in manifest["pages"]:
        print(f"  - {p['page_id']} ({p['scenario']})")
    print(f"[generate] 清单 -> {MANIFEST_PATH}")
    print(f"[generate] 资产 -> {ASSETS_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
