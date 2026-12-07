"""确定性喷码灰度图像生成器。

同一随机种子两次生成的图像与真值逐字节一致；真值仅供核对，不进入解码链路。
"""

import json
import os

import numpy as np
from PIL import Image

from .errors import E_SEED_INVALID, E_FRAME_INVALID, InkjetQCError
from .glyphs import ALPHABET, GLYPH_H, GLYPH_W, glyph_matrix

IMG_W = 480
IMG_H = 260
SCALE = 3
DOT = 1
LINE_Y = (92, 172)
BG_VALUE = 232
INK_VALUE = 26


def _validate_seed(seed):
    if not isinstance(seed, int) or isinstance(seed, bool) or seed < 0:
        raise InkjetQCError(E_SEED_INVALID, f"随机种子必须是非负整数，收到 {seed!r}")


def _draw_dot(canvas, cy, cx, rng):
    radius = DOT - 1 if rng.random() < 0.15 else DOT
    dy, dx = int(rng.randint(-1, 2)), int(rng.randint(-1, 2))
    top, left = cy - radius + dy, cx - radius + dx
    h = 2 * radius + 1
    y0, x0 = max(0, top), max(0, left)
    y1, x1 = min(IMG_H, top + h), min(IMG_W, left + h)
    if y1 > y0 and x1 > x0:
        ink = int(rng.randint(18, 38))
        canvas[y0:y1, x0:x1] = np.minimum(canvas[y0:y1, x0:x1], ink)


def _plan_fields(rng, frame_index, master_rng):
    letters = "ABLN P"
    prefix = "".join(letters[int(master_rng.randint(0, 5))] for _ in range(2))
    digits = "".join(str(int(master_rng.randint(0, 10))) for _ in range(5))
    batch = f"{prefix}-{digits}"
    hour = int(master_rng.randint(6, 22))
    minute = int(master_rng.randint(0, 60))
    time_text = f"{hour:02d}:{minute:02d}"
    line1 = list(batch + " " + time_text)
    line2 = list("L" + "".join(str(int(master_rng.randint(0, 10))) for _ in range(7)))

    defects = {"touch": {}, "broken": {}}
    if frame_index > 0:
        digit_positions = [i for i, ch in enumerate(line1) if ch.isdigit()]
        pair_anchor = int(digit_positions[int(rng.randint(0, len(digit_positions) - 1))])
        defects["touch"]["line_0"] = [pair_anchor, pair_anchor + 1]
        break_anchor = int(digit_positions[int(rng.randint(0, len(digit_positions)))])
        defects["broken"]["line_0"] = [break_anchor]
        if frame_index >= 2:
            defects["broken"]["line_1"] = [int(rng.randint(1, len(line2)))]
    return line1, line2, defects


def _render_line(canvas, chars, base_y, rng, line_key, defects):
    advance = GLYPH_W * SCALE + 7
    total = len(chars) * advance - 7
    start_x = (IMG_W - total) // 2
    angle = float(rng.uniform(-0.07, 0.07))
    curve_amp = float(rng.uniform(3.5, 5.5))
    phase = float(rng.uniform(0.0, np.pi))
    char_records = []
    ink_cells = []

    for index, ch in enumerate(chars):
        origin_x = start_x + index * advance
        if ch == " ":
            char_records.append(
                {
                    "index": index,
                    "char": ch,
                    "origin": [origin_x, base_y],
                    "advance": advance,
                    "space": True,
                }
            )
            continue
        matrix = glyph_matrix(ch)
        is_touch = line_key in defects["touch"] and index in defects["touch"][line_key]
        is_broken = line_key in defects["broken"] and index in defects["broken"][line_key]
        local_gap = -3 if is_touch else int(rng.randint(-1, 2))
        cells = []
        for gy in range(GLYPH_H):
            for gx in range(GLYPH_W):
                if matrix[gy, gx] == 0:
                    continue
                if is_broken and gy in (1, 5) and int(rng.random() * 3) == 0:
                    continue
                bx = origin_x + gx * SCALE + 1 + local_gap
                by = base_y + gy * SCALE + 1
                shift = curve_amp * np.sin((bx - start_x) * 2 * np.pi / (IMG_W - 2 * start_x) + phase)
                cx = int(round(bx + np.tan(angle) * (by - base_y)))
                cy = int(round(by + shift))
                cells.append((cy, cx))
                ink_cells.append((cy, cx))
        for cy, cx in cells:
            _draw_dot(canvas, cy, cx, rng)
        width = GLYPH_W * SCALE + local_gap
        char_records.append(
            {
                "index": index,
                "char": ch,
                "origin": [origin_x, base_y],
                "size": [width, GLYPH_H * SCALE],
                "advance": advance,
                "touch": is_touch,
                "broken": is_broken,
                "space": False,
            }
        )

    if ink_cells:
        ys = np.array([p[0] for p in ink_cells])
        xs = np.array([p[1] for p in ink_cells])
        line_box = [
            int(xs.min()) - 10,
            int(ys.min()) - 10,
            int(xs.max()) + 11,
            int(ys.max()) + 11,
        ]
    else:
        line_box = [start_x, base_y - 10, start_x + total, base_y + GLYPH_H * SCALE + 10]
    geometry = {"angle": angle, "curve_amp": curve_amp, "phase": phase, "base_y": base_y}
    return char_records, line_box, geometry


def render_frame(seed, frame_index):
    _validate_seed(seed)
    if not isinstance(frame_index, int) or isinstance(frame_index, bool) or frame_index < 0:
        raise InkjetQCError(E_FRAME_INVALID, f"帧序号必须是非负整数，收到 {frame_index!r}")

    rng = np.random.RandomState((seed * 100003 + frame_index * 9176 + 17) % (2 ** 32))
    master_rng = np.random.RandomState((seed * 7919 + 101) % (2 ** 32))
    line1, line2, defects = _plan_fields(rng, frame_index, master_rng)
    noise = rng.randint(0, 13, size=(IMG_H, IMG_W), dtype=np.int16)
    canvas = np.full((IMG_H, IMG_W), BG_VALUE, dtype=np.int16) - noise
    canvas = np.clip(canvas, 0, 255)

    records1, box1, geo1 = _render_line(canvas, line1, LINE_Y[0], rng, "line_0", defects)
    records2, box2, geo2 = _render_line(canvas, line2, LINE_Y[1], rng, "line_1", defects)
    image = canvas.astype(np.uint8)
    truth = {
        "seed": seed,
        "frame_index": frame_index,
        "image_size": [IMG_W, IMG_H],
        "defects": defects,
        "lines": [
            {
                "line_key": "line_0",
                "text": "".join(line1),
                "line_box": box1,
                "geometry": geo1,
                "characters": records1,
            },
            {
                "line_key": "line_1",
                "text": "".join(line2),
                "line_box": box2,
                "geometry": geo2,
                "characters": records2,
            },
        ],
    }
    return image, truth


def generate_dataset(seed, frame_count, output_dir=None):
    """生成多帧确定性样本；output_dir 给定时写入 PNG 与 truth JSON。"""
    _validate_seed(seed)
    if not isinstance(frame_count, int) or isinstance(frame_count, bool) or frame_count <= 0:
        raise InkjetQCError(E_FRAME_INVALID, f"帧数必须是正整数，收到 {frame_count!r}")
    frames = []
    for frame_index in range(frame_count):
        image, truth = render_frame(seed, frame_index)
        frames.append({"image": image, "truth": truth})

    if output_dir is not None:
        os.makedirs(output_dir, exist_ok=True)
        for frame_index, frame in enumerate(frames):
            image_path = os.path.join(output_dir, f"frame_{frame_index:03d}.png")
            truth_path = os.path.join(output_dir, f"frame_{frame_index:03d}.truth.json")
            Image.fromarray(frame["image"], mode="L").save(image_path, format="PNG", compress_level=6)
            with open(truth_path, "w", encoding="utf-8") as handle:
                json.dump(frame["truth"], handle, ensure_ascii=False, indent=2, sort_keys=True)
    return frames
