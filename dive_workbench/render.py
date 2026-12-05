"""Deterministic project-local segment renderer."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from .utils import read_ppm, sha256_file, write_json, write_png


FONT_5X7: dict[str, tuple[str, ...]] = {
    "A": ("01110", "10001", "10001", "11111", "10001", "10001", "10001"),
    "B": ("11110", "10001", "10001", "11110", "10001", "10001", "11110"),
    "C": ("01111", "10000", "10000", "10000", "10000", "10000", "01111"),
    "D": ("11110", "10001", "10001", "10001", "10001", "10001", "11110"),
    "E": ("11111", "10000", "10000", "11110", "10000", "10000", "11111"),
    "F": ("11111", "10000", "10000", "11110", "10000", "10000", "10000"),
    "G": ("01111", "10000", "10000", "10111", "10001", "10001", "01110"),
    "H": ("10001", "10001", "10001", "11111", "10001", "10001", "10001"),
    "I": ("11111", "00100", "00100", "00100", "00100", "00100", "11111"),
    "J": ("00111", "00010", "00010", "00010", "00010", "10010", "01100"),
    "K": ("10001", "10010", "10100", "11000", "10100", "10010", "10001"),
    "L": ("10000", "10000", "10000", "10000", "10000", "10000", "11111"),
    "M": ("10001", "11011", "10101", "10101", "10001", "10001", "10001"),
    "N": ("10001", "11001", "10101", "10011", "10001", "10001", "10001"),
    "O": ("01110", "10001", "10001", "10001", "10001", "10001", "01110"),
    "P": ("11110", "10001", "10001", "11110", "10000", "10000", "10000"),
    "Q": ("01110", "10001", "10001", "10001", "10101", "10010", "01101"),
    "R": ("11110", "10001", "10001", "11110", "10100", "10010", "10001"),
    "S": ("01111", "10000", "10000", "01110", "00001", "00001", "11110"),
    "T": ("11111", "00100", "00100", "00100", "00100", "00100", "00100"),
    "U": ("10001", "10001", "10001", "10001", "10001", "10001", "01110"),
    "V": ("10001", "10001", "10001", "10001", "10001", "01010", "00100"),
    "W": ("10001", "10001", "10001", "10101", "10101", "11011", "10001"),
    "X": ("10001", "10001", "01010", "00100", "01010", "10001", "10001"),
    "Y": ("10001", "10001", "01010", "00100", "00100", "00100", "00100"),
    "Z": ("11111", "00001", "00010", "00100", "01000", "10000", "11111"),
    "0": ("01110", "10001", "10011", "10101", "11001", "10001", "01110"),
    "1": ("00100", "01100", "00100", "00100", "00100", "00100", "01110"),
    "2": ("01110", "10001", "00001", "00010", "00100", "01000", "11111"),
    "3": ("11110", "00001", "00001", "01110", "00001", "00001", "11110"),
    "4": ("00010", "00110", "01010", "10010", "11111", "00010", "00010"),
    "5": ("11111", "10000", "10000", "11110", "00001", "00001", "11110"),
    "6": ("01110", "10000", "10000", "11110", "10001", "10001", "01110"),
    "7": ("11111", "00001", "00010", "00100", "01000", "01000", "01000"),
    "8": ("01110", "10001", "10001", "01110", "10001", "10001", "01110"),
    "9": ("01110", "10001", "10001", "01111", "00001", "00001", "01110"),
    " ": ("00000",) * 7,
    "-": ("00000", "00000", "00000", "11111", "00000", "00000", "00000"),
    "/": ("00001", "00010", "00010", "00100", "01000", "01000", "10000"),
}


def _resize_nearest(image: np.ndarray, width: int, height: int) -> np.ndarray:
    src_height, src_width = image.shape[:2]
    y = np.minimum((np.arange(height) * src_height // height), src_height - 1)
    x = np.minimum((np.arange(width) * src_width // width), src_width - 1)
    return image[y[:, None], x[None, :]].copy()


def _draw_text(
    image: np.ndarray,
    text: str,
    x: int,
    y: int,
    scale: int,
    colour: tuple[int, int, int],
) -> None:
    cursor = x
    for character in text.upper():
        glyph = FONT_5X7.get(character, FONT_5X7[" "])
        if cursor + 6 * scale > image.shape[1]:
            break
        for row_index, row in enumerate(glyph):
            for column_index, bit in enumerate(row):
                if bit == "1":
                    image[
                        y + row_index * scale : y + (row_index + 1) * scale,
                        cursor + column_index * scale : cursor + (column_index + 1) * scale,
                    ] = colour
        cursor += 6 * scale


def render_frame_from_layers(
    main_image: np.ndarray,
    pip_image: np.ndarray,
    layout: dict[str, Any],
) -> np.ndarray:
    canvas = _resize_nearest(
        main_image, layout["canvas"]["width"], layout["canvas"]["height"]
    )
    pip = layout["pip"]
    pip_image = _resize_nearest(pip_image, pip["width"], pip["height"])
    border = int(pip.get("border_px", 3))
    x0 = pip["x"]
    y0 = pip["y"]
    canvas[y0 : y0 + pip["height"], x0 : x0 + pip["width"]] = pip_image
    colour = np.array([238, 196, 74], dtype=np.uint8)
    canvas[
        max(0, y0 - border) : y0 + pip["height"] + border,
        max(0, x0 - border) : x0,
    ] = colour
    canvas[
        max(0, y0 - border) : y0 + pip["height"] + border,
        x0 + pip["width"] : x0 + pip["width"] + border,
    ] = colour
    canvas[
        max(0, y0 - border) : y0,
        max(0, x0 - border) : x0 + pip["width"] + border,
    ] = colour
    canvas[
        y0 + pip["height"] : y0 + pip["height"] + border,
        max(0, x0 - border) : x0 + pip["width"] + border,
    ] = colour

    subtitle = layout["subtitle"]
    sx = subtitle["x"]
    sy = subtitle["y"]
    sw = subtitle["width"]
    sh = subtitle["height"]
    canvas[sy : sy + sh, sx : sx + sw] = [12, 25, 39]
    canvas[sy : sy + 2, sx : sx + sw] = [238, 196, 74]
    text = subtitle.get("caption") or subtitle.get("text") or ""
    scale = max(1, min(3, sh // 9))
    text_width = len(text) * 6 * scale
    _draw_text(
        canvas,
        text,
        sx + max(6, (sw - text_width) // 2),
        sy + max(4, (sh - 7 * scale) // 2),
        scale,
        (244, 246, 235),
    )
    return canvas


def render_segment_from_project(
    project: dict[str, Any],
    segment: dict[str, Any],
    output_dir: Path,
) -> dict[str, Any]:
    """Render one segment using only files inside the project directory."""

    project_root = Path(project["_project_root"])
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    frames_dir = output_dir / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)

    layers = segment["layers"]
    frame_count = len(layers["frame_plan"])
    hashes = []
    for index in range(frame_count):
        plan = layers["frame_plan"][index]
        main_image = read_ppm(project_root / plan["main_image"])
        pip_image = read_ppm(project_root / plan["pip_image"])
        image = render_frame_from_layers(main_image, pip_image, segment["layout"])
        path = frames_dir / f"frame_{index:04d}.png"
        write_png(path, image)
        hashes.append(
            {
                "index": index,
                "unified_frame": plan["unified_frame"],
                "unified_tick": plan["unified_tick"],
                "path": str(path.relative_to(output_dir)),
                "sha256": sha256_file(path),
            }
        )
    manifest = {
        "segment_id": segment["id"],
        "frame_count": frame_count,
        "width": project["canvas"]["width"],
        "height": project["canvas"]["height"],
        "frames": hashes,
    }
    write_json(output_dir / "manifest.json", manifest)
    return manifest
