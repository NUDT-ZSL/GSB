#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import json
import random
import shutil
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from fontTools import subset

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "public"
DATA = ROOT / "data"
ARTIFACTS = ROOT / "artifacts"
FONT_DIR = PUBLIC / "fonts"
IMAGE_DIR = PUBLIC / "assets" / "drinks"
RUNTIME_FONT = ROOT / "runtime" / "fonts" / "NotoSansSC.ttf"
SYSTEM_FONT_CANDIDATES = [
    Path("/home/liang/.local/share/fonts/NotoSansSC.ttf"),
    Path("/home/liang/feedback/uid42a8691e-default-1233/runtime/fonts/NotoSansSC.ttf"),
    Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
]
LATIN_FONT = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
SEED = 20261210


CATALOG: list[dict] = [
    {
        "id": "TEA-001", "name": "芝芝葡萄", "priceFen": 1800, "sizeLabel": "中杯 500ml",
        "volumeMl": 500, "color": [126, 74, 178], "accent": [238, 190, 255],
        "ingredients": ["巨峰葡萄果肉", "茉莉绿茶底", "芝士奶盖", "青提冻"],
        "caloriesKcal": 186, "sugar": "标准糖", "caffeineMg": 42, "tags": ["推荐", "果茶", "奶盖"],
    },
    {
        "id": "TEA-002", "name": "茉莉奶绿", "priceFen": 1600, "sizeLabel": "中杯 500ml",
        "volumeMl": 500, "color": [116, 178, 132], "accent": [226, 246, 220],
        "ingredients": ["茉莉绿茶", "鲜牛乳", "轻乳脂", "免煮珍珠"],
        "caloriesKcal": 152, "sugar": "七分糖", "caffeineMg": 38, "tags": ["推荐", "奶茶", "清香"],
    },
    {
        "id": "TEA-003", "name": "杨枝甘露", "priceFen": 2200, "sizeLabel": "大杯 650ml",
        "volumeMl": 650, "color": [244, 174, 54], "accent": [255, 236, 178],
        "ingredients": ["台农芒果", "西柚粒", "椰浆", "西米"],
        "caloriesKcal": 248, "sugar": "标准糖", "caffeineMg": 0, "tags": ["招牌", "果茶", "椰香"],
    },
    {
        "id": "TEA-004", "name": "抹茶拿铁", "priceFen": 2000, "sizeLabel": "中杯 480ml",
        "volumeMl": 480, "color": [92, 145, 91], "accent": [220, 238, 205],
        "ingredients": ["宇治抹茶", "鲜牛乳", "海藻糖", "冰砖"],
        "caloriesKcal": 174, "sugar": "三分糖", "caffeineMg": 68, "tags": ["推荐", "拿铁", "抹茶"],
    },
    {
        "id": "TEA-005", "name": "柠檬红茶", "priceFen": 1500, "sizeLabel": "大杯 650ml",
        "volumeMl": 650, "color": [224, 116, 42], "accent": [255, 224, 126],
        "ingredients": ["手打香水柠檬", "祁门红茶", "冰糖浆", "冰块"],
        "caloriesKcal": 128, "sugar": "五分糖", "caffeineMg": 46, "tags": ["清爽", "果茶", "冰饮"],
    },
    {
        "id": "TEA-006", "name": "黑糖珍珠", "priceFen": 1700, "sizeLabel": "中杯 500ml",
        "volumeMl": 500, "color": [92, 55, 38], "accent": [214, 154, 92],
        "ingredients": ["黑糖熬制珍珠", "厚乳", "黑糖挂壁", "炭焙红茶"],
        "caloriesKcal": 268, "sugar": "标准糖", "caffeineMg": 34, "tags": ["经典", "奶茶", "珍珠"],
    },
    {
        "id": "TEA-007", "name": "白桃乌龙", "priceFen": 1900, "sizeLabel": "中杯 500ml",
        "volumeMl": 500, "color": [240, 154, 170], "accent": [255, 224, 230],
        "ingredients": ["白桃果肉", "乌龙茶汤", "桃桃冻", "鲜柠汁"],
        "caloriesKcal": 142, "sugar": "少糖", "caffeineMg": 31, "tags": ["推荐", "果茶", "蜜桃"],
    },
    {
        "id": "TEA-008", "name": "芒果椰椰", "priceFen": 2100, "sizeLabel": "大杯 650ml",
        "volumeMl": 650, "color": [246, 190, 72], "accent": [255, 244, 214],
        "ingredients": ["芒果泥", "生椰乳", "椰果", "茉莉茶底"],
        "caloriesKcal": 232, "sugar": "七分糖", "caffeineMg": 28, "tags": ["椰香", "果茶", "饱满"],
    },
    {
        "id": "TEA-009", "name": "莓莓酸奶", "priceFen": 2300, "sizeLabel": "中杯 480ml",
        "volumeMl": 480, "color": [205, 62, 104], "accent": [255, 205, 220],
        "ingredients": ["草莓", "树莓", "原味酸奶", "燕麦爆珠"],
        "caloriesKcal": 205, "sugar": "少糖", "caffeineMg": 0, "tags": ["新品", "酸奶", "莓果"],
    },
    {
        "id": "TEA-010", "name": "桂花酒酿", "priceFen": 1800, "sizeLabel": "中杯 500ml",
        "volumeMl": 500, "color": [214, 158, 54], "accent": [255, 232, 170],
        "ingredients": ["桂花酿", "甜酒酿", "牛乳", "小圆子"],
        "caloriesKcal": 214, "sugar": "温热", "caffeineMg": 18, "tags": ["暖饮", "花香", "限定"],
    },
    {
        "id": "TEA-011", "name": "可可布雷", "priceFen": 2200, "sizeLabel": "中杯 500ml",
        "volumeMl": 500, "color": [104, 62, 42], "accent": [226, 178, 126],
        "ingredients": ["可可粉", "布雷奶冻", "鲜牛乳", "焦糖酱"],
        "caloriesKcal": 286, "sugar": "标准糖", "caffeineMg": 54, "tags": ["热饮", "可可", "甜点感"],
    },
    {
        "id": "TEA-012", "name": "鸭屎香柠檬", "priceFen": 1600, "sizeLabel": "大杯 650ml",
        "volumeMl": 650, "color": [196, 176, 58], "accent": [250, 244, 178],
        "ingredients": ["鸭屎香单丛", "香水柠檬", "黄冰糖", "冰粒"],
        "caloriesKcal": 118, "sugar": "五分糖", "caffeineMg": 52, "tags": ["招牌", "柠檬茶", "高香"],
    },
    {
        "id": "TEA-013", "name": "超浓芝芝葡萄", "priceFen": 2400, "sizeLabel": "超大杯 750ml",
        "volumeMl": 750, "color": [104, 52, 158], "accent": [226, 170, 255],
        "ingredients": ["双倍巨峰葡萄", "茉莉绿茶", "双份芝士奶盖", "葡萄冻"],
        "caloriesKcal": 232, "sugar": "标准糖", "caffeineMg": 48, "tags": ["三倍扩展", "浓果", "奶盖"],
    },
    {
        "id": "TEA-014", "name": "茉莉奶绿轻糖", "priceFen": 1700, "sizeLabel": "中杯 500ml",
        "volumeMl": 500, "color": [132, 190, 146], "accent": [232, 250, 226],
        "ingredients": ["茉莉绿茶", "低脂鲜乳", "赤藓糖醇", "寒天"],
        "caloriesKcal": 118, "sugar": "无糖", "caffeineMg": 36, "tags": ["三倍扩展", "轻糖", "清香"],
    },
    {
        "id": "TEA-015", "name": "杨枝甘露加大", "priceFen": 2500, "sizeLabel": "超大杯 750ml",
        "volumeMl": 750, "color": [240, 158, 38], "accent": [255, 232, 160],
        "ingredients": ["加倍芒果", "西柚粒", "厚椰浆", "西米"],
        "caloriesKcal": 302, "sugar": "标准糖", "caffeineMg": 0, "tags": ["三倍扩展", "大杯", "招牌"],
    },
    {
        "id": "TEA-016", "name": "抹茶拿铁双倍", "priceFen": 2300, "sizeLabel": "大杯 650ml",
        "volumeMl": 650, "color": [74, 128, 76], "accent": [210, 232, 190],
        "ingredients": ["双倍宇治抹茶", "鲜牛乳", "抹茶奶盖", "冰砖"],
        "caloriesKcal": 214, "sugar": "三分糖", "caffeineMg": 92, "tags": ["三倍扩展", "抹茶", "浓醇"],
    },
    {
        "id": "TEA-017", "name": "柠檬红茶冰爽", "priceFen": 1600, "sizeLabel": "大杯 650ml",
        "volumeMl": 650, "color": [210, 96, 30], "accent": [255, 214, 104],
        "ingredients": ["双倍手打柠檬", "祁门红茶", "薄荷", "碎冰"],
        "caloriesKcal": 104, "sugar": "少糖", "caffeineMg": 50, "tags": ["三倍扩展", "冰爽", "柠檬"],
    },
    {
        "id": "TEA-018", "name": "黑糖珍珠厚乳", "priceFen": 2000, "sizeLabel": "大杯 650ml",
        "volumeMl": 650, "color": [74, 42, 30], "accent": [206, 140, 82],
        "ingredients": ["黑糖珍珠", "厚牛乳", "黑糖酱", "红茶底"],
        "caloriesKcal": 326, "sugar": "标准糖", "caffeineMg": 38, "tags": ["三倍扩展", "厚乳", "珍珠"],
    },
    {
        "id": "TEA-019", "name": "白桃乌龙轻乳", "priceFen": 2000, "sizeLabel": "中杯 500ml",
        "volumeMl": 500, "color": [236, 132, 154], "accent": [255, 214, 224],
        "ingredients": ["白桃果肉", "乌龙茶汤", "轻乳", "桃胶冻"],
        "caloriesKcal": 158, "sugar": "三分糖", "caffeineMg": 33, "tags": ["三倍扩展", "白桃", "轻乳"],
    },
    {
        "id": "TEA-020", "name": "芒果椰椰西米", "priceFen": 2200, "sizeLabel": "大杯 650ml",
        "volumeMl": 650, "color": [244, 178, 58], "accent": [255, 240, 202],
        "ingredients": ["芒果果肉", "生椰乳", "西米", "椰果"],
        "caloriesKcal": 254, "sugar": "七分糖", "caffeineMg": 0, "tags": ["三倍扩展", "芒果", "西米"],
    },
    {
        "id": "TEA-021", "name": "莓莓酸奶燕麦", "priceFen": 2400, "sizeLabel": "中杯 480ml",
        "volumeMl": 480, "color": [188, 44, 92], "accent": [255, 190, 210],
        "ingredients": ["草莓", "蓝莓", "酸奶", "烤燕麦"],
        "caloriesKcal": 226, "sugar": "少糖", "caffeineMg": 0, "tags": ["三倍扩展", "酸奶", "燕麦"],
    },
    {
        "id": "TEA-022", "name": "桂花酒酿温饮", "priceFen": 1900, "sizeLabel": "中杯 500ml",
        "volumeMl": 500, "color": [198, 142, 44], "accent": [255, 226, 150],
        "ingredients": ["金桂", "酒酿", "温牛乳", "糯米小圆子"],
        "caloriesKcal": 228, "sugar": "温热", "caffeineMg": 16, "tags": ["三倍扩展", "暖饮", "桂花"],
    },
    {
        "id": "TEA-023", "name": "可可布雷热饮", "priceFen": 2300, "sizeLabel": "中杯 500ml",
        "volumeMl": 500, "color": [86, 50, 34], "accent": [214, 164, 112],
        "ingredients": ["热可可", "布雷冻", "蒸牛乳", "可可脆片"],
        "caloriesKcal": 304, "sugar": "标准糖", "caffeineMg": 58, "tags": ["三倍扩展", "热饮", "可可"],
    },
    {
        "id": "TEA-024", "name": "鸭屎香手打柠", "priceFen": 1700, "sizeLabel": "大杯 650ml",
        "volumeMl": 650, "color": [184, 164, 48], "accent": [248, 238, 164],
        "ingredients": ["鸭屎香茶", "手打柠檬", "咸柠", "冰块"],
        "caloriesKcal": 126, "sugar": "五分糖", "caffeineMg": 55, "tags": ["三倍扩展", "手打", "高香"],
    },
    {
        "id": "TEA-025", "name": "葡萄冰萃咖啡", "priceFen": 2400, "sizeLabel": "大杯 600ml",
        "volumeMl": 600, "color": [86, 52, 122], "accent": [210, 170, 238],
        "ingredients": ["巨峰葡萄汁", "冷萃咖啡", "气泡水", "葡萄冻"],
        "caloriesKcal": 132, "sugar": "少糖", "caffeineMg": 118, "tags": ["三倍扩展", "咖啡", "果萃"],
    },
    {
        "id": "TEA-026", "name": "茉莉葡萄", "priceFen": 2000, "sizeLabel": "中杯 500ml",
        "volumeMl": 500, "color": [112, 132, 178], "accent": [214, 232, 255],
        "ingredients": ["茉莉绿茶", "葡萄果肉", "葡萄汁", "青提冻"],
        "caloriesKcal": 158, "sugar": "七分糖", "caffeineMg": 40, "tags": ["三倍扩展", "茉莉", "葡萄"],
    },
    {
        "id": "TEA-027", "name": "杨枝甘露酸奶", "priceFen": 2200, "sizeLabel": "中杯 480ml",
        "volumeMl": 480, "color": [232, 166, 72], "accent": [255, 232, 190],
        "ingredients": ["芒果", "西柚", "酸奶", "西米"],
        "caloriesKcal": 218, "sugar": "少糖", "caffeineMg": 0, "tags": ["三倍扩展", "酸奶", "杨枝"],
    },
    {
        "id": "TEA-028", "name": "抹茶椰椰", "priceFen": 2100, "sizeLabel": "大杯 650ml",
        "volumeMl": 650, "color": [82, 132, 92], "accent": [214, 238, 210],
        "ingredients": ["抹茶", "生椰乳", "椰果", "冰块"],
        "caloriesKcal": 196, "sugar": "三分糖", "caffeineMg": 64, "tags": ["三倍扩展", "抹茶", "椰香"],
    },
    {
        "id": "TEA-029", "name": "柠檬养乐多", "priceFen": 1900, "sizeLabel": "中杯 500ml",
        "volumeMl": 500, "color": [232, 196, 74], "accent": [255, 246, 190],
        "ingredients": ["香水柠檬", "活性乳酸菌", "柠檬汁", "气泡水"],
        "caloriesKcal": 168, "sugar": "标准糖", "caffeineMg": 12, "tags": ["三倍扩展", "乳酸菌", "柠檬"],
    },
    {
        "id": "TEA-030", "name": "黑糖波波鲜奶", "priceFen": 1800, "sizeLabel": "中杯 500ml",
        "volumeMl": 500, "color": [112, 68, 42], "accent": [224, 170, 112],
        "ingredients": ["黑糖波波", "鲜牛乳", "黑糖挂壁", "奶盖"],
        "caloriesKcal": 274, "sugar": "标准糖", "caffeineMg": 18, "tags": ["三倍扩展", "波波", "鲜奶"],
    },
    {
        "id": "TEA-031", "name": "白桃气泡乌龙", "priceFen": 1800, "sizeLabel": "大杯 650ml",
        "volumeMl": 650, "color": [244, 170, 184], "accent": [255, 228, 234],
        "ingredients": ["白桃汁", "乌龙茶汤", "气泡水", "桃肉"],
        "caloriesKcal": 112, "sugar": "少糖", "caffeineMg": 30, "tags": ["三倍扩展", "气泡", "白桃"],
    },
    {
        "id": "TEA-032", "name": "芒果糯糯奶昔", "priceFen": 2400, "sizeLabel": "大杯 650ml",
        "volumeMl": 650, "color": [240, 178, 52], "accent": [255, 242, 206],
        "ingredients": ["芒果", "糯米麻薯", "鲜奶", "椰浆"],
        "caloriesKcal": 292, "sugar": "标准糖", "caffeineMg": 0, "tags": ["三倍扩展", "麻薯", "奶昔"],
    },
    {
        "id": "TEA-033", "name": "草莓芝士奶盖", "priceFen": 2300, "sizeLabel": "中杯 500ml",
        "volumeMl": 500, "color": [214, 58, 104], "accent": [255, 202, 218],
        "ingredients": ["草莓果茸", "绿茶底", "芝士奶盖", "草莓冻"],
        "caloriesKcal": 224, "sugar": "标准糖", "caffeineMg": 26, "tags": ["三倍扩展", "草莓", "奶盖"],
    },
    {
        "id": "TEA-034", "name": "桂花龙井拿铁", "priceFen": 2200, "sizeLabel": "中杯 500ml",
        "volumeMl": 500, "color": [154, 154, 76], "accent": [244, 238, 190],
        "ingredients": ["西湖龙井", "桂花蜜", "鲜牛乳", "奶泡"],
        "caloriesKcal": 176, "sugar": "七分糖", "caffeineMg": 44, "tags": ["三倍扩展", "龙井", "花香"],
    },
    {
        "id": "TEA-035", "name": "可可珍珠奶茶", "priceFen": 1900, "sizeLabel": "中杯 500ml",
        "volumeMl": 500, "color": [96, 58, 40], "accent": [220, 168, 116],
        "ingredients": ["可可奶茶", "黑糖珍珠", "鲜奶", "可可碎"],
        "caloriesKcal": 282, "sugar": "标准糖", "caffeineMg": 48, "tags": ["三倍扩展", "可可", "珍珠"],
    },
    {
        "id": "TEA-036", "name": "鸭屎香柠茶双倍", "priceFen": 1800, "sizeLabel": "超大杯 750ml",
        "volumeMl": 750, "color": [170, 150, 42], "accent": [246, 236, 158],
        "ingredients": ["双倍鸭屎香", "双倍柠檬", "黄冰糖", "冰粒"],
        "caloriesKcal": 138, "sugar": "五分糖", "caffeineMg": 66, "tags": ["三倍扩展", "双倍", "高香"],
    },
]


TIERS = {
    "thumb": {"size": 480, "quality": 74},
    "card": {"size": 800, "quality": 78},
    "hero": {"size": 1200, "quality": 80},
}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def hex_rgb(value: list[int]) -> tuple[int, int, int]:
    return value[0], value[1], value[2]


def mix(color: tuple[int, int, int], target: tuple[int, int, int], amount: float) -> tuple[int, int, int]:
    return tuple(round(color[index] * (1 - amount) + target[index] * amount) for index in range(3))  # type: ignore[return-value]


def draw_cup_image(drink: dict, tier: str, path: Path) -> dict:
    spec = TIERS[tier]
    size = spec["size"]
    rng = random.Random(SEED + int(drink["id"].split("-")[1]) * 97 + list(TIERS).index(tier) * 1009)
    base = hex_rgb(drink["color"])
    accent = hex_rgb(drink["accent"])
    canvas = Image.new("RGB", (size, size), mix(base, (255, 250, 242), 0.86))
    pixels = canvas.load()
    top_color = mix(base, (255, 255, 255), 0.72)
    bottom_color = mix(base, (255, 244, 226), 0.42)
    for y in range(size):
        ratio = y / max(1, size - 1)
        row = mix(top_color, bottom_color, ratio)
        for x in range(size):
            pixels[x, y] = row
    draw = ImageDraw.Draw(canvas, "RGBA")

    for index in range(18):
        radius = rng.randint(size // 42, size // 16)
        x = rng.randint(-radius, size + radius)
        y = rng.randint(0, size)
        color = accent if index % 2 else base
        draw.ellipse([x - radius, y - radius, x + radius, y + radius], fill=(*color, 28))

    cx = size / 2
    top_y = int(size * 0.285)
    bottom_y = int(size * 0.805)
    top_w = int(size * 0.56)
    bottom_w = int(size * 0.40)
    shadow_w = int(top_w * 0.66)
    draw.ellipse([cx - shadow_w, bottom_y - size * 0.015, cx + shadow_w, bottom_y + size * 0.075], fill=(58, 38, 28, 48))

    straw = [(cx + size * 0.055, size * 0.085), (cx + size * 0.135, size * 0.105),
             (cx + size * 0.018, top_y + size * 0.018), (cx - size * 0.062, top_y + size * 0.002)]
    draw.polygon(straw, fill=(255, 255, 255, 235), outline=(120, 92, 72, 180))
    for stripe in range(3):
        y0 = size * (0.13 + stripe * 0.045)
        draw.line([(cx + size * 0.075, y0), (cx + size * 0.055, y0 + size * 0.025)], fill=(*base, 170), width=max(3, size // 180))

    cup = [(cx - top_w / 2, top_y), (cx + top_w / 2, top_y),
           (cx + bottom_w / 2, bottom_y), (cx - bottom_w / 2, bottom_y)]
    draw.polygon(cup, fill=(255, 255, 255, 238), outline=(74, 52, 42, 210))
    draw.line(cup + [cup[0]], fill=(74, 52, 42, 210), width=max(3, size // 150), joint="curve")

    liquid_top_y = top_y + int(size * 0.055)
    liquid_bottom_y = bottom_y - int(size * 0.025)
    liquid_top_w = int(top_w * 0.88)
    liquid_bottom_w = int(bottom_w * 0.88)
    liquid = [(cx - liquid_top_w / 2, liquid_top_y), (cx + liquid_top_w / 2, liquid_top_y),
              (cx + liquid_bottom_w / 2, liquid_bottom_y), (cx - liquid_bottom_w / 2, liquid_bottom_y)]
    draw.polygon(liquid, fill=(*base, 232))
    draw.ellipse([cx - liquid_top_w / 2, liquid_top_y - size * 0.018,
                  cx + liquid_top_w / 2, liquid_top_y + size * 0.052], fill=(*mix(base, (255, 255, 255), 0.22), 235))

    topping_colors = [(255, 246, 226), (54, 32, 24), (*accent,), (255, 255, 255)]
    for index in range(14):
        radius = rng.randint(max(5, size // 90), max(8, size // 48))
        x = cx + rng.uniform(-liquid_bottom_w * 0.34, liquid_bottom_w * 0.34)
        y = rng.uniform(liquid_bottom_y - size * 0.16, liquid_bottom_y - size * 0.035)
        color = topping_colors[index % len(topping_colors)]
        draw.ellipse([x - radius, y - radius, x + radius, y + radius], fill=(*color[:3], 220))

    highlight = [(cx - top_w * 0.34, top_y + size * 0.08), (cx - top_w * 0.25, top_y + size * 0.08),
                 (cx - bottom_w * 0.25, bottom_y - size * 0.08), (cx - bottom_w * 0.34, bottom_y - size * 0.08)]
    draw.polygon(highlight, fill=(255, 255, 255, 72))

    label_w = int(top_w * 0.74)
    label_h = int(size * 0.145)
    label_y = int(size * 0.565)
    draw.rounded_rectangle([cx - label_w / 2, label_y, cx + label_w / 2, label_y + label_h],
                           radius=int(size * 0.025), fill=(255, 255, 255, 246), outline=(*base, 255),
                           width=max(2, size // 240))
    font = ImageFont.truetype(str(LATIN_FONT), max(18, int(size * 0.071)))
    number = drink["id"].split("-")[1]
    text = f"NO.{number}"
    box = draw.textbbox((0, 0), text, font=font)
    draw.text((cx - (box[2] - box[0]) / 2 - box[0], label_y + label_h * 0.20 - box[1]), text,
              font=font, fill=(*mix(base, (40, 24, 18), 0.55), 255))

    lid_y = top_y - int(size * 0.052)
    lid_w = int(top_w * 1.16)
    lid_h = int(size * 0.105)
    draw.rounded_rectangle([cx - lid_w / 2, lid_y, cx + lid_w / 2, lid_y + lid_h],
                           radius=int(size * 0.035), fill=(255, 250, 242, 255), outline=(92, 66, 50, 220),
                           width=max(3, size // 180))
    draw.line([(cx - lid_w * 0.42, lid_y + lid_h * 0.52), (cx + lid_w * 0.42, lid_y + lid_h * 0.52)],
              fill=(170, 132, 104, 180), width=max(2, size // 220))

    path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(path, "WEBP", quality=spec["quality"], method=6, subsampling=1)
    return {"url": f"/assets/drinks/{drink['id']}/{tier}.webp", "width": size, "height": size,
            "bytes": path.stat().st_size, "sha256": sha256_file(path), "quality": spec["quality"]}


def collect_font_text() -> str:
    pieces: list[str] = []

    def walk(value: object) -> None:
        if isinstance(value, str):
            pieces.append(value)
        elif isinstance(value, list):
            for item in value:
                walk(item)
        elif isinstance(value, dict):
            for item in value.values():
                walk(item)

    walk(CATALOG)
    for pattern in ("index.html", "src/**/*.ts", "src/**/*.css", "policy/*.json"):
        for path in ROOT.glob(pattern):
            if path.is_file():
                pieces.append(path.read_text(encoding="utf-8", errors="ignore"))
    pieces.append("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz¥·%℃/-—、，。：；！？（）() ")
    return "".join(pieces)


def build_font() -> dict:
    source = RUNTIME_FONT if RUNTIME_FONT.exists() else next((path for path in SYSTEM_FONT_CANDIDATES if path.exists()), None)
    if source is None:
        raise RuntimeError("No Noto Sans SC source font found")
    RUNTIME_FONT.parent.mkdir(parents=True, exist_ok=True)
    if not RUNTIME_FONT.exists():
        shutil.copy2(source, RUNTIME_FONT)
    FONT_DIR.mkdir(parents=True, exist_ok=True)
    output = FONT_DIR / "kiosk-cn.woff2"
    options = subset.Options()
    options.flavor = "woff2"
    options.desubroutinize = True
    options.notdef_outline = True
    options.recalc_bounds = True
    options.name_IDs = ["*"]
    font = subset.load_font(str(RUNTIME_FONT), options)
    subsetter = subset.Subsetter(options=options)
    subsetter.populate(text=collect_font_text())
    subsetter.subset(font)
    font.save(str(output))
    return {"url": "/fonts/kiosk-cn.woff2", "path": str(output.relative_to(ROOT)),
            "bytes": output.stat().st_size, "sha256": sha256_file(output), "sourceSha256": sha256_file(RUNTIME_FONT)}


def main() -> None:
    for directory in (PUBLIC / "data", DATA, ARTIFACTS):
        directory.mkdir(parents=True, exist_ok=True)
    generated_at = "2026-12-10T06:05:00+08:00"
    manifest_files: list[dict] = []
    drinks_payload: list[dict] = []
    for drink in CATALOG:
        images = {tier: draw_cup_image(drink, tier, IMAGE_DIR / drink["id"] / f"{tier}.webp") for tier in TIERS}
        manifest_files.extend({"kind": "image", "drinkId": drink["id"], "tier": tier, **image} for tier, image in images.items())
        drinks_payload.append({
            **drink,
            "priceText": f"¥{drink['priceFen'] // 100}",
            "image": images,
        })
    font_info = build_font()
    manifest_files.append({"kind": "font", **font_info})
    base_ids = [drink["id"] for drink in CATALOG[:12]]
    triple_ids = [drink["id"] for drink in CATALOG]
    catalog = {
        "schema": "tea-kiosk-independent-catalog-v1",
        "seed": SEED,
        "generatedAt": generated_at,
        "currency": "CNY",
        "firstScreenCardCount": 4,
        "scales": {
            "base": {"label": "基础饮品集", "drinkCount": 12, "orderIds": base_ids, "recommendedIds": base_ids[:4]},
            "triple": {"label": "约三倍扩展集", "drinkCount": 36, "orderIds": triple_ids, "recommendedIds": triple_ids[:4]},
        },
        "drinks": CATALOG,
    }
    payload = {
        "schema": "tea-kiosk-browser-payload-v1",
        "seed": SEED,
        "generatedAt": generated_at,
        "buildInputNote": "Generated by scripts/generate_assets.py from data/menu-catalog.json semantics embedded in the generator; audit compares against data/menu-catalog.json.",
        "font": {"family": "KioskCN", "url": font_info["url"], "sha256": font_info["sha256"]},
        "scales": catalog["scales"],
        "drinks": drinks_payload,
    }
    (DATA / "menu-catalog.json").write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (PUBLIC / "data" / "drinks.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    manifest = {
        "generator": "scripts/generate_assets.py",
        "seed": SEED,
        "generatedAt": generated_at,
        "catalogSha256": sha256_file(DATA / "menu-catalog.json"),
        "payloadSha256": sha256_file(PUBLIC / "data" / "drinks.json"),
        "font": font_info,
        "imageCount": len(CATALOG) * len(TIERS),
        "imageBytes": sum(item["bytes"] for item in manifest_files if item["kind"] == "image"),
        "files": manifest_files,
    }
    (ARTIFACTS / "asset-manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"drinks": len(CATALOG), "images": manifest["imageCount"], "imageKiB": round(manifest["imageBytes"] / 1024, 1), "fontKiB": round(font_info["bytes"] / 1024, 1)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
