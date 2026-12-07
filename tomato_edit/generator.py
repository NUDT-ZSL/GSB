"""Deterministic greenhouse timelapse and fruit-mask generator.

The generator intentionally writes a separate ground-truth tree.  The edit
pipeline and drift detector never open those files; only ``verify`` does.
"""

from __future__ import annotations

import hashlib
import math
import shutil
from dataclasses import replace
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from . import config
from .io import (
    ensure_dir,
    list_relative_files,
    sha256_bytes,
    sha256_file,
    write_json,
    write_png,
    write_text,
)
from .masks import boundary_coords, bbox


def _stable_int(*parts: Any) -> int:
    raw = "|".join(str(p) for p in parts).encode("utf-8")
    return int.from_bytes(hashlib.sha256(raw).digest()[:8], "big")


def _rng(seed: int, name: str, frame: int, purpose: int) -> np.random.Generator:
    seq = np.random.SeedSequence(
        [int(seed) & 0xFFFFFFFF, _stable_int(name, frame, purpose)]
    )
    return np.random.Generator(np.random.PCG64(seq))


def _bilinear(grid: np.ndarray, height: int, width: int) -> np.ndarray:
    gh, gw = grid.shape[:2]
    ys = np.linspace(0.0, gh - 1.0, height, dtype=np.float64)
    xs = np.linspace(0.0, gw - 1.0, width, dtype=np.float64)
    y0 = np.floor(ys).astype(np.int64)
    x0 = np.floor(xs).astype(np.int64)
    y1 = np.minimum(y0 + 1, gh - 1)
    x1 = np.minimum(x0 + 1, gw - 1)
    wy = (ys - y0)[:, None]
    wx = (xs - x0)[None, :]
    if grid.ndim == 3:
        wy = wy[:, :, None]
        wx = wx[:, :, None]
    top = grid[y0][:, x0] * (1 - wx) + grid[y0][:, x1] * wx
    bottom = grid[y1][:, x0] * (1 - wx) + grid[y1][:, x1] * wx
    return top * (1 - wy) + bottom * wy


def _rotated_ellipse(
    height: int,
    width: int,
    cx: float,
    cy: float,
    rx: float,
    ry: float,
    angle: float,
) -> tuple[np.ndarray, np.ndarray]:
    yy, xx = np.mgrid[0:height, 0:width]
    dx = xx - cx
    dy = yy - cy
    ca, sa = math.cos(angle), math.sin(angle)
    u = ca * dx + sa * dy
    v = -sa * dx + ca * dy
    q = (u / max(rx, 1e-6)) ** 2 + (v / max(ry, 1e-6)) ** 2
    return q <= 1.0, q


def _draw_leaf(
    img: np.ndarray,
    cx: float,
    cy: float,
    rx: float,
    ry: float,
    angle: float,
    color: tuple[float, float, float],
    shade: float = 1.0,
) -> None:
    h, w = img.shape[:2]
    inside, q = _rotated_ellipse(h, w, cx, cy, rx, ry, angle)
    if not inside.any():
        return
    lighting = (0.55 + 0.45 * np.sqrt(np.clip(1.0 - q, 0.0, 1.0))) * shade
    yy, xx = np.mgrid[0:h, 0:w]
    dx, dy = xx - cx, yy - cy
    ca, sa = math.cos(angle), math.sin(angle)
    u = ca * dx + sa * dy
    v = -sa * dx + ca * dy
    vein = np.exp(-(v / max(rx * 0.045, 0.8)) ** 2)
    side = (
        np.exp(-((v - 0.30 * rx * np.sin(2.3 * u / max(rx, 1.0))) / 1.2) ** 2)
        * (np.abs(u) < rx * 0.75)
        * 0.35
    )
    base = np.asarray(color, dtype=np.float64)[None, None, :]
    tex = 1.0 + 0.05 * np.sin(9.0 * u / max(rx, 1.0) + 1.7)
    leaf_rgb = base * lighting[..., None] * tex[..., None]
    leaf_rgb = leaf_rgb * (1.0 - 0.22 * vein[..., None]) + np.array(
        [20.0, 46.0, 18.0]
    ) * (0.22 * vein[..., None])
    leaf_rgb *= 1.0 - 0.10 * side[..., None]
    img[inside] = leaf_rgb[inside]


def _make_background(
    seed: int, name: str, height: int, width: int
) -> np.ndarray:
    rng = _rng(seed, name, 0, 11)
    coarse = rng.normal(0.0, 1.0, size=(height // 7 + 3, width // 7 + 3, 3))
    texture = _bilinear(coarse, height, width)
    base = np.empty((height, width, 3), dtype=np.float64)
    base[..., 0] = 35.0 + 9.0 * texture[..., 0]
    base[..., 1] = 78.0 + 18.0 * texture[..., 1]
    base[..., 2] = 42.0 + 10.0 * texture[..., 2]

    yy, xx = np.mgrid[0:height, 0:width]
    for k in range(5):
        x0 = 18 + k * (width - 30) / 4.0
        curve = 7.0 * np.sin(
            0.018 * yy + k + _stable_int(seed, name, k) % 7
        )
        m = np.abs(xx - (x0 + curve)) <= 1.1
        base[m] = base[m] * 0.55 + np.array([76.0, 104.0, 54.0]) * 0.45
    wire_y = np.linspace(16, height - 18, 3)
    for y in wire_y:
        m = np.abs(yy - y - 2.0 * np.sin(0.02 * xx)) <= 0.45
        base[m] = base[m] * 0.75 + np.array([148.0, 146.0, 128.0]) * 0.25

    positions = [
        (0.10, 0.18, 0.09, 0.05, -0.5),
        (0.86, 0.15, 0.10, 0.055, 0.6),
        (0.08, 0.78, 0.11, 0.060, 0.4),
        (0.90, 0.83, 0.10, 0.050, -0.7),
        (0.50, 0.10, 0.08, 0.045, 0.1),
        (0.42, 0.94, 0.09, 0.045, -0.1),
    ]
    for k, (px, py, prx, pry, ang) in enumerate(positions):
        _draw_leaf(
            base,
            px * width,
            py * height,
            prx * width,
            pry * height,
            ang,
            (36.0, 112.0, 46.0),
            shade=0.92 + 0.02 * k,
        )
    base = np.clip(base, 0, 255)
    return base.astype(np.uint8)


def _fruit_mask(
    height: int, width: int, cx: float, cy: float, rx: float, ry: float
) -> np.ndarray:
    yy, xx = np.mgrid[0:height, 0:width]
    q = ((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2
    return q <= 1.0


def _render_frame(
    background: np.ndarray,
    seed: int,
    name: str,
    frame_index: int,
    preset: config.Preset,
    cx: float,
    cy: float,
    radius: float,
    light_bump: float,
) -> tuple[np.ndarray, np.ndarray]:
    height, width = background.shape[:2]
    rng = _rng(seed, name, frame_index, 21)
    grain_grid = rng.normal(0.0, 1.0, size=(height // 6 + 3, width // 6 + 3, 3))
    grain = _bilinear(grain_grid, height, width)

    progress = (frame_index - 1) / max(preset.frames - 1, 1)
    lighting = 0.965 + 0.035 * math.sin(2.0 * math.pi * progress + 0.4)
    img = np.clip(background.astype(np.float64) * lighting + 1.15 * grain, 0, 255)

    rx = radius
    ry = radius * 0.90
    mask = _fruit_mask(height, width, cx, cy, rx, ry)
    yy, xx = np.mgrid[0:height, 0:width]
    q = np.clip(((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2, 0.0, 1.0)
    sphere = np.sqrt(1.0 - q)
    shade = 0.50 + 0.50 * sphere

    base_color = np.array([205.0, 57.0, 47.0])
    stripe = 1.0 + 0.035 * np.sin(18.0 * sphere + 0.6 * progress)
    fruit = base_color[None, None, :] * (shade * stripe)[..., None]
    fruit[..., 0] += 16.0 * sphere
    fruit[..., 1] += 4.0 * sphere
    fruit[..., 2] += 6.0 * sphere

    hx = cx - 0.34 * rx
    hy = cy - 0.36 * ry
    sigma = 0.28 * max(rx, 1.0)
    glint = np.exp(
        -((xx - hx) ** 2 + (yy - hy) ** 2) / (2.0 * sigma * sigma)
    )
    fruit += (150.0 + 55.0 * light_bump) * glint[..., None]
    glint2 = np.exp(
        -((xx - (hx - 0.12 * rx)) ** 2 + (yy - (hy - 0.10 * ry)) ** 2)
        / (2.0 * (0.055 * max(rx, 1.0)) ** 2)
    )
    fruit += 90.0 * glint2[..., None]

    if light_bump > 0:
        fruit = fruit * (1.0 + 0.55 * light_bump)
        fruit += 30.0 * light_bump
        fruit += 55.0 * light_bump * glint[..., None]

    fruit = np.clip(fruit, 0, 255)
    img[mask] = fruit[mask]

    calyx_center = (cx, cy - 0.74 * ry)
    for k in range(5):
        ang = -math.pi / 2 + k * 2 * math.pi / 5
        lx = calyx_center[0] + 0.23 * rx * math.cos(ang)
        ly = calyx_center[1] + 0.11 * ry * math.sin(ang)
        inside, _ = _rotated_ellipse(
            height, width, lx, ly, 0.20 * rx, 0.055 * ry, ang
        )
        inside &= mask
        img[inside] = img[inside] * 0.28 + np.array([52.0, 86.0, 36.0]) * 0.72

    if preset.occluder:
        _draw_leaf(
            img,
            cx + 0.30 * rx,
            cy + 0.28 * ry,
            max(0.62 * rx, 4.0),
            max(0.27 * ry, 2.0),
            -0.65,
            (39.0, 118.0, 44.0),
            shade=0.96,
        )
        _draw_leaf(
            img,
            cx - 0.38 * rx,
            cy + 0.36 * ry,
            max(0.36 * rx, 3.0),
            max(0.14 * ry, 1.8),
            0.25,
            (44.0, 108.0, 40.0),
            shade=0.91,
        )

    return np.clip(np.rint(img), 0, 255).astype(np.uint8), mask


def _truth_for_frame(
    frame_id: str,
    frame_index: int,
    timestamp: float,
    mask: np.ndarray,
    center: tuple[float, float],
    radii: tuple[float, float],
    preset: config.Preset,
    anomaly: bool,
) -> dict[str, Any]:
    ys, xs = np.nonzero(mask)
    bb = bbox(mask)
    boundary = boundary_coords(mask)
    return {
        "format": "tomato-timelapse-truth-v1",
        "frame_id": frame_id,
        "frame_index": frame_index,
        "timestamp": round(float(timestamp), 6),
        "growth_class": preset.growth,
        "center": [round(float(center[0]), 6), round(float(center[1]), 6)],
        "radii": [round(float(radii[0]), 6), round(float(radii[1]), 6)],
        "bbox_xyxy": list(bb) if bb is not None else None,
        "area_px": int(np.count_nonzero(mask)),
        "mask_coverage": round(float(np.count_nonzero(mask) / mask.size), 8),
        "mask_sha256": sha256_bytes(mask.astype(np.uint8).tobytes()),
        "boundary": boundary,
        "boundary_pixels": len(boundary),
        "anomaly_frame": bool(anomaly),
        "occluded_pixels": 0,
    }


def _fmt_ts(value: float) -> str:
    return f"{value:.6f}"


def _sync_marker(seed: int, name: str, frame_index: int) -> str:
    digest = hashlib.sha256(
        f"{seed}|{name}|sync|{frame_index}".encode("utf-8")
    ).hexdigest()
    return "SYNC-" + digest[:10].upper()


def build_dataset(
    out_dir: str | Path,
    preset: config.Preset,
    *,
    seed: int = 20261208,
    overwrite: bool = False,
    frames: int | None = None,
    width: int | None = None,
    height: int | None = None,
    drop_masks: Iterable[int] | None = None,
    duplicate_timestamps: Iterable[int] | None = None,
    anomaly_frames: Iterable[int] | None = None,
) -> Path:
    """Render a complete deterministic dataset and return its root."""

    if overwrite and Path(out_dir).exists():
        shutil.rmtree(out_dir)
    out = Path(out_dir)
    if out.exists() and any(out.iterdir()):
        raise FileExistsError(f"{out} already exists; use --overwrite")
    ensure_dir(out)

    target_frames = int(frames or preset.frames)
    if drop_masks is None:
        effective_drop = tuple(
            i for i in preset.drop_masks if 1 <= i <= target_frames
        )
    else:
        effective_drop = tuple(int(v) for v in drop_masks)
    if duplicate_timestamps is None:
        effective_duplicates = tuple(
            i
            for i in preset.duplicate_timestamps
            if 2 <= i <= target_frames
        )
    else:
        effective_duplicates = tuple(int(v) for v in duplicate_timestamps)
    if anomaly_frames is None:
        effective_anomalies = tuple(
            i for i in preset.anomaly_frames if 1 <= i <= target_frames
        )
    else:
        effective_anomalies = tuple(int(v) for v in anomaly_frames)
    preset = replace(
        preset,
        frames=target_frames,
        width=int(width or preset.width),
        height=int(height or preset.height),
        drop_masks=effective_drop,
        duplicate_timestamps=effective_duplicates,
        anomaly_frames=effective_anomalies,
    )
    if preset.frames < 2 or preset.width < 32 or preset.height < 32:
        raise ValueError("dataset needs at least 2 frames and a 32x32 image")
    for idx in preset.drop_masks:
        if not 1 <= idx <= preset.frames:
            raise ValueError(f"drop-mask frame out of range: {idx}")
    for idx in preset.duplicate_timestamps:
        if not 2 <= idx <= preset.frames:
            raise ValueError(f"duplicate-timestamp frame out of range: {idx}")
    for idx in preset.anomaly_frames:
        if not 1 <= idx <= preset.frames:
            raise ValueError(f"anomaly frame out of range: {idx}")

    frames_dir = ensure_dir(out / "frames")
    masks_dir = ensure_dir(out / "masks")
    truth_dir = ensure_dir(out / "ground_truth")
    background = _make_background(seed, preset.name, preset.height, preset.width)

    timestamp_rows: list[tuple[str, float]] = []
    sync_rows: list[tuple[str, str]] = []
    instruction_rows: list[tuple[str, float, str]] = []
    truth_summary: list[dict[str, Any]] = []
    base_timestamps: dict[int, float] = {}
    for i in range(1, preset.frames + 1):
        base_timestamps[i] = round(i * preset.interval, 6)
    for dup in preset.duplicate_timestamps:
        base_timestamps[dup] = base_timestamps[dup - 1]

    for i in range(1, preset.frames + 1):
        frame_id = f"frame_{i:04d}"
        timestamp = base_timestamps[i]
        anomaly = i in preset.anomaly_frames
        progress = (i - 1) / max(preset.frames - 1, 1)
        cx = (
            preset.start_center[0]
            + (preset.end_center[0] - preset.start_center[0]) * progress
            + 1.15 * math.sin(2.0 * math.pi * progress * 1.35 + 0.7)
        )
        cy = (
            preset.start_center[1]
            + (preset.end_center[1] - preset.start_center[1]) * progress
            + 0.85 * math.cos(2.0 * math.pi * progress * 1.10 + 0.2)
        )
        radius = preset.radius_start + (
            preset.radius_end - preset.radius_start
        ) * progress
        if anomaly:
            radius += preset.anomaly_radius_bump
        light_bump = preset.anomaly_light_bump if anomaly else 0.0
        frame_rgb, mask = _render_frame(
            background,
            seed,
            preset.name,
            i,
            preset,
            cx,
            cy,
            radius,
            light_bump,
        )
        write_png(frames_dir / f"{frame_id}.png", frame_rgb)
        if i not in preset.drop_masks:
            write_png(
                masks_dir / f"{frame_id}.png",
                (mask.astype(np.uint8) * 255),
            )

        occluded = int(
            np.count_nonzero(
                mask
                & (frame_rgb[..., 1].astype(np.int16) > frame_rgb[..., 0].astype(np.int16))
            )
        )
        truth = _truth_for_frame(
            frame_id,
            i,
            timestamp,
            mask,
            (cx, cy),
            (radius, radius * 0.90),
            preset,
            anomaly,
        )
        truth["occluded_pixels"] = occluded
        write_json(truth_dir / f"{frame_id}.json", truth)
        truth_summary.append(
            {
                "frame_id": frame_id,
                "frame_index": i,
                "timestamp": round(timestamp, 6),
                "center": truth["center"],
                "radii": truth["radii"],
                "area_px": truth["area_px"],
                "anomaly_frame": anomaly,
            }
        )

        marker = _sync_marker(seed, preset.name, i)
        timestamp_rows.append((frame_id, timestamp))
        sync_rows.append((frame_id, marker))
        instruction_rows.append(
            (
                frame_id,
                timestamp,
                f"{preset.action} {preset.conditions}",
            )
        )

    write_text(
        out / "timestamps.tsv",
        "# frame_id\ttimestamp_seconds\n"
        + "".join(f"{fid}\t{_fmt_ts(ts)}\n" for fid, ts in timestamp_rows),
    )
    write_text(
        out / "sync_markers.tsv",
        "# frame_id\tsync_marker\n"
        + "".join(f"{fid}\t{marker}\n" for fid, marker in sync_rows),
    )
    write_text(
        out / "instructions.txt",
        "# frame_id\tinstruction_timestamp_seconds\tinstruction\n"
        + "".join(
            f"{fid}\t{_fmt_ts(ts)}\t{text}\n"
            for fid, ts, text in instruction_rows
        ),
    )

    dataset = {
        "format": "tomato-timelapse-dataset-v1",
        "name": preset.name,
        "seed": int(seed),
        "width": preset.width,
        "height": preset.height,
        "frames": preset.frames,
        "interval_seconds": preset.interval,
        "growth_hint": preset.growth,
        "action": preset.action,
        "conditions": preset.conditions,
        "anomaly_frames": list(preset.anomaly_frames),
        "drop_masks": list(preset.drop_masks),
        "duplicate_timestamps": list(preset.duplicate_timestamps),
        "directories": {
            "frames": "frames",
            "masks": "masks",
            "ground_truth": "ground_truth",
        },
        "files": {
            "timestamps": "timestamps.tsv",
            "sync_markers": "sync_markers.tsv",
            "instructions": "instructions.txt",
        },
        "truth_isolation": (
            "ground_truth is never read by the edit or drift pipeline; "
            "only the verify command may read it"
        ),
    }
    write_json(out / "dataset.json", dataset)
    write_json(
        truth_dir / "summary.json",
        {
            "format": "tomato-timelapse-truth-summary-v1",
            "name": preset.name,
            "seed": int(seed),
            "frames": truth_summary,
        },
    )

    rel_files = list_relative_files(out, suffixes=(".png", ".json", ".tsv", ".txt"))
    rel_files = [p for p in rel_files if p != "manifest.json"]
    manifest = {
        "format": "tomato-timelapse-dataset-manifest-v1",
        "name": preset.name,
        "seed": int(seed),
        "files": {rel: sha256_file(out / rel) for rel in rel_files},
        "file_count": len(rel_files),
    }
    write_json(out / "manifest.json", manifest)
    return out


def generate_presets(
    out_root: str | Path,
    scenario_names: Iterable[str],
    *,
    seed: int = 20261208,
    overwrite: bool = False,
    frames: int | None = None,
    width: int | None = None,
    height: int | None = None,
    drop_masks: Iterable[int] | None = None,
    duplicate_timestamps: Iterable[int] | None = None,
    anomaly_frames: Iterable[int] | None = None,
) -> list[Path]:
    root = ensure_dir(out_root)
    outputs: list[Path] = []
    for name in scenario_names:
        preset = config.preset_for(name)
        target = root / name
        outputs.append(
            build_dataset(
                target,
                preset,
                seed=seed,
                overwrite=overwrite,
                frames=frames,
                width=width,
                height=height,
                drop_masks=drop_masks,
                duplicate_timestamps=duplicate_timestamps,
                anomaly_frames=anomaly_frames,
            )
        )
    return outputs
