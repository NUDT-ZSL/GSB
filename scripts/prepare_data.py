"""Generate deterministic local reference images and storyboard samples."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter


ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"


def vertical_gradient(
    size: tuple[int, int],
    top: tuple[int, int, int],
    bottom: tuple[int, int, int],
    seed: int,
    grain: float = 0.015,
) -> Image.Image:
    width, height = size
    positions = np.linspace(0.0, 1.0, height)[:, None, None]
    top_color = np.asarray(top, dtype=np.float64)
    bottom_color = np.asarray(bottom, dtype=np.float64)
    rows = top_color * (1.0 - positions) + bottom_color * positions
    image = np.repeat(rows, width, axis=1)
    rng = np.random.RandomState(seed)
    noise = rng.normal(0.0, grain * 255.0, image.shape)
    image = np.clip(image + noise, 0.0, 255.0)
    return Image.fromarray(np.uint8(image), mode="RGB")


def character_portrait(
    palette: dict[str, tuple[int, int, int]],
    seed: int,
    size: tuple[int, int] = (512, 512),
    motif: str = "coat",
) -> Image.Image:
    width, height = size
    scale = 2
    image = vertical_gradient(
        (width, height),
        palette["background_top"],
        palette["background_bottom"],
        seed,
        grain=0.012,
    )
    draw = ImageDraw.Draw(image, "RGBA")
    draw.ellipse(
        [
            int(width * 0.12),
            int(height * 0.08),
            int(width * 0.92),
            int(height * 1.10),
        ],
        fill=(*palette["halo"], 72),
    )
    overlay = Image.new("RGBA", (width * scale, height * scale), (0, 0, 0, 0))
    portrait = ImageDraw.Draw(overlay, "RGBA")

    def box(region: tuple[float, float, float, float]) -> tuple[int, int, int, int]:
        return (
            int(region[0] * width * scale),
            int(region[1] * height * scale),
            int((region[0] + region[2]) * width * scale),
            int((region[1] + region[3]) * height * scale),
        )

    cloth = (*palette["cloth"], 255)
    cloth_shadow = tuple(max(0, int(value * 0.60)) for value in palette["cloth"]) + (255,)
    cloth_light = tuple(min(255, int(value * 1.22)) for value in palette["cloth"]) + (255,)
    skin = (*palette["skin"], 255)
    skin_shadow = tuple(max(0, int(value * 0.78)) for value in palette["skin"]) + (255,)
    hair = (*palette["hair"], 255)
    accent = (*palette["accent"], 235)

    portrait.polygon(
        [
            (int(width * 0.06 * scale), int(height * 0.98 * scale)),
            (int(width * 0.27 * scale), int(height * 0.57 * scale)),
            (int(width * 0.73 * scale), int(height * 0.57 * scale)),
            (int(width * 0.94 * scale), int(height * 0.98 * scale)),
        ],
        fill=cloth,
    )
    portrait.polygon(
        [
            (int(width * 0.27 * scale), int(height * 0.57 * scale)),
            (int(width * 0.50 * scale), int(height * 0.98 * scale)),
            (int(width * 0.45 * scale), int(height * 0.98 * scale)),
            (int(width * 0.35 * scale), int(height * 0.61 * scale)),
        ],
        fill=cloth_shadow,
    )
    portrait.rectangle(box((0.42, 0.46, 0.16, 0.18)), fill=skin)
    portrait.ellipse(box((0.31, 0.10, 0.38, 0.45)), fill=hair)
    portrait.ellipse(box((0.33, 0.23, 0.34, 0.24)), fill=skin)
    portrait.ellipse(box((0.36, 0.13, 0.28, 0.16)), fill=skin_shadow)
    portrait.pieslice(
        box((0.33, 0.20, 0.34, 0.25)),
        start=177,
        end=363,
        fill=skin,
    )
    portrait.ellipse(box((0.39, 0.19, 0.035, 0.035)), fill=(20, 24, 24, 255))
    portrait.ellipse(box((0.575, 0.19, 0.035, 0.035)), fill=(20, 24, 24, 255))
    portrait.line(
        [
            (int(width * 0.45 * scale), int(height * 0.39 * scale)),
            (int(width * 0.57 * scale), int(height * 0.39 * scale)),
        ],
        fill=(82, 48, 47, 230),
        width=3 * scale,
    )
    portrait.line(
        [
            (int(width * 0.39 * scale), int(height * 0.62 * scale)),
            (int(width * 0.50 * scale), int(height * 0.94 * scale)),
        ],
        fill=cloth_light,
        width=5 * scale,
    )
    portrait.line(
        [
            (int(width * 0.61 * scale), int(height * 0.62 * scale)),
            (int(width * 0.50 * scale), int(height * 0.94 * scale)),
        ],
        fill=accent,
        width=4 * scale,
    )
    portrait.rectangle(
        box((0.27, 0.72, 0.10, 0.04)),
        fill=accent,
    )
    if motif == "scarf":
        portrait.polygon(
            [
                (int(width * 0.35 * scale), int(height * 0.55 * scale)),
                (int(width * 0.65 * scale), int(height * 0.55 * scale)),
                (int(width * 0.60 * scale), int(height * 0.67 * scale)),
                (int(width * 0.40 * scale), int(height * 0.67 * scale)),
            ],
            fill=accent,
        )
    elif motif == "badge":
        portrait.ellipse(
            box((0.44, 0.70, 0.08, 0.08)),
            fill=(210, 208, 164, 230),
            outline=(30, 30, 24, 255),
            width=scale,
        )
    final = Image.alpha_composite(image.convert("RGBA"), overlay.resize((width, height)))
    return final.convert("RGB").filter(ImageFilter.GaussianBlur(radius=0.35))


def rooftop_scene(seed: int) -> Image.Image:
    width, height = 512, 512
    image = vertical_gradient(
        (width, height), (9, 23, 37), (31, 63, 72), seed, grain=0.014
    )
    draw = ImageDraw.Draw(image, "RGBA")
    rng = np.random.RandomState(seed)
    horizon = 335
    for index in range(26):
        building_width = int(rng.uniform(18, 55))
        building_height = int(rng.uniform(45, 185))
        left = int(rng.uniform(0, width))
        top = horizon - building_height
        draw.rectangle(
            [left, top, left + building_width, horizon + 5],
            fill=(13, 35, 44, 235),
        )
        for window in range(int(rng.uniform(2, 7))):
            window_left = left + int(rng.uniform(3, max(4, building_width - 6)))
            window_top = top + int(rng.uniform(5, max(6, building_height - 8)))
            draw.rectangle(
                [
                    window_left,
                    window_top,
                    window_left + 4,
                    window_top + 6,
                ],
                fill=(180, 202, 154, int(rng.uniform(80, 210))),
            )
    draw.rectangle([0, horizon, width, height], fill=(21, 38, 39, 240))
    for line_index in range(42):
        left = int(rng.uniform(0, width))
        top = int(rng.uniform(30, 420))
        length = int(rng.uniform(18, 110))
        draw.line(
            [left, top, left + int(rng.uniform(2, 9)), top + length],
            fill=(157, 199, 205, int(rng.uniform(45, 135))),
            width=1,
        )
    draw.line([0, 356, width, 356], fill=(169, 188, 160, 150), width=4)
    for rail in range(9):
        left = int(rail * width / 8)
        draw.line(
            [left, 356, left, 482],
            fill=(151, 173, 153, 130),
            width=3,
        )
    return image


def warehouse_scene(seed: int) -> Image.Image:
    width, height = 512, 512
    image = vertical_gradient(
        (width, height), (20, 22, 22), (54, 44, 33), seed, grain=0.018
    )
    draw = ImageDraw.Draw(image, "RGBA")
    rng = np.random.RandomState(seed)
    for column in range(7):
        left = int(24 + column * 68)
        draw.rectangle(
            [left, 90, left + 52, 365],
            fill=(19, 35, 39, 220),
            outline=(12, 20, 20, 255),
            width=2,
        )
        draw.rectangle(
            [left + 7, 120, left + 45, 188],
            fill=(69, 110, 112, 115),
            outline=(141, 159, 140, 135),
            width=2,
        )
        draw.line([left + 26, 120, left + 26, 188], fill=(141, 159, 140, 115), width=1)
    for box_index in range(11):
        left = int(rng.uniform(8, 430))
        top = int(rng.uniform(355, 458))
        box_width = int(rng.uniform(35, 72))
        box_height = int(rng.uniform(28, 72))
        draw.rectangle(
            [left, top, left + box_width, top + box_height],
            fill=(48, 37, 27, 230),
            outline=(137, 124, 92, 150),
            width=2,
        )
        draw.line([left, top + 12, left + box_width, top + 12], fill=(106, 96, 73, 110), width=2)
    for line_index in range(30):
        left = int(rng.uniform(0, width))
        top = int(rng.uniform(20, 360))
        draw.line(
            [left, top, left + int(rng.uniform(2, 7)), top + int(rng.uniform(12, 85))],
            fill=(151, 185, 184, int(rng.uniform(30, 95))),
            width=1,
        )
    return image


def corridor_scene(seed: int) -> Image.Image:
    width, height = 512, 512
    image = vertical_gradient(
        (width, height), (14, 29, 34), (39, 48, 41), seed, grain=0.016
    )
    draw = ImageDraw.Draw(image, "RGBA")
    vanishing = (282, 236)
    for index in range(10):
        fraction = index / 10.0
        left = int(fraction * 220)
        right = int(width - fraction * 220)
        top = int(30 + fraction * 185)
        bottom = int(height - fraction * 120)
        draw.rectangle(
            [left, top, right, bottom],
            outline=(52, 98, 104, int(148 - fraction * 85)),
            width=2,
        )
    for index in range(6):
        fraction = index / 6.0
        left = int(17 + fraction * 58)
        top = int(152 + fraction * 42)
        width_box = int(46 - fraction * 28)
        height_box = int(62 - fraction * 31)
        draw.rectangle(
            [left, top, left + width_box, top + height_box],
            fill=(87, 121, 108, 105),
            outline=(166, 183, 158, 95),
            width=2,
        )
        draw.rectangle(
            [width - left - width_box, top, width - left, top + height_box],
            fill=(70, 99, 92, 80),
            outline=(166, 183, 158, 80),
            width=2,
        )
    draw.line([0, 407, vanishing[0], vanishing[1]], fill=(164, 182, 165, 75), width=2)
    draw.line([width, 407, vanishing[0], vanishing[1]], fill=(164, 182, 165, 75), width=2)
    draw.ellipse([238, 190, 328, 280], fill=(166, 193, 166, 90))
    return image


def default_scene(seed: int) -> Image.Image:
    width, height = 512, 512
    image = vertical_gradient(
        (width, height), (17, 30, 37), (45, 59, 55), seed, grain=0.017
    )
    draw = ImageDraw.Draw(image, "RGBA")
    draw.ellipse([55, 82, 470, 410], fill=(26, 57, 65, 145), outline=(105, 142, 137, 90), width=4)
    draw.ellipse([165, 160, 375, 365], fill=(23, 41, 45, 180), outline=(149, 169, 148, 70), width=2)
    return image


def style_reference(seed: int) -> Image.Image:
    width, height = 512, 512
    image = vertical_gradient(
        (width, height), (15, 40, 51), (50, 94, 97), seed, grain=0.022
    )
    draw = ImageDraw.Draw(image, "RGBA")
    rng = np.random.RandomState(seed)
    for index in range(14):
        left = int(rng.uniform(0, width))
        top = int(rng.uniform(0, height))
        radius = int(rng.uniform(20, 145))
        draw.ellipse(
            [left - radius, top - radius, left + radius, top + radius],
            fill=(
                int(rng.uniform(16, 74)),
                int(rng.uniform(55, 112)),
                int(rng.uniform(67, 124)),
                int(rng.uniform(24, 92)),
            ),
        )
    array = np.asarray(image, dtype=np.float64)
    rng = np.random.RandomState(seed ^ 0x55AA)
    array = np.clip(array + rng.normal(0, 7.0, array.shape), 0, 255)
    return Image.fromarray(np.uint8(array), mode="RGB")


def make_manifest() -> dict:
    return {
        "characters": {
            "林默": "characters/linmo.png",
            "苏晴": "characters/suqing.png",
            "陈岩": "characters/chenyan.png",
            "周野": "characters/zhouye_invalid.png",
        },
        "scenes": {
            "天台": "scenes/rooftop.png",
            "旧仓库": "scenes/warehouse.png",
            "走廊": "scenes/corridor.png",
        },
        "style": "style/night_teal.png",
        "default_scene": "scenes/default.png",
        "expected_character_size": [512, 512],
        "notes": "周野的参考图故意为 200x200，用于演示尺寸不合格时的场景参考降级。",
    }


def main() -> None:
    reference_root = DATA / "references"
    character_root = reference_root / "characters"
    scene_root = reference_root / "scenes"
    style_root = reference_root / "style"
    storyboard_root = DATA / "storyboards"
    for directory in (character_root, scene_root, style_root, storyboard_root):
        directory.mkdir(parents=True, exist_ok=True)

    characters = {
        "linmo.png": (
            {
                "background_top": (11, 34, 44),
                "background_bottom": (33, 62, 67),
                "halo": (95, 156, 158),
                "cloth": (38, 88, 93),
                "skin": (204, 159, 125),
                "hair": (17, 22, 24),
                "accent": (194, 133, 80),
            },
            7101,
            "coat",
        ),
        "suqing.png": (
            {
                "background_top": (35, 25, 25),
                "background_bottom": (67, 52, 43),
                "halo": (169, 117, 88),
                "cloth": (112, 60, 52),
                "skin": (219, 173, 139),
                "hair": (24, 18, 20),
                "accent": (187, 156, 102),
            },
            7102,
            "scarf",
        ),
        "chenyan.png": (
            {
                "background_top": (27, 33, 27),
                "background_bottom": (68, 72, 53),
                "halo": (152, 161, 113),
                "cloth": (68, 79, 57),
                "skin": (196, 151, 119),
                "hair": (30, 27, 22),
                "accent": (196, 188, 98),
            },
            7103,
            "badge",
        ),
    }
    for filename, (palette, seed, motif) in characters.items():
        character_portrait(palette, seed, motif=motif).save(
            character_root / filename, format="PNG", optimize=False
        )
    character_portrait(
        {
            "background_top": (24, 26, 24),
            "background_bottom": (56, 55, 41),
            "halo": (124, 129, 99),
            "cloth": (52, 64, 48),
            "skin": (193, 151, 122),
            "hair": (21, 20, 19),
            "accent": (177, 145, 88),
        },
        7104,
        size=(200, 200),
        motif="coat",
    ).save(character_root / "zhouye_invalid.png", format="PNG", optimize=False)

    rooftop_scene(7201).save(scene_root / "rooftop.png", format="PNG", optimize=False)
    warehouse_scene(7202).save(scene_root / "warehouse.png", format="PNG", optimize=False)
    corridor_scene(7203).save(scene_root / "corridor.png", format="PNG", optimize=False)
    default_scene(7204).save(scene_root / "default.png", format="PNG", optimize=False)
    style_reference(7301).save(style_root / "night_teal.png", format="PNG", optimize=False)

    (reference_root / "manifest.json").write_text(
        json.dumps(make_manifest(), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (storyboard_root / "rainy_rooftop.txt").write_text(
        """# 项目：雨夜天台
# 风格约束：雨夜青蓝 / 主色 #224E5C / 明度 0.18-0.62 / 颗粒 0.026
镜头 1 | 特写 | 林默 | 推开锈蚀铁门，雨水打在肩头 | 天台 | 紧张
镜头 2 | 中景 | 林默 | 攥紧怀表，目光扫过城市天际线 | 天台 | 警觉
镜头 3 | 全景 | 苏晴 | 从阴影中走出，抬手示意停止 | 旧仓库 | 克制
镜头 4 | 近景 | 林默 | 将怀表塞进苏晴掌心，低声交代 | 旧仓库 | 决绝
镜头 5 | 中近景 | 陈岩 | 在走廊尽头举起手电，光柱穿过雨幕 | 走廊 | 紧迫
镜头 6 | 特写 | 周野 | 摘下湿透的帽子，露出疲惫眼神 | 天台 | 疲惫
镜头 7 | 全景 | 顾遥 | 独自穿过积水，把信投入门缝 | 天台 | 孤独
""",
        encoding="utf-8",
    )
    (storyboard_root / "edge_cases.txt").write_text(
        """# 解析错误与续跑测试样本
镜头 1 | 近景 | 林默 | 推门进入仓库 | 旧仓库 | 警觉
镜头 2 | 特写 | 苏晴 | 抬头看向门口 | 旧仓库 | 惊讶
镜头 2 | 中景 |  | 雨水顺着窗框落下 | 旧仓库 | 不安
镜头 4 | 全景 | 陈岩 | 沿着走廊奔向出口 | 走廊 | 紧迫
镜头 5 | 近景 | 顾遥 | 停下脚步
没有镜头号的一行 | 特写 | 林默 | 低声说出暗号 | 天台 | 克制
""",
        encoding="utf-8",
    )
    print("Prepared deterministic sample data in", DATA)


if __name__ == "__main__":
    main()
