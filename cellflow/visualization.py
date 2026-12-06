from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from .models import PipelineResult


PALETTE = [
    (255, 89, 94), (255, 202, 58), (138, 201, 38), (25, 130, 196),
    (106, 76, 255), (0, 190, 170), (255, 128, 0), (220, 60, 160),
    (90, 180, 90), (180, 120, 60), (80, 200, 240), (200, 200, 70),
]


def normalize_for_display(frame: np.ndarray) -> np.ndarray:
    if frame.dtype == np.uint16:
        return np.clip(frame.astype(np.float32) / 65535.0 * 255.0, 0, 255).astype(np.uint8)
    return frame.astype(np.uint8, copy=False)


def track_color(track_id: str) -> tuple[int, int, int]:
    digits = "".join(ch for ch in track_id if ch.isdigit())
    index = int(digits) if digits else sum(ord(ch) for ch in track_id)
    return PALETTE[index % len(PALETTE)]


def write_frame_overlays(result: PipelineResult, output_dir: str | Path) -> list[Path]:
    output_path = Path(output_dir) / "overlays"
    output_path.mkdir(parents=True, exist_ok=True)
    track_by_instance: dict[tuple[int, int], str] = {}
    for track in result.tracks.values():
        for frame, observation in track.observations.items():
            track_by_instance[(frame, observation.instance.index)] = track.track_id

    event_labels: dict[int, list[str]] = {}
    for event in result.events:
        label = f"{event.event_code}:{event.event_type}"
        event_labels.setdefault(event.frame_index, []).append(label)

    written: list[Path] = []
    for frame_index, bright in enumerate(result.bright_frames):
        base = Image.fromarray(normalize_for_display(bright), mode="L").convert("RGBA")
        height, width = bright.shape
        color_layer = np.zeros((height, width, 4), dtype=np.uint8)
        for instance in result.instances_by_frame.get(frame_index, []):
            track_id = track_by_instance.get((frame_index, instance.index), "T000")
            color = track_color(track_id)
            color_layer[instance.mask, 0] = color[0]
            color_layer[instance.mask, 1] = color[1]
            color_layer[instance.mask, 2] = color[2]
            color_layer[instance.mask, 3] = 72
        overlay = Image.fromarray(color_layer, mode="RGBA")
        composed = Image.alpha_composite(base, overlay)
        draw = ImageDraw.Draw(composed)

        for instance in result.instances_by_frame.get(frame_index, []):
            track_id = track_by_instance.get((frame_index, instance.index), "T000")
            color = track_color(track_id)
            x, y = instance.centroid
            label = f"{track_id} {instance.class_label[0].upper()}"
            draw.rectangle((x + 3, y - 12, x + 74, y - 1), fill=(0, 0, 0, 150))
            draw.text((x + 5, y - 11), label, fill=(*color, 255))

        header = f"frame {frame_index:03d} | seed {result.config.generator.seed}"
        draw.rectangle((0, 0, width, 18), fill=(0, 0, 0, 170))
        draw.text((5, 3), header, fill=(255, 255, 255, 255))
        for offset, label in enumerate(event_labels.get(frame_index, [])):
            draw.text((width - 190, 3 + offset * 12), label, fill=(255, 230, 80, 255))

        path = output_path / f"frame_{frame_index:03d}_overlay.png"
        composed.convert("RGB").save(path, format="PNG")
        written.append(path)
    return written


def export_track_sequence(
    sequence: dict[str, Any], sample_dir: str | Path, output_dir: str | Path
) -> list[Path]:
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    sample_path = Path(sample_dir)
    written: list[Path] = []
    track_id = sequence["track"]["track_id"]
    color = track_color(track_id)

    for observation in sequence["observations"]:
        frame = int(observation["frame_index"])
        mask_full = observation["mask_full"]
        mask_image = Image.fromarray((mask_full * 255).astype(np.uint8), mode="L")
        mask_path = output_path / f"{track_id}_frame_{frame:03d}_mask.png"
        mask_image.save(mask_path, format="PNG")
        written.append(mask_path)

        bright_path = sample_path / "brightfield" / f"frame_{frame:03d}.png"
        if bright_path.exists():
            bright = Image.open(bright_path).convert("L")
            base = bright.convert("RGBA")
            color_layer = np.zeros((bright.height, bright.width, 4), dtype=np.uint8)
            color_layer[mask_full, 0:3] = color
            color_layer[mask_full, 3] = 90
            composed = Image.alpha_composite(base, Image.fromarray(color_layer, "RGBA"))
            draw = ImageDraw.Draw(composed)
            draw.text((6, 6), f"{track_id} frame {frame}", fill=(*color, 255))
            overlay_path = output_path / f"{track_id}_frame_{frame:03d}_overlay.png"
            composed.convert("RGB").save(overlay_path, format="PNG")
            written.append(overlay_path)
    return written
