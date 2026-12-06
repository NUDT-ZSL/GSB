"""确定性显微图像样本生成器。

按固定场景表合成 8 位灰度显微视野（桡足类/枝角类/轮虫/硅藻），
包含重叠个体、低对比度个体、边缘裁切、离焦、重复调焦拍摄、
尺寸不符、16 位位深不符与严重光照不均等情形，并写出 manifest 与真值。
同一 seed 下生成内容完全可复现。
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .config import Config

CLASS_BASE_TONE = {
    "copepod": 78,
    "cladoceran": 96,
    "rotifer": 108,
    "diatom": 124,
}


@dataclass
class ObjectSpec:
    cls: str
    cx: float
    cy: float
    scale: float = 1.0
    angle: float = 0.0
    contrast: float = 1.0
    hard: tuple[str, ...] = ()


@dataclass
class FieldSpec:
    field_id: str
    scene_id: str
    depth_m: float
    captured_at: str
    seed: int
    objects: list[ObjectSpec]
    debris: list[tuple[float, float, float]] = field(default_factory=list)
    width: int = 640
    height: int = 480
    bit_depth: int = 8
    declared_width: int = 640
    declared_height: int = 480
    declared_bit_depth: int = 8
    blur_sigma: float = 0.7
    noise_sigma: float = 4.5
    illumination: str = "normal"
    shade: float = 0.07
    gradient: float = 0.03
    duplicate_of_scene: str | None = None


def _tone_for(scene_id: str, index: int, cls: str) -> int:
    digest = hashlib.sha256(f"{scene_id}|{index}|{cls}".encode()).hexdigest()
    jitter = int(digest[:4], 16) % 17 - 8
    return int(np.clip(CLASS_BASE_TONE[cls] + jitter, 24, 200))


def _ink(base_value: int, contrast: float) -> int:
    """contrast=1 为正常染色深度；越小越接近背景（低对比度个体）。"""
    return int(round(245.0 - contrast * (245.0 - base_value)))


def _draw_sprite(spec: ObjectSpec, tone: int) -> Image.Image:
    size = 160
    center = size / 2.0
    sprite = Image.new("L", (size, size), 255)
    draw = ImageDraw.Draw(sprite)
    scale = spec.scale
    contrast = spec.contrast
    body = _ink(tone, contrast)
    outline = _ink(max(20, tone - 38), contrast)
    dark = _ink(24, contrast)

    def width(value: float, minimum: int = 1) -> int:
        return max(minimum, int(round(value * scale)))

    if spec.cls == "copepod":
        half_len = 24.0 * scale
        half_w = 8.5 * scale
        body_cy = center + 4.0 * scale
        draw.ellipse(
            [center - half_w, body_cy - half_len, center + half_w, body_cy + half_len],
            fill=body, outline=outline, width=width(2.0),
        )
        head_r = 6.5 * scale
        head_y = center - 20.0 * scale
        draw.ellipse(
            [center - head_r, head_y - head_r, center + head_r, head_y + head_r],
            fill=outline,
        )
        antenna_width = width(2.2)
        for sign in (-1.0, 1.0):
            draw.line(
                [
                    (center + sign * 2.0 * scale, head_y + 2.0 * scale),
                    (center + sign * 10.0 * scale, center - 38.0 * scale),
                    (center + sign * 17.0 * scale, center - 52.0 * scale),
                ],
                fill=outline, width=antenna_width, joint="curve",
            )
        tail_width = width(2.0)
        tail_root = body_cy + half_len - 2.0 * scale
        draw.line(
            [(center, tail_root), (center - 7.0 * scale, center + 44.0 * scale)],
            fill=outline, width=tail_width,
        )
        draw.line(
            [(center, tail_root), (center + 7.0 * scale, center + 44.0 * scale)],
            fill=outline, width=tail_width,
        )

    elif spec.cls == "cladoceran":
        body_cx = center
        body_cy = center + 5.0 * scale
        rx = 19.0 * scale
        ry = 15.0 * scale
        draw.ellipse(
            [body_cx - rx, body_cy - ry, body_cx + rx, body_cy + ry],
            fill=body, outline=outline, width=width(2.0),
        )
        head_cx = body_cx - 11.0 * scale
        head_cy = body_cy - 13.0 * scale
        head_r = 7.5 * scale
        draw.ellipse(
            [head_cx - head_r, head_cy - head_r, head_cx + head_r, head_cy + head_r],
            fill=body, outline=outline, width=width(1.5),
        )
        eye_r = max(1.6, 2.4 * scale)
        draw.ellipse(
            [head_cx - 2.0 * scale - eye_r, head_cy - 2.0 * scale - eye_r,
             head_cx - 2.0 * scale + eye_r, head_cy - 2.0 * scale + eye_r],
            fill=dark,
        )
        draw.line(
            [(body_cx + 13.0 * scale, body_cy + 11.0 * scale),
             (body_cx + 31.0 * scale, body_cy + 27.0 * scale)],
            fill=outline, width=width(1.8),
        )
        draw.line(
            [(head_cx - 2.0 * scale, head_cy - 4.0 * scale),
             (head_cx - 13.0 * scale, head_cy - 14.0 * scale),
             (head_cx - 19.0 * scale, head_cy - 11.0 * scale)],
            fill=outline, width=width(1.6),
        )

    elif spec.cls == "rotifer":
        body_cy = center + 6.0 * scale
        rx = 13.0 * scale
        ry = 17.0 * scale
        draw.ellipse(
            [center - rx, body_cy - ry, center + rx, body_cy + ry],
            fill=body, outline=outline, width=width(1.8),
        )
        for sign in (-1.0, 1.0):
            crown_cx = center + sign * 8.0 * scale
            crown_cy = center - 13.0 * scale
            crown_r = 7.0 * scale
            draw.ellipse(
                [crown_cx - crown_r, crown_cy - crown_r,
                 crown_cx + crown_r, crown_cy + crown_r],
                outline=outline, width=width(2.0),
            )
            for tick in range(6):
                angle = math.pi * (1.02 + 0.96 * tick / 5.0)
                inner = crown_r * 0.9
                outer = crown_r + 4.0 * scale
                draw.line(
                    [
                        (crown_cx + math.cos(angle) * inner,
                         crown_cy - math.sin(angle) * inner),
                        (crown_cx + math.cos(angle) * outer,
                         crown_cy - math.sin(angle) * outer),
                    ],
                    fill=outline, width=max(1, int(round(1.2 * scale))),
                )
        draw.line(
            [(center, body_cy + ry - 2.0 * scale), (center, center + 36.0 * scale)],
            fill=outline, width=width(2.0),
        )

    elif spec.cls == "diatom":
        rx = 6.0 * scale
        ry = 24.0 * scale
        draw.ellipse(
            [center - rx, center - ry, center + rx, center + ry],
            fill=body, outline=outline, width=width(1.6),
        )
        for index in range(-3, 4):
            line_y = center + index * 6.0 * scale
            half = rx * 0.78
            draw.line(
                [(center - half, line_y), (center + half, line_y)],
                fill=_ink(70, contrast), width=max(1, int(round(1.2 * scale))),
            )
        nodule = max(1.5, 2.0 * scale)
        draw.ellipse(
            [center - nodule, center - nodule, center + nodule, center + nodule],
            fill=dark,
        )
    else:  # pragma: no cover - 场景表受控
        raise ValueError(f"未知类别: {spec.cls}")

    rotated = sprite.rotate(
        spec.angle, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=255
    )
    return rotated


def _paste_sprite(scene: Image.Image, sprite: Image.Image, cx: float, cy: float) -> list[int]:
    """把精灵的墨水像素贴到场景，支持负坐标裁切；返回墨水包围盒（整图坐标）。

    精灵背景为 255、墨迹为暗灰；用二值墨水掩膜作为 paste mask，
    使墨迹灰度（含旋转/抗锯齿中间值）按原样覆盖背景。
    """
    ax = int(round(cx - sprite.width / 2.0))
    ay = int(round(cy - sprite.height / 2.0))
    ink_mask = sprite.point(lambda value: 255 if int(value) < 250 else 0)
    width, height = scene.size
    src_x0 = max(0, -ax)
    src_y0 = max(0, -ay)
    dst_x0 = max(0, ax)
    dst_y0 = max(0, ay)
    src_x1 = sprite.width - max(0, ax + sprite.width - width)
    src_y1 = sprite.height - max(0, ay + sprite.height - height)
    if src_x1 > src_x0 and src_y1 > src_y0:
        piece = sprite.crop((src_x0, src_y0, src_x1, src_y1))
        piece_mask = ink_mask.crop((src_x0, src_y0, src_x1, src_y1))
        scene.paste(piece, (dst_x0, dst_y0), mask=piece_mask)
    bbox = ink_mask.getbbox()
    if bbox is None:
        return [0, 0, 0, 0]
    return [
        max(0, bbox[0] + ax),
        max(0, bbox[1] + ay),
        min(width, bbox[2] + ax),
        min(height, bbox[3] + ay),
    ]


def _background_array(spec: FieldSpec) -> np.ndarray:
    height, width = spec.height, spec.width
    y_grid, x_grid = np.mgrid[0:height, 0:width]
    xn = x_grid / max(1, width - 1)
    yn = y_grid / max(1, height - 1)
    radial = np.clip((xn - 0.5) ** 2 + (yn - 0.5) ** 2, 0.0, 0.5) / 0.5
    if spec.illumination == "severe":
        illum = 1.0 - 0.42 * radial - 0.16 * (xn - 0.5)
    else:
        illum = 1.0 - spec.shade * radial - spec.gradient * (xn - 0.5)
    return np.clip(240.0 * illum, 60.0, 255.0)


def render_field(spec: FieldSpec, scene_id_for_tone: str | None = None) -> tuple[Image.Image, list[dict]]:
    """渲染单个视野，返回 (PIL 图像, 真值对象列表)。"""
    tone_scene = scene_id_for_tone or spec.scene_id
    background = Image.fromarray(_background_array(spec).astype(np.uint8), mode="L")
    draw = ImageDraw.Draw(background)
    for debris_x, debris_y, radius in spec.debris:
        shade = int(120 + (int(debris_x * 13 + debris_y * 7) % 60))
        draw.ellipse(
            [debris_x - radius, debris_y - radius, debris_x + radius, debris_y + radius],
            fill=shade,
        )

    truth_objects: list[dict] = []
    for index, obj_spec in enumerate(spec.objects):
        tone = _tone_for(tone_scene, index, obj_spec.cls)
        sprite = _draw_sprite(obj_spec, tone)
        bbox = _paste_sprite(background, sprite, obj_spec.cx, obj_spec.cy)
        object_id = f"{spec.field_id}-O{index + 1:02d}"
        scene_object_id = f"{tone_scene}-O{index + 1:02d}"
        truth_objects.append(
            {
                "object_id": object_id,
                "scene_object_id": scene_object_id,
                "class": obj_spec.cls,
                "cx": float(obj_spec.cx),
                "cy": float(obj_spec.cy),
                "bbox": [float(v) for v in bbox],
                "scale": float(obj_spec.scale),
                "angle": float(obj_spec.angle),
                "contrast": float(obj_spec.contrast),
                "hard": list(obj_spec.hard),
            }
        )

    image = background.filter(ImageFilter.GaussianBlur(radius=spec.blur_sigma))
    rng = np.random.default_rng(spec.seed)
    array = np.asarray(image, dtype=np.float32)
    array += rng.normal(0.0, spec.noise_sigma, size=array.shape).astype(np.float32)
    array = np.clip(array, 0.0, 255.0)
    image = Image.fromarray(array.astype(np.uint8), mode="L")
    return image, truth_objects


def build_scenario() -> list[FieldSpec]:
    """固定场景表：3 个水层、9 个标准场景 + 2 张重复调焦图 + 3 张异常记录。"""
    fields: list[FieldSpec] = []

    # ---------------- 表层 0.5 m：F01-F03 ----------------
    fields.append(FieldSpec(
        field_id="F01", scene_id="S01", depth_m=0.5,
        captured_at="2026-05-18T08:55:00", seed=1001,
        objects=[
            ObjectSpec("copepod", 120, 110, 1.00, -20),
            ObjectSpec("cladoceran", 300, 92, 1.00, 10),
            ObjectSpec("rotifer", 470, 140, 1.00, 0),
            ObjectSpec("diatom", 200, 300, 1.00, 35),
            ObjectSpec("copepod", 430, 330, 0.90, 70),
            ObjectSpec("cladoceran", 120, 382, 0.85, -15),
        ],
        debris=[(250, 180, 3.2), (560, 250, 2.4)],
    ))
    fields.append(FieldSpec(
        field_id="F02", scene_id="S02", depth_m=0.5,
        captured_at="2026-05-18T09:02:00", seed=1002,
        objects=[
            ObjectSpec("copepod", 288, 232, 1.00, 25),
            ObjectSpec("cladoceran", 312, 248, 0.95, -20),
            ObjectSpec("rotifer", 120, 120, 1.00, 5),
            ObjectSpec("diatom", 520, 100, 1.00, -40),
            ObjectSpec("copepod", 150, 380, 0.90, -60),
            ObjectSpec("cladoceran", 500, 380, 1.05, 20),
        ],
        debris=[(380, 180, 2.8)],
    ))
    fields.append(FieldSpec(
        field_id="F03", scene_id="S03", depth_m=0.5,
        captured_at="2026-05-18T09:09:00", seed=1003,
        objects=[
            ObjectSpec("copepod", 236, 214, 1.05, 10),
            ObjectSpec("copepod", 272, 232, 0.95, -35),
            ObjectSpec("cladoceran", 480, 200, 0.90, 8, contrast=0.28, hard=("low_confidence",)),
            ObjectSpec("diatom", 120, 260, 1.00, 80),
            ObjectSpec("rotifer", 420, 380, 1.00, -8),
            ObjectSpec("cladoceran", 180, 402, 0.80, 0),
        ],
        debris=[(330, 330, 2.6), (90, 120, 3.0)],
    ))

    # ---------------- 中层 10 m：F04-F06 ----------------
    fields.append(FieldSpec(
        field_id="F04", scene_id="S04", depth_m=10.0,
        captured_at="2026-05-18T09:16:00", seed=2001,
        objects=[
            ObjectSpec("cladoceran", 150, 120, 1.00, 0),
            ObjectSpec("copepod", 350, 110, 1.00, -15),
            ObjectSpec("diatom", 520, 180, 1.00, 10),
            ObjectSpec("rotifer", 120, 300, 1.00, 12),
            ObjectSpec("copepod", 330, 330, 0.85, 55),
            ObjectSpec("cladoceran", 500, 360, 1.10, -10),
        ],
        debris=[(250, 220, 2.5), (600, 430, 3.1)],
    ))
    fields.append(FieldSpec(
        field_id="F05", scene_id="S05", depth_m=10.0,
        captured_at="2026-05-18T09:23:00", seed=2002,
        objects=[
            ObjectSpec("cladoceran", 288, 228, 1.15, 12),
            ObjectSpec("cladoceran", 308, 248, 0.52, -12, hard=("abnormal_split_area",)),
            ObjectSpec("copepod", 120, 120, 1.00, 30),
            ObjectSpec("rotifer", 520, 120, 1.00, 0),
            ObjectSpec("diatom", 150, 400, 1.00, -20),
            ObjectSpec("cladoceran", 480, 400, 0.90, 25),
        ],
        debris=[(400, 150, 2.7)],
    ))
    fields.append(FieldSpec(
        field_id="F06", scene_id="S06", depth_m=10.0,
        captured_at="2026-05-18T09:30:00", seed=2003,
        blur_sigma=1.7, noise_sigma=6.0,
        objects=[
            ObjectSpec("copepod", 140, 140, 0.95, -25),
            ObjectSpec("cladoceran", 330, 120, 0.95, 5),
            ObjectSpec("rotifer", 520, 160, 0.90, -6),
            ObjectSpec("diatom", 200, 330, 1.00, 50),
            ObjectSpec("rotifer", 470, 360, 0.85, 10, contrast=0.32, hard=("low_confidence",)),
            ObjectSpec("cladoceran", 120, 424, 0.85, 0),
        ],
        debris=[(300, 250, 2.4)],
    ))

    # ---------------- 深层 25 m：F07-F09 + 重复 F10/F11 ----------------
    fields.append(FieldSpec(
        field_id="F07", scene_id="S07", depth_m=25.0,
        captured_at="2026-05-18T09:37:00", seed=3001,
        objects=[
            ObjectSpec("cladoceran", 262, 202, 1.05, 5),
            ObjectSpec("cladoceran", 286, 224, 0.95, -25),
            ObjectSpec("copepod", 120, 120, 1.00, -10),
            ObjectSpec("diatom", 520, 100, 1.00, 25),
            ObjectSpec("rotifer", 150, 380, 1.00, 0),
            ObjectSpec("copepod", 480, 380, 0.90, -50),
            ObjectSpec("cladoceran", 350, 402, 0.80, 15),
        ],
        debris=[(220, 300, 2.6), (560, 260, 2.2)],
    ))
    fields.append(FieldSpec(
        field_id="F08", scene_id="S08", depth_m=25.0,
        captured_at="2026-05-18T09:45:00", seed=3002,
        objects=[
            ObjectSpec("cladoceran", 10, 170, 1.00, 0, hard=("edge_truncated",)),
            ObjectSpec("copepod", 200, 120, 1.00, 20),
            ObjectSpec("cladoceran", 380, 150, 1.00, -15),
            ObjectSpec("rotifer", 560, 220, 0.90, 0),
            ObjectSpec("diatom", 250, 360, 1.00, -30),
            ObjectSpec("copepod", 470, 380, 0.95, 60),
            ObjectSpec("cladoceran", 120, 424, 0.90, 0),
        ],
        debris=[(320, 260, 2.5)],
    ))
    fields.append(FieldSpec(
        field_id="F09", scene_id="S09", depth_m=25.0,
        captured_at="2026-05-18T09:52:00", seed=3003,
        objects=[
            ObjectSpec("cladoceran", 300, 220, 1.00, 10),
            ObjectSpec("copepod", 344, 236, 0.95, -50),
            ObjectSpec("cladoceran", 320, 272, 0.70, 30),
            ObjectSpec("rotifer", 120, 120, 1.00, 0),
            ObjectSpec("diatom", 540, 120, 1.00, -15),
            ObjectSpec("copepod", 150, 400, 1.00, 40),
            ObjectSpec("cladoceran", 500, 400, 0.95, -5),
        ],
        debris=[(230, 150, 2.3), (420, 330, 2.8)],
    ))

    # ---- 同一视野调焦重复拍摄（与 F07/F08 同场景、时间接近、图像高度相似）----
    fields.append(FieldSpec(
        field_id="F10", scene_id="S07", depth_m=25.0,
        captured_at="2026-05-18T09:38:30", seed=3101,
        blur_sigma=1.35, noise_sigma=7.0,
        objects=[
            ObjectSpec("cladoceran", 262, 202, 1.05, 5),
            ObjectSpec("cladoceran", 286, 224, 0.95, -25),
            ObjectSpec("copepod", 120, 120, 1.00, -10),
            ObjectSpec("diatom", 520, 100, 1.00, 25),
            ObjectSpec("rotifer", 150, 380, 1.00, 0),
            ObjectSpec("copepod", 480, 380, 0.90, -50),
            ObjectSpec("cladoceran", 350, 402, 0.80, 15),
        ],
        debris=[(220, 300, 2.6), (560, 260, 2.2)],
        duplicate_of_scene="S07",
    ))
    fields.append(FieldSpec(
        field_id="F11", scene_id="S08", depth_m=25.0,
        captured_at="2026-05-18T09:47:30", seed=3102,
        blur_sigma=1.10, noise_sigma=6.5,
        objects=[
            ObjectSpec("cladoceran", 10, 170, 1.00, 0, hard=("edge_truncated",)),
            ObjectSpec("copepod", 200, 120, 1.00, 20),
            ObjectSpec("cladoceran", 380, 150, 1.00, -15),
            ObjectSpec("rotifer", 560, 220, 0.90, 0),
            ObjectSpec("diatom", 250, 360, 1.00, -30),
            ObjectSpec("copepod", 470, 380, 0.95, 60),
            ObjectSpec("cladoceran", 120, 424, 0.90, 0),
        ],
        debris=[(320, 260, 2.5)],
        duplicate_of_scene="S08",
    ))

    # ---------------- 异常记录：尺寸不符 / 位深不符 / 光照不均 ----------------
    fields.append(FieldSpec(
        field_id="F12", scene_id="S12", depth_m=15.0,
        captured_at="2026-05-18T10:00:00", seed=4001,
        width=480, height=640,  # 实际图像为竖幅 480x640
        declared_width=640, declared_height=480,  # 记录声明为标准 640x480
        objects=[
            ObjectSpec("copepod", 120, 120, 1.0, 20),
            ObjectSpec("cladoceran", 330, 200, 1.0, 0),
            ObjectSpec("rotifer", 200, 420, 1.0, 0),
            ObjectSpec("diatom", 360, 520, 1.0, 30),
        ],
        debris=[(90, 300, 2.6)],
    ))
    fields.append(FieldSpec(
        field_id="F13", scene_id="S13", depth_m=15.0,
        captured_at="2026-05-18T10:05:00", seed=4002,
        bit_depth=16, declared_bit_depth=8,
        objects=[
            ObjectSpec("cladoceran", 150, 130, 1.0, 0),
            ObjectSpec("copepod", 360, 120, 1.0, -20),
            ObjectSpec("diatom", 520, 200, 1.0, 15),
            ObjectSpec("rotifer", 180, 340, 1.0, 0),
            ObjectSpec("cladoceran", 470, 380, 0.95, 20),
        ],
        debris=[(300, 260, 2.4)],
    ))
    fields.append(FieldSpec(
        field_id="F14", scene_id="S14", depth_m=15.0,
        captured_at="2026-05-18T10:10:00", seed=4003,
        illumination="severe",
        objects=[
            ObjectSpec("copepod", 130, 120, 1.0, -15),
            ObjectSpec("cladoceran", 320, 100, 1.0, 10),
            ObjectSpec("rotifer", 510, 150, 1.0, 0),
            ObjectSpec("diatom", 200, 300, 1.0, 40),
            ObjectSpec("copepod", 440, 330, 0.9, 65),
            ObjectSpec("cladoceran", 130, 390, 0.9, -10),
        ],
        debris=[(350, 220, 2.8)],
    ))
    return fields


def _write_manifest_row(config: Config, spec: FieldSpec) -> dict:
    return {
        "field_id": spec.field_id,
        "image_file": f"images/field_{spec.field_id}.png",
        "scene_id": spec.scene_id,
        "depth_m": f"{spec.depth_m:g}",
        "captured_at": spec.captured_at,
        "field_area_mm2": f"{config.field_area_mm2:.4f}",
        "chamber_depth_mm": f"{config.chamber_depth_mm:.2f}",
        "count_volume_ml": f"{config.count_volume_ml:.6f}",
        "concentration_factor": f"{config.concentration_factor:g}",
        "expected_width": spec.declared_width,
        "expected_height": spec.declared_height,
        "expected_bit_depth": spec.declared_bit_depth,
        "note": spec.duplicate_of_scene or "",
    }


MANIFEST_COLUMNS = [
    "field_id", "image_file", "scene_id", "depth_m", "captured_at",
    "field_area_mm2", "chamber_depth_mm", "count_volume_ml",
    "concentration_factor", "expected_width", "expected_height",
    "expected_bit_depth", "note",
]


def generate_dataset(
    data_dir: str | Path,
    config: Config | None = None,
) -> dict:
    """生成完整样本数据集（图像 + manifest.csv + ground_truth.json + meta）。"""
    config = config or Config()
    data_dir = Path(data_dir)
    image_dir = data_dir / "images"
    image_dir.mkdir(parents=True, exist_ok=True)

    specs = build_scenario()
    manifest_rows: list[dict] = []
    truth_fields: list[dict] = []
    image_hashes: dict[str, str] = {}

    for spec in specs:
        image, objects = render_field(spec)
        image_path = image_dir / f"field_{spec.field_id}.png"
        if spec.bit_depth == 16:
            array16 = (np.asarray(image, dtype=np.uint16) * 257)
            Image.fromarray(array16).save(image_path, format="PNG")
        else:
            image.save(image_path, format="PNG")
        digest = hashlib.sha256(image_path.read_bytes()).hexdigest()
        image_hashes[spec.field_id] = digest
        manifest_rows.append(_write_manifest_row(config, spec))
        truth_fields.append({
            "field_id": spec.field_id,
            "image_file": f"images/field_{spec.field_id}.png",
            "scene_id": spec.scene_id,
            "depth_m": spec.depth_m,
            "captured_at": spec.captured_at,
            "width": spec.width,
            "height": spec.height,
            "bit_depth": spec.bit_depth,
            "declared_width": spec.declared_width,
            "declared_height": spec.declared_height,
            "declared_bit_depth": spec.declared_bit_depth,
            "blur_sigma": spec.blur_sigma,
            "noise_sigma": spec.noise_sigma,
            "objects": objects,
        })

    import csv

    manifest_path = data_dir / "manifest.csv"
    with manifest_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=MANIFEST_COLUMNS)
        writer.writeheader()
        writer.writerows(manifest_rows)

    ground_truth = {
        "generator": "plankton_counter.generator.generate_dataset",
        "seed": config.seed,
        "parameters": {
            "image_width": config.image_width,
            "image_height": config.image_height,
            "bit_depth": config.bit_depth,
            "pixel_size_mm": config.pixel_size_mm,
            "field_area_mm2": config.field_area_mm2,
            "chamber_depth_mm": config.chamber_depth_mm,
            "count_volume_ml": config.count_volume_ml,
            "concentration_factor": config.concentration_factor,
        },
        "classes_zh": {
            "copepod": "桡足类",
            "cladoceran": "枝角类",
            "rotifer": "轮虫",
            "diatom": "硅藻",
        },
        "fields": truth_fields,
        "dedup_truth": [
            {"group_id": "DUP-G1", "keeper": "F07", "members": ["F07", "F10"], "scene_id": "S07"},
            {"group_id": "DUP-G2", "keeper": "F08", "members": ["F08", "F11"], "scene_id": "S08"},
        ],
        "rejection_truth": {
            "F12": "size_mismatch",
            "F13": "bitdepth_mismatch",
            "F14": "illumination_uneven",
        },
        "review_truth": [
            {"field_id": "F03", "object_id": "F03-O03", "reasons": ["low_confidence"]},
            {"field_id": "F05", "object_id": "F05-O02", "reasons": ["abnormal_split_area"]},
            {"field_id": "F06", "object_id": "F06-O05", "reasons": ["low_confidence"]},
            {"field_id": "F08", "object_id": "F08-O01", "reasons": ["edge_truncated"]},
            {"field_id": "F11", "object_id": "F11-O01", "reasons": ["edge_truncated"]},
        ],
        "image_sha256": image_hashes,
    }
    (data_dir / "ground_truth.json").write_text(
        json.dumps(ground_truth, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    meta = {
        "seed": config.seed,
        "num_fields": len(specs),
        "num_objects": sum(len(spec.objects) for spec in specs),
        "data_dir": str(data_dir),
        "image_sha256": image_hashes,
    }
    (data_dir / "generation_meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return meta
