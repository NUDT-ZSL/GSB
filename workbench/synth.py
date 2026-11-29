from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np

from .bitmap_font import draw_text, fit_text_scale
from .config import config_hash
from .io_utils import ensure_dir, save_json, save_npy, sha256_file

DEFAULT_SEED = 20261130


def build_sample_config(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    config: dict[str, Any] = {
        "schema_version": 1,
        "seed": int(seed),
        "fps": 10,
        "duration": 12.0,
        "frame_count": 120,
        "width": 320,
        "height": 180,
        "sign_size": 96,
        "sign_background_rgb": [18, 176, 74],
        "segments": [
            {
                "id": 0,
                "title": "orientation",
                "start": 0.0,
                "end": 3.0,
                "window": {
                    "x": 212,
                    "y": 14,
                    "scale": 0.82,
                    "start_offset": 0.15,
                    "end_offset": 2.88,
                },
            },
            {
                "id": 1,
                "title": "reach",
                "start": 3.0,
                "end": 6.0,
                "window": {
                    "x": 24,
                    "y": 20,
                    "scale": 0.94,
                    "start_offset": 0.12,
                    "end_offset": 2.90,
                },
            },
            {
                "id": 2,
                "title": "release",
                "start": 6.0,
                "end": 9.0,
                "window": {
                    "x": 220,
                    "y": 76,
                    "scale": 0.86,
                    "start_offset": 0.10,
                    "end_offset": 2.82,
                },
            },
            {
                "id": 3,
                "title": "pause",
                "start": 9.0,
                "end": 12.0,
                "window": {
                    "x": 194,
                    "y": 12,
                    "scale": 0.90,
                    "start_offset": 0.14,
                    "end_offset": 2.86,
                },
            },
        ],
        "captions": [
            {
                "id": "C0",
                "segment_id": 0,
                "text": "WRIST AND FINGER ALIGNMENT",
                "start_offset": 0.16,
                "end_offset": 2.92,
            },
            {
                "id": "C1",
                "segment_id": 1,
                "text": "REACH THEN CLOSE THE GRIP",
                "start_offset": 0.18,
                "end_offset": 2.88,
            },
            {
                "id": "C2",
                "segment_id": 2,
                "text": "RELEASE SLOWLY KEEP BALANCE",
                "start_offset": 0.22,
                "end_offset": 2.78,
            },
            {
                "id": "C3",
                "segment_id": 3,
                "text": "PAUSE AND CHECK THE TARGET",
                "start_offset": 0.20,
                "end_offset": 2.84,
            },
        ],
        "keywords": [
            {
                "id": "KW0",
                "segment_id": 0,
                "text": "REACH",
                "rect": [203, 30, 102, 24],
                "start": 0.55,
                "end": 2.65,
            },
            {
                "id": "KW1",
                "segment_id": 1,
                "text": "GRASP",
                "rect": [203, 64, 102, 24],
                "start": 3.45,
                "end": 5.35,
            },
            {
                "id": "KW2",
                "segment_id": 2,
                "text": "RELEASE",
                "rect": [203, 98, 102, 24],
                "start": 6.40,
                "end": 8.45,
            },
            {
                "id": "KW3",
                "segment_id": 3,
                "text": "PAUSE",
                "rect": [203, 132, 102, 24],
                "start": 9.45,
                "end": 11.35,
            },
        ],
    }
    return config


def build_revision_configs(base_config: dict[str, Any]) -> dict[str, dict[str, Any]]:
    v2 = {
        **base_config,
        "segments": [
            {
                **segment,
                "window": {
                    **segment["window"],
                    **(
                        {
                            "x": 196,
                            "y": 56,
                            "scale": 0.90,
                            "end_offset": 2.74,
                        }
                        if int(segment["id"]) == 1
                        else {}
                    ),
                },
            }
            for segment in base_config["segments"]
        ],
    }
    v3 = {
        **v2,
        "segments": [
            {
                **segment,
                **({"end": 9.2} if int(segment["id"]) == 2 else {}),
                **({"start": 9.2} if int(segment["id"]) == 3 else {}),
                "window": {
                    **segment["window"],
                    **(
                        {"scale": 0.80, "x": 214}
                        if int(segment["id"]) == 2
                        else {}
                    ),
                    **({"end_offset": 2.68} if int(segment["id"]) == 3 else {}),
                },
            }
            for segment in v2["segments"]
        ],
        "captions": [
            {
                **caption,
                **({"end_offset": 2.64} if str(caption["id"]) == "C3" else {}),
            }
            for caption in v2["captions"]
        ],
    }
    return {"v2": v2, "v3": v3}


def _grid(height: int, width: int) -> tuple[np.ndarray, np.ndarray]:
    yy, xx = np.mgrid[0:height, 0:width]
    return xx.astype(np.float32), yy.astype(np.float32)


def _ellipse_coverage(
    xx: np.ndarray,
    yy: np.ndarray,
    center: tuple[float, float],
    radii: tuple[float, float],
    rotation: float = 0.0,
) -> np.ndarray:
    cx, cy = center
    rx, ry = radii
    cos_a = math.cos(rotation)
    sin_a = math.sin(rotation)
    dx = xx - cx
    dy = yy - cy
    xr = cos_a * dx + sin_a * dy
    yr = -sin_a * dx + cos_a * dy
    q = (xr / rx) ** 2 + (yr / ry) ** 2
    distance = (np.sqrt(q) - 1.0) * min(rx, ry)
    return np.clip(0.5 - distance, 0.0, 1.0)


def _capsule_coverage(
    xx: np.ndarray,
    yy: np.ndarray,
    start: tuple[float, float],
    end: tuple[float, float],
    radius: float,
) -> np.ndarray:
    ax, ay = start
    bx, by = end
    vx = bx - ax
    vy = by - ay
    denominator = vx * vx + vy * vy
    if denominator < 1e-9:
        distance = np.sqrt((xx - ax) ** 2 + (yy - ay) ** 2) - radius
        return np.clip(0.5 - distance, 0.0, 1.0)
    projection = ((xx - ax) * vx + (yy - ay) * vy) / denominator
    projection = np.clip(projection, 0.0, 1.0)
    px = ax + projection * vx
    py = ay + projection * vy
    distance = np.sqrt((xx - px) ** 2 + (yy - py) ** 2) - radius
    return np.clip(0.5 - distance, 0.0, 1.0)


def _rotate_point(
    point: np.ndarray, origin: np.ndarray, angle: float
) -> np.ndarray:
    delta = point - origin
    cos_a = math.cos(angle)
    sin_a = math.sin(angle)
    return origin + np.array(
        [cos_a * delta[0] - sin_a * delta[1], sin_a * delta[0] + cos_a * delta[1]],
        dtype=np.float32,
    )


def _sign_pose(frame_index: int, fps: float, phase: float = 0.0) -> tuple[np.ndarray, list[str]]:
    t = float(frame_index) / float(fps)
    wrist = np.array([48.0, 74.0], dtype=np.float32)
    chains_rel = [
        np.array([[37, 64], [32, 57], [27, 50], [23, 45]], dtype=np.float32),
        np.array([[43, 44], [41, 34], [40, 25], [40, 17]], dtype=np.float32),
        np.array([[50, 42], [50, 31], [50, 22], [50, 14]], dtype=np.float32),
        np.array([[57, 44], [59, 34], [61, 26], [63, 18]], dtype=np.float32),
        np.array([[64, 47], [67, 39], [70, 32], [73, 26]], dtype=np.float32),
    ]
    names = [
        "wrist",
        "thumb_cmc",
        "thumb_mcp",
        "thumb_ip",
        "thumb_tip",
        "index_mcp",
        "index_pip",
        "index_dip",
        "index_tip",
        "middle_mcp",
        "middle_pip",
        "middle_dip",
        "middle_tip",
        "ring_mcp",
        "ring_pip",
        "ring_dip",
        "ring_tip",
        "pinky_mcp",
        "pinky_pip",
        "pinky_dip",
        "pinky_tip",
    ]
    chains: list[np.ndarray] = []
    finger_phases = [0.4, 1.4, 2.2, 3.0, 3.8]
    for finger_index, chain in enumerate(chains_rel):
        curl = 0.012 + 0.011 * math.sin(2.0 * math.pi * t / 2.4 + finger_phases[finger_index] + phase)
        spread = 0.030 * math.sin(2.0 * math.pi * t / 3.1 + finger_phases[finger_index] * 0.7)
        transformed = chain.copy()
        mcp = chain[1] if finger_index == 0 else chain[0]
        for point_index, point in enumerate(chain):
            local = _rotate_point(point, mcp, spread * (point_index / 3.0))
            local[1] += curl * (point_index**2) * 8.0
            local[0] += 0.55 * math.sin(
                2.0 * math.pi * t / 1.8 + finger_phases[finger_index] + point_index * 0.4
            )
            transformed[point_index] = local
        chains.append(transformed)

    global_rotation = 0.11 * math.sin(2.0 * math.pi * t / 4.2 + 0.6 + phase)
    shift = np.array(
        [
            2.6 * math.sin(2.0 * math.pi * t / 4.0 + 0.3)
            + 0.5 * math.sin(2.0 * math.pi * t / 1.2),
            2.2 * math.sin(2.0 * math.pi * t / 5.1 + 0.7),
        ],
        dtype=np.float32,
    )
    all_points = [wrist] + [point for chain in chains for point in chain]
    points = np.stack(all_points, axis=0)
    points = np.stack(
        [_rotate_point(point, wrist, global_rotation) + shift for point in points]
    ).astype(np.float32)
    keypoints = points.reshape(21, 2)
    return keypoints, names


def _render_sign_frame(
    keypoints: np.ndarray,
    config: dict[str, Any],
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    size = int(config["sign_size"])
    xx, yy = _grid(size, size)
    wrist = keypoints[0]
    # Palm follows the wrist; the chains define the visible finger envelope.
    palm_center = wrist + np.array([1.0, -17.0], dtype=np.float32)
    palm_angle = 0.11 * math.atan2(
        float(keypoints[4, 1] - keypoints[17, 1]),
        float(keypoints[4, 0] - keypoints[17, 0]),
    )
    coverage = _ellipse_coverage(
        xx,
        yy,
        (float(palm_center[0]), float(palm_center[1])),
        (20.5, 23.5),
        rotation=palm_angle,
    )
    coverage = np.maximum(
        coverage,
        _capsule_coverage(
            xx,
            yy,
            (float(wrist[0]), float(wrist[1] + 2.0)),
            (float(palm_center[0]), float(palm_center[1])),
            11.5,
        ),
    )
    finger_radii = [4.4, 3.9, 3.8, 3.6, 3.3]
    for finger_index in range(5):
        offset = 1 + finger_index * 4
        chain = keypoints[offset : offset + 4]
        for joint_index in range(3):
            coverage = np.maximum(
                coverage,
                _capsule_coverage(
                    xx,
                    yy,
                    (float(chain[joint_index, 0]), float(chain[joint_index, 1])),
                    (float(chain[joint_index + 1, 0]), float(chain[joint_index + 1, 1])),
                    finger_radii[finger_index] - joint_index * 0.25,
                ),
            )
        coverage = np.maximum(
            coverage,
            _ellipse_coverage(
                xx,
                yy,
                (float(chain[3, 0]), float(chain[3, 1])),
                (finger_radii[finger_index] * 0.9, finger_radii[finger_index] * 0.9),
            ),
        )

    coverage = np.clip(coverage, 0.0, 1.0).astype(np.float32)
    clean_fg = np.empty((size, size, 3), dtype=np.float32)
    base_r = 205.0 + 10.0 * np.sin(xx / 29.0) - 7.0 * np.cos(yy / 23.0)
    base_g = 143.0 + 9.0 * np.cos((xx + yy) / 37.0)
    base_b = 116.0 + 7.0 * np.sin((yy - xx) / 31.0)
    clean_fg[..., 0] = np.clip(base_r, 0, 255)
    clean_fg[..., 1] = np.clip(base_g, 0, 255)
    clean_fg[..., 2] = np.clip(base_b, 0, 255)

    background = np.asarray(config["sign_background_rgb"], dtype=np.float32)
    spill = (0.22 * (1.0 - coverage) ** 1.5)[..., None]
    spilled_fg = clean_fg * (1.0 - spill) + background * spill
    noise = rng.integers(-2, 3, size=(size, size, 1), dtype=np.int16).astype(np.float32)
    observed_bg = background + noise + 1.5 * np.sin(yy / 17.0)[..., None]
    observed = coverage[..., None] * spilled_fg + (1.0 - coverage[..., None]) * observed_bg
    observed = np.clip(np.rint(observed), 0, 255).astype(np.uint8)
    return observed, coverage, clean_fg


def _teacher_coverage(frame_index: int, width: int, height: int) -> tuple[np.ndarray, np.ndarray]:
    xx, yy = _grid(height, width)
    t = frame_index / 10.0
    head = _ellipse_coverage(xx, yy, (83.0, 53.0 + 1.0 * math.sin(t)), (17.0, 20.0))
    body = _capsule_coverage(xx, yy, (81.0, 124.0), (84.0, 79.0), 28.0)
    arm = _capsule_coverage(
        xx,
        yy,
        (98.0, 82.0),
        (142.0 + 8.0 * math.sin(t * 1.2), 101.0 + 6.0 * math.cos(t)),
        9.0,
    )
    teacher = np.maximum(np.maximum(head, body), arm)
    return teacher, np.maximum(head, body)


def _render_main_frame(
    frame_index: int,
    config: dict[str, Any],
    board_mask: np.ndarray,
    static_teacher_mask: np.ndarray,
) -> np.ndarray:
    height = int(config["height"])
    width = int(config["width"])
    xx, yy = _grid(height, width)
    image = np.empty((height, width, 3), dtype=np.float32)
    image[..., 0] = 34.0 + 12.0 * (xx / width)
    image[..., 1] = 39.0 + 13.0 * (xx / width)
    image[..., 2] = 54.0 + 17.0 * (yy / height)
    floor = yy >= 119
    image[floor, 0] = 57.0 + 8.0 * (xx[floor] / width)
    image[floor, 1] = 49.0 + 5.0 * (xx[floor] / width)
    image[floor, 2] = 42.0

    # Soft window light and podium.
    light = np.exp(-(((xx - 68.0) / 25.0) ** 2 + ((yy - 43.0) / 18.0) ** 2))
    image += (light * 24.0)[..., None] * np.array([1.0, 0.94, 0.76], dtype=np.float32)
    podium = _capsule_coverage(xx, yy, (42.0, 131.0), (101.0, 131.0), 19.0)
    image = image * (1.0 - podium[..., None]) + podium[..., None] * np.array(
        [84.0, 64.0, 50.0], dtype=np.float32
    )

    board_rgb = np.array([232.0, 233.0, 224.0], dtype=np.float32)
    image[board_mask] = board_rgb
    board_border = np.zeros((height, width), dtype=bool)
    board_border[12:166, 184:314] = True
    board_border[17:161, 189:309] = False
    image[board_border] = np.array([84.0, 70.0, 54.0], dtype=np.float32)
    # Faint board ruling helps visually confirm highlight placement.
    for y0 in (57, 91, 125, 157):
        image[y0 : y0 + 1, 192:306] = np.array([207.0, 207.0, 198.0], dtype=np.float32)

    teacher, _ = _teacher_coverage(frame_index, width, height)
    teacher_color = np.array([43.0, 57.0, 74.0], dtype=np.float32)
    shirt_highlight = 18.0 * np.clip((xx - 70.0) / 40.0, 0.0, 1.0)
    teacher_color = teacher_color + shirt_highlight[..., None] * np.array(
        [0.20, 0.56, 1.0], dtype=np.float32
    )
    image = image * (1.0 - teacher[..., None]) + teacher[..., None] * teacher_color

    noise = np.random.default_rng(int(config["seed"]) + 1009 * frame_index).integers(
        -2, 3, size=(height, width, 1), dtype=np.int16
    )
    image = np.clip(np.rint(image + noise.astype(np.float32)), 0, 255).astype(np.uint8)

    draw_text(image, "ACCESSIBLE LECTURE", 190, 20, (37, 58, 84), scale=1, spacing=1)
    for keyword in config["keywords"]:
        x, y, w, h = [int(value) for value in keyword["rect"]]
        scale = fit_text_scale(str(keyword["text"]), w - 8, preferred=2, minimum=1)
        draw_text(
            image,
            str(keyword["text"]),
            x + 5,
            y + (h - 7 * scale) // 2,
            (40, 68, 96),
            scale=scale,
            spacing=1,
        )

    # A small live marker makes frame identity visible without encoding text in metadata.
    marker_x = 8 + (frame_index % 12) * 2
    image[164:168, marker_x : marker_x + 10] = np.array([230, 190, 80], dtype=np.uint8)
    _ = static_teacher_mask
    return image


def generate_sample(
    config: dict[str, Any],
    sample_dir: str | Path,
) -> dict[str, Any]:
    target = ensure_dir(sample_dir)
    seed = int(config["seed"])
    frame_count = int(config["frame_count"])
    fps = float(config["fps"])
    width = int(config["width"])
    height = int(config["height"])
    timestamps = np.arange(frame_count, dtype=np.float64) / fps

    board_mask = np.zeros((height, width), dtype=bool)
    board_mask[13:166, 184:314] = True
    teacher_frames = []
    main_frames = np.empty((frame_count, height, width, 3), dtype=np.uint8)
    for frame_index in range(frame_count):
        teacher_frame, _ = _teacher_coverage(frame_index, width, height)
        teacher_frames.append(teacher_frame > 0.08)
        main_frames[frame_index] = _render_main_frame(
            frame_index, config, board_mask, teacher_frames[-1]
        )
    teacher_mask = np.logical_or.reduce(np.stack(teacher_frames, axis=0), axis=0)

    sign_size = int(config["sign_size"])
    sign_frames = np.empty((frame_count, sign_size, sign_size, 3), dtype=np.uint8)
    hand_alpha_truth = np.empty((frame_count, sign_size, sign_size), dtype=np.float32)
    hand_keypoints = np.empty((frame_count, 21, 2), dtype=np.float32)
    keypoint_names: list[str] = []
    for frame_index in range(frame_count):
        keypoints, names = _sign_pose(frame_index, fps)
        keypoint_names = names
        rng = np.random.default_rng(seed + 7919 * frame_index)
        observed, coverage, _ = _render_sign_frame(keypoints, config, rng)
        sign_frames[frame_index] = observed
        hand_alpha_truth[frame_index] = coverage
        hand_keypoints[frame_index] = keypoints
    hand_contour_truth = hand_alpha_truth >= 0.5

    save_npy(target / "main_frames.npy", main_frames)
    save_npy(target / "timestamps.npy", timestamps)
    save_npy(target / "main_teacher_mask.npy", teacher_mask)
    save_npy(target / "board_mask.npy", board_mask)
    save_npy(target / "sign_frames.npy", sign_frames)
    save_npy(target / "sign_keypoints.npy", hand_keypoints)
    save_npy(target / "hand_contour_truth.npy", hand_contour_truth)
    save_npy(target / "hand_alpha_truth.npy", hand_alpha_truth)
    save_json(target / "config.json", config)
    revisions = build_revision_configs(config)
    revisions_dir = ensure_dir(target / "revisions")
    for version, revision in revisions.items():
        save_json(revisions_dir / f"{version}_config.json", revision)
    save_json(
        target / "keypoint_names.json",
        {"format": "21-point hand", "names": keypoint_names},
    )

    manifest: dict[str, Any] = {
        "seed": seed,
        "config_hash": config_hash(config),
        "frame_count": frame_count,
        "timestamps": {
            "start": float(timestamps[0]),
            "end_exclusive": float(timestamps[-1] + 1.0 / fps),
            "fps": fps,
        },
        "shapes": {
            "main_frames": list(main_frames.shape),
            "sign_frames": list(sign_frames.shape),
            "hand_contour_truth": list(hand_contour_truth.shape),
            "sign_keypoints": list(hand_keypoints.shape),
        },
        "dtypes": {
            "main_frames": str(main_frames.dtype),
            "sign_frames": str(sign_frames.dtype),
            "hand_contour_truth": str(hand_contour_truth.dtype),
        },
        "files": {},
    }
    for name in (
        "main_frames.npy",
        "timestamps.npy",
        "main_teacher_mask.npy",
        "board_mask.npy",
        "sign_frames.npy",
        "sign_keypoints.npy",
        "hand_contour_truth.npy",
        "hand_alpha_truth.npy",
    ):
        path = target / name
        manifest["files"][name] = {
            "bytes": path.stat().st_size,
            "sha256": sha256_file(path),
        }
    save_json(target / "sample_manifest.json", manifest)
    return {
        "manifest": manifest,
        "main_frames": main_frames,
        "sign_frames": sign_frames,
        "timestamps": timestamps,
        "teacher_mask": teacher_mask,
        "board_mask": board_mask,
        "hand_keypoints": hand_keypoints,
        "hand_alpha_truth": hand_alpha_truth,
        "hand_contour_truth": hand_contour_truth,
    }
