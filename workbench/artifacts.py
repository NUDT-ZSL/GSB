"""Deterministic artifact writing and contact-sheet construction."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from .image_utils import ensure_rgb


def write_json_atomic(path: str | Path, payload: Any) -> None:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        indent=2,
        allow_nan=False,
    ) + "\n"
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    temporary.write_text(serialized, encoding="utf-8")
    os.replace(temporary, destination)


def save_png_atomic(image: Image.Image, path: str | Path) -> None:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    ensure_rgb(image).save(
        temporary,
        format="PNG",
        compress_level=6,
        optimize=False,
    )
    os.replace(temporary, destination)


def load_json(path: str | Path) -> Any:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def build_contact_sheet(
    frames: list[dict[str, Any]],
    destination: str | Path,
    columns: int = 2,
) -> None:
    if not frames:
        return
    tile_width = 384
    tile_height = 216
    label_height = 34
    gap = 12
    rows = (len(frames) + columns - 1) // columns
    width = columns * tile_width + (columns + 1) * gap
    height = rows * (tile_height + label_height) + (rows + 1) * gap
    sheet = Image.new("RGB", (width, height), (14, 22, 25))
    draw = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.load_default(size=14)
    except TypeError:
        font = ImageFont.load_default()
    size_codes = {
        "大特写": "ECU",
        "特写": "CU",
        "近景": "BCU",
        "中近景": "MCU",
        "中景": "MS",
        "中全景": "MFS",
        "全景": "WS",
        "远景": "LS",
        "大远景": "EWS",
    }
    for index, frame in enumerate(frames):
        column = index % columns
        row = index // columns
        left = gap + column * (tile_width + gap)
        top = gap + row * (tile_height + label_height + gap)
        with Image.open(frame["path"]) as source:
            thumbnail = ensure_rgb(source).copy()
        thumbnail.thumbnail(
            (tile_width, tile_height), resample=Image.Resampling.LANCZOS
        )
        canvas = Image.new("RGB", (tile_width, tile_height), (7, 12, 14))
        offset_x = (tile_width - thumbnail.width) // 2
        offset_y = (tile_height - thumbnail.height) // 2
        canvas.paste(thumbnail, (offset_x, offset_y))
        sheet.paste(canvas, (left, top))
        size_code = size_codes.get(frame.get("sizes") or "", "SHOT")
        label = (
            f"{index + 1:02d}  scene {frame.get('shot_number')}  {size_code}"
        )
        draw.text(
            (left + 4, top + tile_height + 9),
            label,
            fill=(194, 214, 207),
            font=font,
        )
    save_png_atomic(sheet, destination)
