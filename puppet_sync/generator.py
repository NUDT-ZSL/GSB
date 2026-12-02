"""Deterministic sample theater project and embedded truth generation."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import numpy as np

from .schema import DEFAULT_POLICIES


WIDTH = 96
HEIGHT = 64
TARGET_FPS = 25.0
PROGRAM_DURATION = 8.0
SEED = 20261203


def _rectangle(img: np.ndarray, x0: float, y0: float, x1: float, y1: float, color: tuple[int, int, int]) -> None:
    h, w = img.shape[:2]
    ix0 = max(0, int(np.floor(min(x0, x1))))
    ix1 = min(w, int(np.ceil(max(x0, x1))))
    iy0 = max(0, int(np.floor(min(y0, y1))))
    iy1 = min(h, int(np.ceil(max(y0, y1))))
    if ix1 <= ix0 or iy1 <= iy0:
        return
    img[iy0:iy1, ix0:ix1, :] = color


def _circle(img: np.ndarray, cx: float, cy: float, radius: float, color: tuple[int, int, int]) -> None:
    h, w = img.shape[:2]
    x0 = max(0, int(np.floor(cx - radius - 1)))
    x1 = min(w, int(np.ceil(cx + radius + 2)))
    y0 = max(0, int(np.floor(cy - radius - 1)))
    y1 = min(h, int(np.ceil(cy + radius + 2)))
    if x1 <= x0 or y1 <= y0:
        return
    yy, xx = np.mgrid[y0:y1, x0:x1]
    mask = (xx - cx) ** 2 + (yy - cy) ** 2 <= radius * radius
    region = img[y0:y1, x0:x1]
    region[mask, :] = color


def _line(
    img: np.ndarray,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    color: tuple[int, int, int],
    thickness: float = 1.0,
) -> None:
    h, w = img.shape[:2]
    pad = thickness + 1
    ix0 = max(0, int(np.floor(min(x0, x1) - pad)))
    ix1 = min(w, int(np.ceil(max(x0, x1) + pad)))
    iy0 = max(0, int(np.floor(min(y0, y1) - pad)))
    iy1 = min(h, int(np.ceil(max(y0, y1) + pad)))
    if ix1 <= ix0 or iy1 <= iy0:
        return
    yy, xx = np.mgrid[iy0:iy1, ix0:ix1]
    dx = x1 - x0
    dy = y1 - y0
    length2 = dx * dx + dy * dy
    if length2 < 1e-9:
        _circle(img, x0, y0, thickness / 2 + 0.2, color)
        return
    t = np.clip(((xx - x0) * dx + (yy - y0) * dy) / length2, 0.0, 1.0)
    px = x0 + t * dx
    py = y0 + t * dy
    mask = (xx - px) ** 2 + (yy - py) ** 2 <= (thickness / 2 + 0.25) ** 2
    region = img[iy0:iy1, ix0:ix1]
    region[mask, :] = color


def render_scene(t: float) -> np.ndarray:
    """Render one deterministic integer-RGB stage frame at global time ``t``."""

    h, w = HEIGHT, WIDTH
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    img = np.empty((h, w, 3), dtype=np.float32)

    vertical = yy / max(1, h - 1)
    img[..., 0] = 34 + 22 * vertical
    img[..., 1] = 38 + 12 * vertical
    img[..., 2] = 76 + 34 * vertical

    for gx in range(0, w, 8):
        _rectangle(img, gx, 0, gx + 1, 48, (66, 72, 118))
    for gy in range(0, 49, 8):
        _rectangle(img, 0, gy, w, gy + 1, (58, 64, 108))

    _rectangle(img, 0, 48, w, h, (112, 70, 45))
    for plank_y in (52, 56, 60):
        _rectangle(img, 0, plank_y, w, plank_y + 1, (78, 45, 30))
    for plank_x in range(0, w, 16):
        _rectangle(img, plank_x, 48, plank_x + 1, h, (92, 55, 35))

    _rectangle(img, 0, 0, 7, h, (116, 18, 34))
    _rectangle(img, w - 7, 0, w, h, (116, 18, 34))
    for fold_x in (2, 5, w - 5, w - 2):
        _rectangle(img, fold_x, 0, fold_x + 1, h, (78, 10, 24))
    _rectangle(img, 0, 0, w, 5, (132, 24, 42))

    def q(value: float) -> float:
        # Keep continuous coordinates: the rasterizer converts primitive bounds
        # to integer pixels, while block motion estimation can recover subpixel flow.
        return float(value)

    puppet_x = q(48.0 + 6.0 * np.sin(0.55 * t + 0.35))
    puppet_y = q(34.0 + 1.0 * np.sin(0.80 * t + 0.2))
    left_hand = (
        q(puppet_x - 14.0 + 1.2 * np.sin(1.25 * t)),
        q(puppet_y + 2.0 + 1.4 * np.sin(1.10 * t)),
    )
    right_hand = (
        q(puppet_x + 14.0 + 1.2 * np.cos(1.15 * t)),
        q(puppet_y + 1.0 + 1.4 * np.cos(1.05 * t)),
    )
    head = (puppet_x, q(puppet_y - 10.0))

    _line(img, puppet_x - 10.0, 0.0, left_hand[0], left_hand[1], (198, 198, 210), 0.8)
    _line(img, puppet_x + 10.0, 0.0, right_hand[0], right_hand[1], (198, 198, 210), 0.8)
    _line(img, puppet_x, 0.0, head[0], head[1], (214, 214, 226), 0.8)

    _line(img, puppet_x - 6.0, puppet_y - 2.0, left_hand[0], left_hand[1], (184, 132, 66), 2.2)
    _line(img, puppet_x + 6.0, puppet_y - 2.0, right_hand[0], right_hand[1], (184, 132, 66), 2.2)
    _rectangle(img, puppet_x - 7.0, puppet_y - 4.0, puppet_x + 7.0, puppet_y + 10.0, (214, 174, 92))
    _rectangle(img, puppet_x - 7.0, puppet_y + 8.0, puppet_x + 7.0, puppet_y + 11.0, (150, 102, 54))
    _circle(img, head[0], head[1], 6.2, (236, 205, 162))
    _rectangle(img, head[0] - 3.0, head[1] - 1.5, head[0] - 1.0, head[1] + 1.0, (35, 28, 28))
    _rectangle(img, head[0] + 1.0, head[1] - 1.5, head[0] + 3.0, head[1] + 1.0, (35, 28, 28))

    if 4.0 <= t < 6.0:
        mouth_open = 1.5 + 1.2 * abs(np.sin(4.0 * t))
        _rectangle(
            img,
            head[0] - 3.0,
            head[1] + 2.2,
            head[0] + 3.0,
            head[1] + 2.2 + mouth_open,
            (72, 24, 28),
        )
    else:
        _line(img, head[0] - 2.5, head[1] + 3.5, head[0] + 2.5, head[1] + 3.5, (92, 45, 42), 1.0)

    _circle(img, left_hand[0], left_hand[1], 2.2, (236, 205, 162))
    _circle(img, right_hand[0], right_hand[1], 2.2, (236, 205, 162))

    prop_x = q(20.0 + (t * 5.0) % 56.0)
    _circle(img, prop_x, q(52.0 + 0.8 * np.sin(2.0 * t)), 3.0, (245, 196, 64))

    # Slow foreground curtain crossing in the closing shot: large occlusion area.
    if 6.42 <= t <= 6.78:
        curtain_x = q(-42.0 + (t - 6.42) * 64.0)
        _rectangle(img, curtain_x, 14.0, curtain_x + 58.0, 56.0, (126, 18, 38))
        for fold in (11, 29, 47):
            _rectangle(img, curtain_x + fold, 14.0, curtain_x + fold + 2, 56.0, (78, 10, 24))
        _rectangle(img, curtain_x, 14.0, curtain_x + 58.0, 18.0, (168, 30, 52))

    # Very fast foreground bar in the old-camera closing segment: exceeds the
    # default block search radius and creates a clear motion-estimation failure.
    if 7.14 <= t <= 7.30:
        bar_x = q(-28.0 + (t - 7.14) * 260.0)
        _rectangle(img, bar_x, 24.0, bar_x + 44.0, 48.0, (38, 28, 34))
        _rectangle(img, bar_x, 24.0, bar_x + 44.0, 28.0, (92, 70, 72))

    return np.clip(np.rint(img), 0, 255).astype(np.uint8)


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n", encoding="utf-8")


def _camera_record(
    root: Path,
    *,
    camera_id: str,
    name: str,
    role: str,
    fps: float,
    start: float,
    duration: float,
    interlaced: bool,
    notes: str,
) -> dict[str, Any]:
    camera_dir = root / "cameras"
    camera_dir.mkdir(parents=True, exist_ok=True)

    if interlaced:
        record_count = int(np.ceil(duration * fps)) + 1
        field_height = HEIGHT // 2
        fields = np.empty((record_count, field_height, WIDTH, 3), dtype=np.uint8)
        parity = np.empty(record_count, dtype=np.int8)
        timestamps = start + np.arange(record_count, dtype=np.float64) / fps
        for index, timestamp in enumerate(timestamps):
            full_frame = render_scene(float(timestamp))
            if index % 2 == 0:
                parity[index] = 1
                fields[index] = full_frame[0::2, :, :]
            else:
                parity[index] = 0
                fields[index] = full_frame[1::2, :, :]
        frames_file = f"cameras/{camera_id}_fields.npy"
        parity_file = f"cameras/{camera_id}_parity.npy"
        np.save(root / frames_file, fields)
        np.save(root / parity_file, parity)
        return {
            "camera_id": camera_id,
            "name": name,
            "role": role,
            "fps": fps,
            "start_timestamp_s": start,
            "width": WIDTH,
            "height": HEIGHT,
            "frames_file": frames_file,
            "timestamps_file": f"cameras/{camera_id}_timestamps.npy",
            "parity_file": parity_file,
            "interlaced": True,
            "field_parity_top_value": 1,
            "field_layout": "alternating_half_height_fields; parity 1=even rows/top, parity 0=odd rows/bottom",
            "notes": notes,
        }

    record_count = int(np.ceil(duration * fps)) + 1
    frames = np.empty((record_count, HEIGHT, WIDTH, 3), dtype=np.uint8)
    timestamps = start + np.arange(record_count, dtype=np.float64) / fps
    for index, timestamp in enumerate(timestamps):
        frames[index] = render_scene(float(timestamp))
    frames_file = f"cameras/{camera_id}_frames.npy"
    np.save(root / frames_file, frames)
    return {
        "camera_id": camera_id,
        "name": name,
        "role": role,
        "fps": fps,
        "start_timestamp_s": start,
        "width": WIDTH,
        "height": HEIGHT,
        "frames_file": frames_file,
        "timestamps_file": f"cameras/{camera_id}_timestamps.npy",
        "interlaced": False,
        "notes": notes,
    }


def generate_sample_project(output_dir: str | Path) -> Path:
    """Generate a repeatable project plus embedded target-frame and beat truth."""

    output = Path(output_dir)
    if output.exists():
        shutil.rmtree(output)
    output.mkdir(parents=True, exist_ok=True)
    (output / "truth").mkdir(parents=True, exist_ok=True)

    cameras = [
        _camera_record(
            output,
            camera_id="C1",
            name="前景提线机位",
            role="foreground_50field_interlaced",
            fps=50.0,
            start=0.0,
            duration=4.10,
            interlaced=True,
            notes="50 fields/s; pair odd/even fields into 25 progressive rows.",
        ),
        _camera_record(
            output,
            camera_id="C2",
            name="侧位走位机位",
            role="side_25fps",
            fps=25.0,
            start=0.0,
            duration=6.10,
            interlaced=False,
            notes="Exact 25 fps target ratio.",
        ),
        _camera_record(
            output,
            camera_id="C3",
            name="台口口型机位",
            role="front_30fps",
            fps=30.0,
            start=3.97,
            duration=4.10,
            interlaced=False,
            notes="Starts 0.03 s before S3; 30/25 ratio is non-integer.",
        ),
        _camera_record(
            output,
            camera_id="C4",
            name="老设备谢幕机位",
            role="curtain_24fps_legacy",
            fps=24.0,
            start=5.96,
            duration=2.10,
            interlaced=False,
            notes="Legacy 24 fps device; starts 0.04 s before S4.",
        ),
    ]

    # Timestamp arrays are written after metadata construction for both layouts.
    for camera in cameras:
        camera_id = camera["camera_id"]
        fps = float(camera["fps"])
        start = float(camera["start_timestamp_s"])
        frames_path = output / camera["frames_file"]
        frame_count = int(np.load(frames_path, mmap_mode="r").shape[0])
        timestamps = start + np.arange(frame_count, dtype=np.float64) / fps
        np.save(output / camera["timestamps_file"], timestamps)

    shots = [
        {"shot_id": "S1", "title": "开场提线细节", "start_time_s": 0.0, "end_time_s": 2.0, "master_camera_id": "C1"},
        {"shot_id": "S2", "title": "侧位木偶走位", "start_time_s": 2.0, "end_time_s": 4.0, "master_camera_id": "C2"},
        {"shot_id": "S3", "title": "台口台词口型", "start_time_s": 4.0, "end_time_s": 6.0, "master_camera_id": "C3"},
        {"shot_id": "S4", "title": "谢幕与落幕", "start_time_s": 6.0, "end_time_s": 8.0, "master_camera_id": "C4"},
    ]

    beats = [
        {"beat_id": "B01", "seq": 1, "beat_type": "action", "shot_id": "S1", "time_s": 0.32, "label": "提线起势"},
        {"beat_id": "B02", "seq": 2, "beat_type": "dialogue", "shot_id": "S1", "time_s": 1.47, "label": "第一句台词"},
        {"beat_id": "B03", "seq": 3, "beat_type": "action", "shot_id": "S2", "time_s": 2.02, "label": "入画第一步"},
        {"beat_id": "B04", "seq": 4, "beat_type": "action", "shot_id": "S2", "time_s": 2.25, "label": "走位转折"},
        {"beat_id": "B05", "seq": 5, "beat_type": "dialogue", "shot_id": "S3", "time_s": 4.12, "label": "口型节拍一"},
        {"beat_id": "B06", "seq": 6, "beat_type": "dialogue", "shot_id": "S3", "time_s": 5.37, "label": "口型节拍二"},
        {"beat_id": "B07", "seq": 7, "beat_type": "dialogue", "shot_id": "S4", "time_s": 6.28, "label": "谢幕台词"},
        {"beat_id": "B08", "seq": 8, "beat_type": "action", "shot_id": "S4", "time_s": 7.97, "label": "谢幕定格"},
    ]

    bindings = [
        {"shot_id": "S1", "camera_id": "C1", "role": "master"},
        {"shot_id": "S1", "camera_id": "C2", "role": "secondary"},
        {"shot_id": "S2", "camera_id": "C2", "role": "master"},
        {"shot_id": "S2", "camera_id": "C1", "role": "secondary"},
        {"shot_id": "S3", "camera_id": "C3", "role": "master"},
        {"shot_id": "S3", "camera_id": "C2", "role": "secondary"},
        {"shot_id": "S4", "camera_id": "C4", "role": "master"},
        {"shot_id": "S4", "camera_id": "C3", "role": "secondary"},
    ]

    project_payload = {
        "schema_version": "1.0",
        "project_id": "puppet_theater_deterministic_demo",
        "generator": "puppet_sync.generator.generate_sample_project",
        "seed": SEED,
        "target_fps": TARGET_FPS,
        "program_duration_s": PROGRAM_DURATION,
        "pixel_format": "uint8 RGB",
        "policies": DEFAULT_POLICIES,
        "shots": shots,
        "beats": beats,
        "cameras": cameras,
        "camera_bindings": bindings,
    }
    _write_json(output / "project.json", project_payload)

    truth_frames = np.stack([render_scene(index / TARGET_FPS) for index in range(int(PROGRAM_DURATION * TARGET_FPS) + 1)])
    np.save(output / "truth" / "truth_target_frames.npy", truth_frames)

    hand_check = {
        "target_fps": TARGET_FPS,
        "program_duration_s": PROGRAM_DURATION,
        "frame_rounding": "floor(time * target_fps + 0.5)",
        "beats": [
            {
                "beat_id": "B01",
                "time_s": 0.32,
                "expected_target_frame": 8,
                "master_camera": "C1",
                "expected_mapping_fps": 25.0,
                "expected_source_position": 8.0,
                "expected_left_source_frame": 8,
                "expected_right_source_frame": 8,
                "expected_weight": 0.0,
                "expected_method": "nearest_source",
            },
            {
                "beat_id": "B02",
                "time_s": 1.47,
                "expected_target_frame": 37,
                "master_camera": "C1",
                "expected_mapping_fps": 25.0,
                "expected_source_position": 37.0,
                "expected_left_source_frame": 37,
                "expected_right_source_frame": 37,
                "expected_weight": 0.0,
                "expected_method": "nearest_source",
            },
            {
                "beat_id": "B03",
                "time_s": 2.02,
                "expected_target_frame": 51,
                "master_camera": "C2",
                "expected_mapping_fps": 25.0,
                "expected_source_position": 51.0,
                "expected_left_source_frame": 51,
                "expected_right_source_frame": 51,
                "expected_weight": 0.0,
                "expected_method": "nearest_source",
            },
            {
                "beat_id": "B04",
                "time_s": 2.25,
                "expected_target_frame": 56,
                "master_camera": "C2",
                "expected_mapping_fps": 25.0,
                "expected_source_position": 56.0,
                "expected_left_source_frame": 56,
                "expected_right_source_frame": 56,
                "expected_weight": 0.0,
                "expected_method": "nearest_source",
            },
            {
                "beat_id": "B05",
                "time_s": 4.12,
                "expected_target_frame": 103,
                "master_camera": "C3",
                "expected_mapping_fps": 30.0,
                "expected_source_position": 4.5,
                "expected_left_source_frame": 4,
                "expected_right_source_frame": 5,
                "expected_weight": 0.5,
                "expected_method": "mc_interpolated",
            },
            {
                "beat_id": "B06",
                "time_s": 5.37,
                "expected_target_frame": 134,
                "master_camera": "C3",
                "expected_mapping_fps": 30.0,
                "expected_source_position_at_target_frame": 41.7,
                "expected_left_source_frame": 41,
                "expected_right_source_frame": 42,
                "expected_weight": 0.7,
                "expected_method": "mc_interpolated",
            },
            {
                "beat_id": "B07",
                "time_s": 6.28,
                "expected_target_frame": 157,
                "master_camera": "C4",
                "expected_mapping_fps": 24.0,
                "expected_source_position": 7.68,
                "expected_left_source_frame": 7,
                "expected_right_source_frame": 8,
                "expected_weight": 0.68,
                "expected_method": "mc_interpolated",
            },
            {
                "beat_id": "B08",
                "time_s": 7.97,
                "expected_target_frame": 199,
                "master_camera": "C4",
                "expected_mapping_fps": 24.0,
                "expected_source_position": 48.0,
                "expected_left_source_frame": 48,
                "expected_right_source_frame": 48,
                "expected_weight": 0.0,
                "expected_method": "source_exact",
            },
        ],
        "shot_ranges": [
            {"shot_id": "S1", "start_frame": 0, "end_frame_exclusive": 50},
            {"shot_id": "S2", "start_frame": 50, "end_frame_exclusive": 100},
            {"shot_id": "S3", "start_frame": 100, "end_frame_exclusive": 150},
            {"shot_id": "S4", "start_frame": 150, "end_frame_exclusive": 200},
        ],
    }
    _write_json(output / "truth" / "hand_check_expected.json", hand_check)

    return output


def apply_beat_revision(project_dir: str | Path, beat_id: str = "B06", new_time_s: float = 5.42) -> Path:
    """Copy a generated project and apply a deterministic beat-time revision."""

    source = Path(project_dir)
    revised = source.parent / f"{source.name}_revised"
    if revised.exists():
        shutil.rmtree(revised)
    shutil.copytree(source, revised)
    manifest_path = revised / "project.json"
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    old_time = None
    for beat in payload["beats"]:
        if beat["beat_id"] == beat_id:
            old_time = beat["time_s"]
            beat["time_s"] = float(new_time_s)
    if old_time is None:
        raise KeyError(f"beat {beat_id} not found")
    payload["revision"] = {
        "revision_id": "REV-BEAT-001",
        "type": "beat_time",
        "beat_id": beat_id,
        "old_time_s": old_time,
        "new_time_s": float(new_time_s),
        "reason": "deterministic incremental recomputation acceptance revision",
    }
    manifest_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _write_json(
        revised / "revision.json",
        {
            "revision_id": "REV-BEAT-001",
            "changes": [
                {
                    "type": "beat_time",
                    "entity_type": "beat",
                    "entity_id": beat_id,
                    "field_path": f"beats[{beat_id}].time_s",
                    "old_value_s": old_time,
                    "new_value_s": float(new_time_s),
                    "affected_shot_id": next(b["shot_id"] for b in payload["beats"] if b["beat_id"] == beat_id),
                }
            ],
        },
    )
    return revised


def apply_camera_revision(
    project_dir: str | Path,
    camera_id: str,
    field: str,
    new_value: float,
) -> Path:
    """Copy a project and revise a camera fps/start timestamp plus its time array."""

    if field not in {"fps", "start_timestamp_s"}:
        raise ValueError("camera revision field must be fps or start_timestamp_s")
    source = Path(project_dir)
    revised = source.parent / f"{source.name}_camera_revised"
    if revised.exists():
        shutil.rmtree(revised)
    shutil.copytree(source, revised)

    manifest_path = revised / "project.json"
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    camera_index = next(index for index, camera in enumerate(payload["cameras"]) if camera["camera_id"] == camera_id)
    camera = payload["cameras"][camera_index]
    old_value = camera[field]
    camera[field] = float(new_value)

    frame_count = int(np.load(revised / camera["frames_file"], mmap_mode="r").shape[0])
    timestamps = float(camera["start_timestamp_s"]) + np.arange(frame_count, dtype=np.float64) / float(camera["fps"])
    np.save(revised / camera["timestamps_file"], timestamps)

    change_type = "camera_fps" if field == "fps" else "camera_start_timestamp"
    payload["revision"] = {
        "revision_id": "REV-CAMERA-001",
        "type": change_type,
        "camera_id": camera_id,
        "field": field,
        "old_value": old_value,
        "new_value": float(new_value),
    }
    manifest_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _write_json(
        revised / "revision.json",
        {
            "revision_id": "REV-CAMERA-001",
            "changes": [
                {
                    "type": change_type,
                    "entity_type": "camera",
                    "entity_id": camera_id,
                    "camera_id": camera_id,
                    "field_path": f"cameras[{camera_index}].{field}",
                    "old_value": old_value,
                    "new_value": float(new_value),
                }
            ],
        },
    )
    return revised
