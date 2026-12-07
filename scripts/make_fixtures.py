#!/usr/bin/env python3
"""Create the deterministic reference gallery used by the local pipeline."""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
GALLERY = ROOT / "work" / "gallery"
SEED = 20261208


PLATES: list[dict[str, Any]] = [
    {
        "reference_id": "REF-R101-TIANQING",
        "recipe_id": "R-101",
        "glaze_name": "天青",
        "base_rgb": [122, 169, 183],
        "accent_rgb": [74, 119, 133],
        "pattern": "crackle",
        "default_for_recipe": True,
    },
    {
        "reference_id": "REF-R101-YUEBAI",
        "recipe_id": "R-101",
        "glaze_name": "月白",
        "base_rgb": [214, 224, 221],
        "accent_rgb": [168, 188, 187],
        "pattern": "flow",
        "default_for_recipe": False,
    },
    {
        "reference_id": "REF-R102-DOUQING",
        "recipe_id": "R-102",
        "glaze_name": "豆青",
        "base_rgb": [145, 178, 137],
        "accent_rgb": [88, 126, 86],
        "pattern": "crackle",
        "default_for_recipe": True,
    },
    {
        "reference_id": "REF-R103-YAOBIANZI",
        "recipe_id": "R-103",
        "glaze_name": "窑变紫",
        "base_rgb": [126, 86, 128],
        "accent_rgb": [72, 44, 87],
        "pattern": "spots",
        "default_for_recipe": True,
    },
    {
        "reference_id": "REF-R104-LANGYAOHONG",
        "recipe_id": "R-104",
        "glaze_name": "郎窑红",
        "base_rgb": [159, 61, 49],
        "accent_rgb": [96, 25, 30],
        "pattern": "streak",
        "default_for_recipe": True,
    },
    {
        "reference_id": "REF-R105-TUHAOHE",
        "recipe_id": "R-105",
        "glaze_name": "兔毫褐",
        "base_rgb": [111, 79, 51],
        "accent_rgb": [58, 38, 27],
        "pattern": "streak",
        "default_for_recipe": True,
    },
    {
        "reference_id": "REF-R106-YUEBAI",
        "recipe_id": "R-106",
        "glaze_name": "月白",
        "base_rgb": [205, 220, 217],
        "accent_rgb": [155, 181, 180],
        "pattern": "flow",
        "default_for_recipe": True,
    },
]


def blur(field: np.ndarray, passes: int = 2) -> np.ndarray:
    result = field.astype(np.float32, copy=True)
    for _ in range(passes):
        result = (
            4.0 * result
            + np.roll(result, 1, axis=0)
            + np.roll(result, -1, axis=0)
            + np.roll(result, 1, axis=1)
            + np.roll(result, -1, axis=1)
        ) / 8.0
    return result


def normalise(field: np.ndarray) -> np.ndarray:
    std = float(field.std())
    if std < 1e-12:
        return np.zeros_like(field)
    return (field - field.mean()) / std


def render_tile(plate: dict[str, Any]) -> np.ndarray:
    size = 256
    rng = np.random.Generator(np.random.PCG64(seed_for(plate["reference_id"])))
    yy, xx = np.mgrid[0:size, 0:size]
    x = xx.astype(np.float32) / (size - 1)
    y = yy.astype(np.float32) / (size - 1)
    base = np.asarray(plate["base_rgb"], dtype=np.float32)
    accent = np.asarray(plate["accent_rgb"], dtype=np.float32)

    broad = normalise(blur(rng.standard_normal((size, size)), passes=5))
    fine = normalise(blur(rng.standard_normal((size, size)), passes=1))
    field = base[None, None, :] + broad[..., None] * 8.0 + fine[..., None] * 2.2
    field += (np.sin(x * 4.0 + y * 2.0) * 2.5)[..., None]

    pattern = str(plate["pattern"])
    if pattern == "crackle":
        first = np.sin((x * 9.0 + 0.25 * broad) * math.pi)
        second = np.sin((y * 10.0 + 0.22 * np.roll(broad, 19, axis=1)) * math.pi)
        mask = np.exp(-np.square((first + second) / 0.20))
        mask = np.clip(mask, 0.0, 1.0)
        field = field * (1.0 - 0.27 * mask[..., None]) + accent[None, None, :] * (
            0.27 * mask[..., None]
        )
    elif pattern == "streak":
        streak = np.power(
            0.5 + 0.5 * np.sin((y * 18.0 + 1.5 * broad + x * 2.0) * math.pi),
            8.0,
        )
        field = field * (1.0 - 0.33 * streak[..., None]) + accent[None, None, :] * (
            0.33 * streak[..., None]
        )
    elif pattern == "spots":
        spots = np.clip((normalise(blur(rng.standard_normal((size, size)), 2)) - 0.4) * 3.0, 0.0, 1.0)
        field = field * (1.0 - 0.28 * spots[..., None]) + accent[None, None, :] * (
            0.28 * spots[..., None]
        )
    else:
        flow = 0.5 + 0.5 * np.sin((y * 4.0 + 0.35 * broad + 0.15 * x) * math.pi)
        field = field * (1.0 - 0.13 * flow[..., None]) + accent[None, None, :] * (
            0.13 * flow[..., None]
        )

    vignette = (
        -5.0
        * ((xx / (size - 1) - 0.5) ** 2 + (yy / (size - 1) - 0.5) ** 2)
    )
    field += vignette[..., None]
    return np.clip(field, 0, 255).astype(np.uint8)


def seed_for(reference_id: str) -> int:
    import hashlib

    digest = hashlib.sha256(reference_id.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "little") & 0x7FFFFFFFFFFFFFFF


def sha256_file(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> None:
    GALLERY.mkdir(parents=True, exist_ok=True)
    entries = []
    for plate in PLATES:
        file_name = f"{plate['recipe_id']}__{plate['glaze_name']}.png"
        path = GALLERY / file_name
        rgb = render_tile(plate)
        temporary = path.with_suffix(".png.tmp")
        Image.fromarray(rgb, mode="RGB").save(
            temporary, format="PNG", compress_level=6, optimize=False
        )
        os.replace(temporary, path)
        entries.append(
            {
                "reference_id": plate["reference_id"],
                "recipe_id": plate["recipe_id"],
                "glaze_name": plate["glaze_name"],
                "file": file_name,
                "sha256": sha256_file(path),
                "default_for_recipe": plate["default_for_recipe"],
            }
        )
    index = {
        "schema_version": 1,
        "purpose": "参考釉片按配方编号与釉色名索引；仅登记项参与条件校准。",
        "references": entries,
    }
    (GALLERY / "index.json").write_text(
        json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"wrote {len(entries)} reference plates to {GALLERY}")


if __name__ == "__main__":
    main()
