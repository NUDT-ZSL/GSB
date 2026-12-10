import hashlib
import json
import os
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path.cwd()
PUBLIC = ROOT / "public"
FONT_DIR = PUBLIC / "resources" / "fonts"
TEXTURE_DIR = PUBLIC / "resources" / "textures"
LEGACY_DIR = TEXTURE_DIR / "legacy"
FONT_DIR.mkdir(parents=True, exist_ok=True)
LEGACY_DIR.mkdir(parents=True, exist_ok=True)


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def make_dot(path: Path, size: int, radius: float, fill: tuple[int, int, int, int]) -> None:
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    center = size / 2
    draw.ellipse(
        [center - radius, center - radius, center + radius, center + radius],
        fill=fill,
    )
    image.save(path, format="PNG", optimize=True)


def make_legacy_tex(path: Path, index: int) -> None:
    image = Image.new("RGBA", (24, 24), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    pattern = [
        (6, 6), (12, 6), (18, 6),
        (6, 12), (12, 12), (18, 12),
        (6, 18), (12, 18), (18, 18),
    ]
    for dot_index, (x, y) in enumerate(pattern):
        if (index + dot_index) % 3 != 0:
            draw.ellipse([x - 2.4, y - 2.4, x + 2.4, y + 2.4], fill=(17, 24, 39, 235))
    image.save(path, format="PNG", optimize=True)


make_dot(TEXTURE_DIR / "dot-on.png", 24, 7.2, (17, 24, 39, 255))
make_dot(TEXTURE_DIR / "dot-off.png", 24, 6.4, (203, 213, 225, 255))
make_dot(TEXTURE_DIR / "dot-on@2x.png", 48, 14.4, (17, 24, 39, 255))
make_dot(TEXTURE_DIR / "dot-off@2x.png", 48, 12.8, (203, 213, 225, 255))
for index in range(12):
    make_legacy_tex(LEGACY_DIR / f"tex-{index:02d}.png", index)


def entry(relative_path: str, role: str, critical: bool) -> dict:
    path = PUBLIC / relative_path
    return {
        "path": f"resources/{relative_path.removeprefix('resources/')}",
        "role": role,
        "criticalFirstScreen": critical,
        "declaredBytes": path.stat().st_size,
        "sha256": sha256_file(path),
    }

critical = [
    entry("resources/fonts/braille-subset.woff2", "braille-subset-font", True),
    entry("resources/textures/dot-on.png", "dot-on-texture", True),
    entry("resources/textures/dot-off.png", "dot-off-texture", True),
]
legacy = [
    entry("resources/fonts/braille-full.ttf", "legacy-full-braille-font", False),
]
legacy.extend(entry(f"resources/textures/legacy/tex-{index:02d}.png", "legacy-full-texture", False) for index in range(12))
legacy.append(entry("resources/textures/dot-on@2x.png", "legacy-dot-on-2x", False))
legacy.append(entry("resources/textures/dot-off@2x.png", "legacy-dot-off-2x", False))

manifest = {
    "schema": "gsb-braille-resource-manifest/v1",
    "generatedAt": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
    "criticalResourceBytes": sum(item["declaredBytes"] for item in critical),
    "criticalResources": critical,
    "legacyPreloadBytes": sum(item["declaredBytes"] for item in legacy),
    "legacyPreloadResources": legacy,
}
output = PUBLIC / "resources" / "resource-manifest.json"
output.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(f"[assets] critical first-screen resources: {manifest['criticalResourceBytes']} B")
for item in critical:
    print(f"  - {item['path']} {item['declaredBytes']} B")
print(f"[assets] legacy preload set: {manifest['legacyPreloadBytes']} B across {len(legacy)} files")
print("[assets] manifest -> public/resources/resource-manifest.json")
