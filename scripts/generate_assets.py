#!/usr/bin/env python3
"""Generate deterministic multi-resolution exhibition media samples.

The generator only uses the local corpus and PIL. It writes the same batch
content into public/media/<profile>/<exhibit>-<width>.jpg for the standard
12-item corpus and the approximately three-times 36-item expansion.
"""

from __future__ import annotations

import json
import math
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
CORPUS_PATH = ROOT / "public" / "data" / "media-corpus.json"
FONT_CANDIDATES = [
    Path("/home/liang/.local/share/fonts/wqy-microhei.ttc"),
    Path("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc"),
    Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
]


def load_font(size: int) -> ImageFont.FreeTypeFont:
    for candidate in FONT_CANDIDATES:
        if candidate.is_file():
            try:
                return ImageFont.truetype(str(candidate), size)
            except OSError:
                pass
    return ImageFont.load_default()


def hex_rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return tuple(int(value[i : i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def mix(a: tuple[int, int, int], b: tuple[int, int, int], ratio: float) -> tuple[int, int, int]:
    return tuple(round(a[i] * (1 - ratio) + b[i] * ratio) for i in range(3))  # type: ignore[return-value]


def draw_gradient(image: Image.Image, top: tuple[int, int, int], bottom: tuple[int, int, int]) -> None:
    draw = ImageDraw.Draw(image)
    width, height = image.size
    for y in range(height):
        color = mix(top, bottom, y / max(1, height - 1))
        draw.line((0, y, width, y), fill=color)


def draw_glow(image: Image.Image, center: tuple[float, float], radius: float, color: tuple[int, int, int]) -> None:
    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    cx, cy = center
    for step in range(18, 0, -1):
        r = radius * step / 18
        alpha = int(34 * (1 - step / 19) ** 1.7)
        draw.ellipse((cx - r, cy - r * 0.62, cx + r, cy + r * 0.62), fill=(*color, alpha))
    image.alpha_composite(overlay) if image.mode == "RGBA" else image.convert("RGBA").alpha_composite(overlay)


def draw_skyline(image: Image.Image, exhibit_id: str, palette: dict[str, str], width: int, height: int) -> None:
    rng = random.Random(int("".join(chunk for chunk in exhibit_id if chunk.isdigit()) or "1"))
    draw = ImageDraw.Draw(image, "RGBA")
    dark = hex_rgb(palette["skyTop"])
    window = hex_rgb(palette["window"])
    glow = hex_rgb(palette["glow"])
    base_y = int(height * 0.76)
    x = -int(width * 0.02)
    building_index = 0
    while x < width:
        building_width = int(width * rng.uniform(0.055, 0.115))
        building_height = int(height * rng.uniform(0.18, 0.48))
        top = base_y - building_height
        building_color = mix(dark, (2, 8, 20), rng.uniform(0.15, 0.55))
        draw.rectangle((x, top, x + building_width, base_y), fill=(*building_color, 245))
        draw.rectangle((x, top, x + building_width, top + max(2, height // 220)), fill=(*glow, 90))
        window_w = max(2, width // 190)
        window_h = max(3, height // 95)
        gap_x = max(4, width // 120)
        gap_y = max(5, height // 70)
        for wy in range(top + gap_y, base_y - gap_y, gap_y):
            for wx in range(x + gap_x, x + building_width - window_w - gap_x, gap_x * 2):
                if rng.random() > 0.42:
                    alpha = rng.randint(90, 210)
                    color = window if rng.random() > 0.18 else glow
                    draw.rectangle((wx, wy, wx + window_w, wy + window_h), fill=(*color, alpha))
        x += building_width + int(width * rng.uniform(0.006, 0.022))
        building_index += 1


def draw_waves_and_particles(image: Image.Image, exhibit_id: str, palette: dict[str, str], width: int, height: int, density: int) -> None:
    rng = random.Random(9173 + int("".join(chunk for chunk in exhibit_id if chunk.isdigit()) or "1") * 101)
    draw = ImageDraw.Draw(image, "RGBA")
    glow = hex_rgb(palette["glow"])
    accent = hex_rgb(palette["window"])
    for layer in range(3):
        y_base = int(height * (0.70 + layer * 0.055))
        amplitude = height * (0.012 + layer * 0.006)
        points = []
        for x in range(0, width + 8, max(8, width // 120)):
            y = y_base + math.sin(x / max(40, width / 18) + layer * 1.7) * amplitude
            points.append((x, y))
        draw.line(points, fill=(*glow, 70 + layer * 28), width=max(1, width // 640))
    particle_count = int(42 * density)
    for _ in range(particle_count):
        x = rng.randrange(width)
        y = rng.randrange(int(height * 0.18), int(height * 0.82))
        radius = rng.choice([1, 1, 2, 2, 3]) * max(1, width // 900)
        color = glow if rng.random() > 0.45 else accent
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=(*color, rng.randint(90, 230)))


def render_exhibit(exhibit: dict, resolution: dict, profile: str) -> Path:
    width = int(resolution["width"])
    height = round(width * 9 / 16)
    palette = exhibit["palette"]
    image = Image.new("RGBA", (width, height), (*hex_rgb(palette["skyTop"]), 255))
    draw_gradient(image, hex_rgb(palette["skyTop"]), hex_rgb(palette["skyBottom"]))
    draw_glow(image, (width * 0.43, height * 0.43), width * 0.34, hex_rgb(palette["glow"]))
    draw_skyline(image, exhibit["id"], palette, width, height)
    draw_waves_and_particles(image, exhibit["id"], palette, width, height, int(exhibit.get("animationDensity", 1)))

    draw = ImageDraw.Draw(image, "RGBA")
    label_size = max(10, round(width * 0.024))
    label_font = load_font(label_size)
    margin = int(width * 0.055)
    label = f"{width}px 多分辨率样片 / {exhibit['batchId']} / {profile}"
    label_y = int(height * 0.895)
    bbox = draw.textbbox((margin, label_y), label, font=label_font)
    draw.rounded_rectangle((margin - 10, label_y - 6, bbox[2] + 12, bbox[3] + 8), radius=max(6, width // 120), fill=(2, 6, 23, 145))
    draw.text((margin, label_y), label, font=label_font, fill=(226, 232, 240, 225))

    output = ROOT / "public" / resolution["src"]
    output.parent.mkdir(parents=True, exist_ok=True)
    image.convert("RGB").save(output, format="JPEG", quality=78, optimize=True, progressive=True)
    return output


def main() -> None:
    corpus = json.loads(CORPUS_PATH.read_text(encoding="utf-8"))
    generated = []
    for profile in ("standard", "scale"):
        batch = corpus[profile]
        for exhibit in batch["exhibits"]:
            for resolution in exhibit["resolutions"]:
                path = render_exhibit(exhibit, resolution, profile)
                generated.append((str(path.relative_to(ROOT)), path.stat().st_size))
    total = sum(size for _, size in generated)
    print(json.dumps({"generatedFiles": len(generated), "totalBytes": total, "firstFiles": generated[:6]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
