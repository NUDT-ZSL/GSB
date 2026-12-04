"""手写笔画渲染、笔顺样例库与方向标注。

渲染器把 glyphs.GLYPHS 的网格折线绘制为带粗细变化、抖动与圆头端点的手写笔画，
同时在真值掩膜层绘制同一几何，保证生成图与真值严格一致。
"""
from __future__ import annotations

import json
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .glyphs import GLYPHS
from .imaging import polyline_tangents, resample_polyline, write_json

FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Oblique.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]


def load_latin_font(size: int) -> ImageFont.FreeTypeFont:
    for path in FONT_CANDIDATES:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


# ---------------------------------------------------------------- 笔顺样例

EXEMPLARS: list[dict[str, Any]] = [
    {"id": "E_HENG", "name": "horizontal", "order": 1,
     "pts": [[1.4, 5.2], [5.0, 4.8], [8.6, 5.0]], "primary_angle": 2.0},
    {"id": "E_SHU", "name": "vertical", "order": 2,
     "pts": [[5.0, 1.2], [4.9, 5.0], [5.1, 8.8]], "primary_angle": 90.0},
    {"id": "E_PIE", "name": "left_falling", "order": 3,
     "pts": [[7.2, 1.4], [5.2, 4.6], [2.4, 8.6]], "primary_angle": 123.0},
    {"id": "E_NA", "name": "right_falling", "order": 4,
     "pts": [[2.8, 1.4], [4.8, 4.6], [8.0, 8.6]], "primary_angle": 54.0},
    {"id": "E_DIAN", "name": "dot", "order": 5,
     "pts": [[5.0, 2.6], [4.2, 4.6], [5.5, 5.4]], "primary_angle": 72.0},
    {"id": "E_ZHE", "name": "horizontal_turn", "order": 6,
     "pts": [[1.4, 2.6], [8.0, 2.4], [8.0, 7.4], [6.8, 8.6]], "primary_angle": 4.0},
    {"id": "E_HENGGOU", "name": "horizontal_hook", "order": 7,
     "pts": [[1.4, 3.0], [8.2, 2.8], [7.2, 5.2]], "primary_angle": 2.0},
    {"id": "E_SHUTI", "name": "vertical_rising", "order": 8,
     "pts": [[5.0, 1.4], [5.0, 7.4], [6.6, 6.4]], "primary_angle": 92.0},
    {"id": "E_WANGOU", "name": "curved_hook", "order": 9,
     "pts": [[4.0, 1.4], [5.6, 4.2], [5.0, 7.4], [7.0, 8.6]], "primary_angle": 88.0},
]


def exemplar_direction_bank() -> np.ndarray:
    """汇总样例所有采样段的无向方向角（度，模 180），作为方向场先验库。"""
    angles: list[float] = []
    for ex in EXEMPLARS:
        pts = np.asarray(ex["pts"], dtype=np.float64)
        dense = resample_polyline(pts * 10.0, spacing=1.0)
        angles.extend(polyline_tangents(dense).tolist())
    return np.asarray(angles, dtype=np.float32)


def build_exemplar_assets(assets_dir: str | Path, seed: int = 20261205) -> tuple[Path, Path]:
    """写出 stroke_exemplars.json 与 stroke_exemplars.png（人工标注样例表）。"""
    assets_dir = Path(assets_dir)
    assets_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed + 99)
    json_path = assets_dir / "stroke_exemplars.json"
    sheet_path = assets_dir / "stroke_exemplars.png"

    annotated = []
    for ex in EXEMPLARS:
        pts10 = np.asarray(ex["pts"], dtype=np.float64)
        dense = resample_polyline(pts10 * 10.0, spacing=2.0)
        tangents = polyline_tangents(dense)
        annotated.append({
            "id": ex["id"],
            "name": ex["name"],
            "stroke_order": ex["order"],
            "annotation": "人工标注手写笔画笔顺样例（工作台固定种子合成配套资产）",
            "grid": "10x10 normalized cell, y-down",
            "pts": ex["pts"],
            "primary_direction_deg": ex["primary_angle"],
            "sampled_directions_deg": [round(float(a), 2) for a in tangents],
        })
    bank = exemplar_direction_bank()
    write_json(json_path, {
        "schema": "stroke_exemplars/v1",
        "seed": seed,
        "direction_convention": "unoriented line angle in degrees, modulo 180, y-down screen coords",
        "direction_bank_deg": [round(float(a), 2) for a in bank],
        "exemplars": annotated,
    })

    cols, rows = 3, 3
    cell_w, cell_h = 300, 240
    sheet = Image.new("RGB", (cols * cell_w, rows * cell_h), (252, 250, 246))
    draw = ImageDraw.Draw(sheet)
    font = load_latin_font(22)
    for i, ex in enumerate(EXEMPLARS):
        r, c = divmod(i, cols)
        ox, oy = c * cell_w, r * cell_h
        draw.rectangle([ox + 8, oy + 8, ox + cell_w - 8, oy + cell_h - 8], outline=(210, 205, 195), width=2)
        pts = np.asarray(ex["pts"], dtype=np.float64)
        px = ox + 40 + pts[:, 0] / 10.0 * (cell_w - 80)
        py = oy + 45 + pts[:, 1] / 10.0 * (cell_h - 95)
        dense = resample_polyline(np.stack([px, py], axis=1), spacing=2.0)
        paint_polyline(draw, dense, width=11, fill=(28, 26, 24), rng=rng, wobble=0.8, width_var=0.12)
        draw.text((ox + 18, oy + cell_h - 34), f"{ex['id']}  #{ex['order']}  {ex['name']}",
                  fill=(60, 60, 60), font=font)
    sheet.save(sheet_path)
    return json_path, sheet_path


# ---------------------------------------------------------------- 绘制

def paint_polyline(
    draw: ImageDraw.ImageDraw,
    pts: np.ndarray,
    width: float,
    fill: Any,
    *,
    rng: random.Random | None = None,
    wobble: float = 0.0,
    width_var: float = 0.0,
    spacing: float = 2.2,
) -> np.ndarray:
    """在 PIL draw 上绘制圆头、可粗细变化的折线；返回实际使用的中心采样点。"""
    pts = np.asarray(pts, dtype=np.float64)
    if pts.shape[0] < 2:
        return pts
    dense = resample_polyline(pts, spacing=spacing)
    n = dense.shape[0]
    if wobble > 0 and rng is not None:
        off_x = np.array([rng.uniform(-1, 1) for _ in range(n)])
        off_y = np.array([rng.uniform(-1, 1) for _ in range(n)])
        kernel = np.array([0.25, 0.5, 0.25])
        off_x = np.convolve(np.pad(off_x, 1, mode="edge"), kernel, mode="valid")
        off_y = np.convolve(np.pad(off_y, 1, mode="edge"), kernel, mode="valid")
        dense = dense + np.stack([off_x * wobble, off_y * wobble], axis=1)
    widths = np.full(n, float(width), dtype=np.float64)
    if width_var > 0 and rng is not None:
        wn = np.array([rng.uniform(-1, 1) for _ in range(n)])
        wn = np.convolve(np.pad(wn, 1, mode="edge"), kernel, mode="valid")
        widths = width * (1.0 + width_var * wn)
        widths = np.clip(widths, width * 0.55, width * 1.5)
    for i in range(n - 1):
        w = max(1.0, (widths[i] + widths[i + 1]) * 0.5)
        draw.line([tuple(dense[i]), tuple(dense[i + 1])], fill=fill, width=int(round(w)))
    for i in range(n):
        r = max(0.8, widths[i] * 0.5)
        x, y = dense[i]
        draw.ellipse([x - r, y - r, x + r, y + r], fill=fill)
    return dense


def glyph_polylines(ch: str, x: float, y: float, cell: float) -> list[np.ndarray]:
    """把字库网格笔画映射为页面像素折线（无抖动）。"""
    strokes = GLYPHS.get(ch)
    if not strokes:
        raise KeyError(f"字库缺少字符: {ch!r}")
    out = []
    for stroke in strokes:
        arr = np.asarray(stroke, dtype=np.float64)
        px = np.stack([x + arr[:, 0] / 10.0 * cell, y + arr[:, 1] / 10.0 * cell], axis=1)
        out.append(px)
    return out


@dataclass
class PlacedStroke:
    sid: str
    char: str | None
    stroke_index: int
    pts_px: np.ndarray
    width_px: float
    role: str = "glyph"
    tag: str | None = None


@dataclass
class StrokeCanvas:
    """整页文字画布：RGBA 颜色层 + L 真值掩膜 + 笔画记录。"""

    width: int
    height: int
    seed: int
    rgba: Image.Image = field(init=False)
    mask_img: Image.Image = field(init=False)
    records: list[PlacedStroke] = field(default_factory=list)
    _rng: random.Random = field(init=False)

    def __post_init__(self) -> None:
        self.rgba = Image.new("RGBA", (self.width, self.height), (0, 0, 0, 0))
        self.mask_img = Image.new("L", (self.width, self.height), 0)
        self._rng = random.Random(self.seed)

    @property
    def mask(self) -> np.ndarray:
        return np.asarray(self.mask_img, dtype=np.uint8) > 127

    def add_glyph(
        self,
        ch: str,
        x: float,
        y: float,
        cell: float,
        *,
        style: str = "hand",
        color: tuple[int, int, int] = (27, 25, 23),
        alpha: int = 236,
        sid_prefix: str = "g",
        tag: str | None = None,
        width_scale: float = 1.0,
        char_index: int = 0,
    ) -> list[PlacedStroke]:
        if ch not in GLYPHS or not GLYPHS[ch]:
            raise KeyError(f"字库缺少字符: {ch!r}")
        hand = style == "hand"
        base_width = cell * (0.118 if hand else 0.082) * width_scale
        wobble = cell * 0.018 if hand else 0.0
        width_var = 0.16 if hand else 0.0
        draw_rgba = ImageDraw.Draw(self.rgba)
        draw_mask = ImageDraw.Draw(self.mask_img)
        placed: list[PlacedStroke] = []
        for si, grid_stroke in enumerate(GLYPHS[ch]):
            arr = np.asarray(grid_stroke, dtype=np.float64)
            page_pts = np.stack([x + arr[:, 0] / 10.0 * cell, y + arr[:, 1] / 10.0 * cell], axis=1)
            w_mult = self._rng.uniform(0.9, 1.12) if hand else 1.0
            w = base_width * w_mult
            dense = paint_polyline(
                draw_rgba, page_pts, w, color + (alpha,),
                rng=self._rng, wobble=wobble, width_var=width_var,
            )
            paint_polyline(draw_mask, page_pts, w, 255, rng=None, wobble=0.0, width_var=0.0)
            rec = PlacedStroke(
                sid=f"{sid_prefix}-c{char_index:02d}-s{si:02d}",
                char=ch, stroke_index=si, pts_px=dense, width_px=float(w),
                role="glyph" if hand else "print", tag=tag,
            )
            self.records.append(rec)
            placed.append(rec)
        return placed

    def add_polyline(
        self,
        pts: np.ndarray | list[list[float]],
        width: float,
        *,
        sid: str,
        color: tuple[int, int, int] = (27, 25, 23),
        alpha: int = 238,
        role: str = "annotation",
        tag: str | None = None,
        wobble: float = 1.0,
        width_var: float = 0.14,
    ) -> PlacedStroke:
        pts_arr = np.asarray(pts, dtype=np.float64)
        draw_rgba = ImageDraw.Draw(self.rgba)
        draw_mask = ImageDraw.Draw(self.mask_img)
        dense = paint_polyline(
            draw_rgba, pts_arr, width, color + (alpha,),
            rng=self._rng, wobble=wobble, width_var=width_var,
        )
        paint_polyline(draw_mask, pts_arr, width, 255, rng=None, wobble=0.0, width_var=0.0)
        rec = PlacedStroke(sid=sid, char=None, stroke_index=0, pts_px=dense,
                           width_px=float(width), role=role, tag=tag or sid)
        self.records.append(rec)
        return rec

    def add_latin(
        self,
        text: str,
        x: float,
        y: float,
        size: int,
        *,
        color: tuple[int, int, int] = (27, 25, 23),
        alpha: int = 232,
        jitter: float = 2.2,
        rotate: float = 3.5,
        tag: str | None = None,
    ) -> None:
        """逐字符渲染拉丁/数字，带随机偏移与轻微旋转，模拟手写编号。"""
        font = load_latin_font(size)
        cx = x
        for ch in text:
            if ch == " ":
                cx += size * 0.45
                continue
            bbox = font.getbbox(ch)
            cw = max(8, bbox[2] - bbox[0] + 10)
            chh = max(8, bbox[3] - bbox[1] + 10)
            tile = Image.new("RGBA", (cw, chh), (0, 0, 0, 0))
            td = ImageDraw.Draw(tile)
            td.text((5 - bbox[0], 5 - bbox[1]), ch, font=font, fill=color + (alpha,))
            angle = self._rng.uniform(-rotate, rotate)
            if abs(angle) > 0.05:
                tile = tile.rotate(angle, resample=Image.BICUBIC, expand=True)
            ox = int(cx + self._rng.uniform(-jitter, jitter))
            oy = int(y + self._rng.uniform(-jitter, jitter))
            self.rgba.paste(tile, (ox, oy), tile)
            alpha_tile = tile.split()[3]
            self.mask_img.paste(alpha_tile, (ox, oy), alpha_tile)
            cx += font.getlength(ch) * 0.92 + self._rng.uniform(0.5, 2.0)
