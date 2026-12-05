"""确定性手语教学样本生成器。

生成内容：
- ``frames``: ``(T, H, W, 3)`` uint8 整数像素帧序列（含确定性传感器噪声）；
- 每个手势的逐帧矩形动作区域真值 ``gt_boxes``（仅用于验收，提取流程不读取）；
- 词汇标签 ``labels`` 与口播语音事件 ``events``（含发声时刻/强度/基频）；
- 观看者头部朝向轨迹 ``head``：列 0 为偏航角（偏振角，度），列 1 为俯仰角（度）；
- 字幕安全区逐帧矩形轨迹 ``subtitle``：``(T, 4)``，``[x, y, w, h]``。

坐标约定（与 :mod:`signmath.spatial` 一致）：图像坐标 x 向右、y 向下；
世界坐标 X 向右、Y 向上、Z 指向观看者，屏幕平面位于 Z=-D。
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, replace as dataclasses_replace
from pathlib import Path
from typing import Any

import numpy as np

from .config import Config
from .rng import deterministic_integer_noise

NOISE_SALT = 0x51A7E
TEXTURE_SALT = 0x7E57


@dataclass
class SampleBundle:
    cfg: Config
    seed: int
    frames: np.ndarray
    head: np.ndarray          # (T, 2) float64 [yaw_deg, pitch_deg]
    subtitle: np.ndarray      # (T, 4) int64 [x, y, w, h]
    segments: list[dict[str, Any]]
    events: list[dict[str, Any]]
    labels: list[dict[str, Any]]

    def gt_box_stack(self) -> np.ndarray:
        """返回 ``(S, T, 4)`` 真值框栈；非手势帧为 ``-1``。仅供验收使用。"""
        stack = np.full((len(self.segments), self.cfg.n_frames, 4), -1, dtype=np.int64)
        for index, seg in enumerate(self.segments):
            boxes = np.asarray(seg["gt_boxes"], dtype=np.int64)
            f0, f1 = seg["start_frame"], seg["end_frame"]
            stack[index, f0:f1] = boxes
        return stack


# ---------------------------------------------------------------------------
# 像素绘制原语（全部硬边、整数友好，保证帧差可复算）
# ---------------------------------------------------------------------------


def _paint_ellipse(frame: np.ndarray, mask: np.ndarray, cx: float, cy: float,
                   rx: float, ry: float, color: tuple[int, int, int]) -> None:
    height, width = mask.shape
    x0 = max(0, int(math.floor(cx - rx)) - 1)
    x1 = min(width - 1, int(math.ceil(cx + rx)) + 1)
    y0 = max(0, int(math.floor(cy - ry)) - 1)
    y1 = min(height - 1, int(math.ceil(cy + ry)) + 1)
    if x1 < x0 or y1 < y0:
        return
    yy, xx = np.mgrid[y0:y1 + 1, x0:x1 + 1]
    inside = ((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2 <= 1.0
    frame[y0:y1 + 1, x0:x1 + 1][inside] = color
    mask[y0:y1 + 1, x0:x1 + 1] |= inside


def _paint_segment(frame: np.ndarray, mask: np.ndarray, p0: tuple[float, float],
                   p1: tuple[float, float], radius: float,
                   color: tuple[int, int, int]) -> None:
    height, width = mask.shape
    ax, ay = p0
    bx, by = p1
    x0 = max(0, int(math.floor(min(ax, bx) - radius)) - 1)
    x1 = min(width - 1, int(math.ceil(max(ax, bx) + radius)) + 1)
    y0 = max(0, int(math.floor(min(ay, by) - radius)) - 1)
    y1 = min(height - 1, int(math.ceil(max(ay, by) + radius)) + 1)
    if x1 < x0 or y1 < y0:
        return
    yy, xx = np.mgrid[y0:y1 + 1, x0:x1 + 1]
    vx, vy = bx - ax, by - ay
    length_sq = vx * vx + vy * vy
    if length_sq <= 0.0:
        return
    t = np.clip(((xx - ax) * vx + (yy - ay) * vy) / length_sq, 0.0, 1.0)
    nearest_x = ax + t * vx
    nearest_y = ay + t * vy
    inside = (xx - nearest_x) ** 2 + (yy - nearest_y) ** 2 <= radius * radius
    frame[y0:y1 + 1, x0:x1 + 1][inside] = color
    mask[y0:y1 + 1, x0:x1 + 1] |= inside


def _paint_rect(frame: np.ndarray, mask: np.ndarray | None, rect: tuple[int, int, int, int],
                color: tuple[int, int, int]) -> None:
    x, y, w, h = rect
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(frame.shape[1], x + w), min(frame.shape[0], y + h)
    if x1 <= x0 or y1 <= y0:
        return
    frame[y0:y1, x0:x1] = color
    if mask is not None:
        mask[y0:y1, x0:x1] = True


def _paint_rect_outline(frame: np.ndarray, rect: tuple[int, int, int, int],
                       color: tuple[int, int, int], thickness: int = 2) -> None:
    x, y, w, h = rect
    _paint_rect(frame, None, (x, y, w, thickness), color)
    _paint_rect(frame, None, (x, y + h - thickness, w, thickness), color)
    _paint_rect(frame, None, (x, y, thickness, h), color)
    _paint_rect(frame, None, (x + w - thickness, y, thickness, h), color)


def _build_background(cfg: Config, seed: int) -> np.ndarray:
    """静态教室背景：墙面、黑板与粉笔板书、踢脚线与地面带。"""
    h, w = cfg.height, cfg.width
    bg = np.empty((h, w, 3), dtype=np.uint8)
    bg[:, :] = (235, 231, 223)

    texture = deterministic_integer_noise(seed ^ TEXTURE_SALT, h * w, 2).reshape(h, w)
    textured = np.clip(bg.astype(np.int16) + texture[:, :, None], 0, 255).astype(np.uint8)
    bg = textured

    wood = (122, 86, 54)
    board = (43, 78, 66)
    chalk = (216, 222, 210)
    _paint_rect_outline(bg, (10, 6, 140, 56), wood, thickness=2)
    _paint_rect(bg, None, (14, 10, 132, 48), board)

    # 粉笔写出的 “1+2=3” 静态板书。
    strokes: list[tuple[tuple[float, float], tuple[float, float]]] = [
        ((56, 24), (60, 20)), ((60, 20), (60, 44)),
        ((70, 32), (84, 32)), ((77, 25), (77, 39)),
        ((92, 24), (104, 24)), ((104, 24), (104, 32)),
        ((92, 32), (104, 32)), ((92, 32), (92, 40)),
        ((92, 40), (104, 40)),
        ((112, 29), (124, 29)), ((112, 37), (124, 37)),
        ((130, 24), (142, 24)), ((142, 24), (142, 40)),
        ((130, 32), (142, 32)), ((130, 40), (142, 40)),
    ]
    for p0, p1 in strokes:
        _paint_segment(bg, np.zeros((h, w), dtype=bool), p0, p1, 1.4, chalk)

    _paint_rect(bg, None, (0, 106, w, 2), (150, 140, 124))
    _paint_rect(bg, None, (0, 108, w, h - 108), (198, 192, 180))
    return bg


def _motion_center(spec: dict[str, Any], u: float) -> tuple[float, float]:
    motion = spec["motion"]
    if motion == "tap":
        cx = spec["cx0"] + (spec["cx1"] - spec["cx0"]) * u
        cy = spec["cy0"] + (spec["cy1"] - spec["cy0"]) * u
        cy -= spec.get("lift", 0.0) * math.sin(math.pi * u)
        return cx, cy
    if motion == "cross":
        cx = spec["cx0"] + (spec["cx1"] - spec["cx0"]) * u + spec["amp_x"] * math.sin(2 * math.pi * u)
        cy = spec["cy0"] + spec["amp_y"] * math.sin(2 * math.pi * u)
        return cx, cy
    if motion == "arc":
        cx = spec["cx0"] + spec["amp_x"] * math.sin(2 * math.pi * u + spec.get("phase0", 0.0))
        cy = spec["cy0"] - spec["amp_y"] * math.cos(2 * math.pi * u)
        return cx, cy
    if motion == "hold_low":
        cx = spec["cx0"] + spec["amp_x"] * math.sin(math.pi * u)
        cy = spec["cy0"] + spec["amp_y"] * math.sin(2 * math.pi * u)
        return cx, cy
    if motion == "tap_right_low":
        cx = spec["cx0"] + spec["amp_x"] * math.sin(math.pi * u)
        cy = spec["cy0"] + spec["amp_y"] * math.cos(2 * math.pi * u)
        return cx, cy
    raise ValueError(f"未知运动类型: {motion}")


def _cosine_keyframe_curve(time_axis: np.ndarray,
                           keys: list[tuple[float, float]]) -> np.ndarray:
    """关键帧之间余弦缓动插值，生成连续平滑的确定性轨迹。"""
    key_times = np.asarray([item[0] for item in keys], dtype=np.float64)
    key_values = np.asarray([item[1] for item in keys], dtype=np.float64)
    result = np.zeros_like(time_axis, dtype=np.float64)
    for index in range(len(keys) - 1):
        t0, v0 = key_times[index], key_values[index]
        t1, v1 = key_times[index + 1], key_values[index + 1]
        segment_mask = (time_axis >= t0) & (time_axis <= t1)
        u = np.clip((time_axis[segment_mask] - t0) / max(1e-12, t1 - t0), 0.0, 1.0)
        eased = 0.5 - 0.5 * np.cos(np.pi * u)
        result[segment_mask] = v0 + (v1 - v0) * eased
    result[time_axis < key_times[0]] = key_values[0]
    result[time_axis > key_times[-1]] = key_values[-1]
    return result


def _head_trajectory(time_seconds: np.ndarray) -> np.ndarray:
    """观看者头部朝向轨迹 ``(T, 2)`` = [偏航角(偏振角°), 俯仰角°]。

    偏航采用覆盖四个声道扇区的确定性扫描关键帧：左侧词段（一/等于）配合
    向右转头把声像推向 FL/RL 边界，右侧词段（加/三）配合向左转头推向
    FR/RR 边界；俯仰为小幅平滑运动。
    """
    yaw_keys = [
        (0.0, 6.0),
        (0.9, -48.0),
        (1.2, -46.0),
        (2.3, 46.0),
        (2.6, 48.0),
        (3.9, 4.0),
        (4.2, 0.0),
        (5.4, -46.0),
        (5.8, -52.0),
        (6.9, 42.0),
        (7.2, 46.0),
        (8.0, 8.0),
    ]
    yaw = _cosine_keyframe_curve(time_seconds, yaw_keys)
    pitch = 6.0 * np.sin(2.0 * np.pi * time_seconds / 5.0 + 0.6)
    pitch += 1.5 * np.sin(2.0 * np.pi * time_seconds / 2.2 + 1.0)
    return np.stack([yaw, pitch], axis=1).astype(np.float64)


def _segment_specs() -> list[dict[str, Any]]:
    """五个词汇手势的确定性脚本：位置覆盖左/右/高/低，便于形成方位跳变与遮挡。"""
    skin = (226, 180, 142)
    return [
        {
            "seg_id": "S0", "label": "一", "motion": "tap",
            "start_frame": 10, "end_frame": 45,
            "cx0": 34.0, "cx1": 40.0, "cy0": 56.0, "cy1": 56.0, "lift": 7.0,
            "rx": 9.0, "ry": 10.0, "skin": skin,
            "events": [
                {"word": "一", "onset_offset": 0.10, "duration": 0.55,
                 "intensity": 0.82, "f0_hz": 132.0, "phase": 0.3},
            ],
        },
        {
            "seg_id": "S1", "label": "加", "motion": "cross",
            "start_frame": 50, "end_frame": 85,
            "cx0": 124.0, "cx1": 116.0, "cy0": 48.0,
            "amp_x": 4.0, "amp_y": 6.0,
            "rx": 10.0, "ry": 10.0, "skin": skin,
            "events": [
                {"word": "加", "onset_offset": 0.12, "duration": 0.50,
                 "intensity": 0.90, "f0_hz": 150.0, "phase": 1.1},
            ],
        },
        {
            "seg_id": "S2", "label": "二", "motion": "arc",
            "start_frame": 90, "end_frame": 125,
            "cx0": 78.0, "cy0": 36.0, "amp_x": 8.0, "amp_y": 5.0, "phase0": 0.4,
            "rx": 9.0, "ry": 11.0, "skin": skin,
            "events": [
                {"word": "二", "onset_offset": 0.10, "duration": 0.55,
                 "intensity": 0.80, "f0_hz": 118.0, "phase": 2.0},
            ],
        },
        {
            "seg_id": "S3", "label": "等于", "motion": "hold_low",
            "start_frame": 130, "end_frame": 165,
            "cx0": 82.0, "cy0": 100.0, "amp_x": 5.0, "amp_y": 3.0,
            "rx": 11.0, "ry": 12.0, "skin": skin,
            "events": [
                {"word": "等", "onset_offset": 0.08, "duration": 0.30,
                 "intensity": 0.92, "f0_hz": 140.0, "phase": 0.7},
                {"word": "于", "onset_offset": 0.40, "duration": 0.34,
                 "intensity": 0.86, "f0_hz": 128.0, "phase": 1.9},
            ],
        },
        {
            "seg_id": "S4", "label": "三", "motion": "tap_right_low",
            "start_frame": 170, "end_frame": 195,
            "cx0": 126.0, "cy0": 92.0, "amp_x": 4.0, "amp_y": 2.0,
            "rx": 10.0, "ry": 11.0, "skin": skin,
            "events": [
                {"word": "三", "onset_offset": 0.10, "duration": 0.50,
                 "intensity": 0.88, "f0_hz": 165.0, "phase": 2.6},
            ],
        },
    ]


def _render_gesture_frame(frame: np.ndarray, spec: dict[str, Any], u: float) -> np.ndarray:
    """在一帧上绘制手势（手掌 + 拇指 + 手腕），返回该帧手势像素掩码。"""
    mask = np.zeros(frame.shape[:2], dtype=bool)
    cx, cy = _motion_center(spec, u)
    skin = tuple(spec["skin"])
    rx, ry = float(spec["rx"]), float(spec["ry"])

    wrist_top = (cx, cy + ry * 0.45)
    wrist_bottom = (cx + 1.5, cy + ry + 15.0)
    _paint_segment(frame, mask, wrist_top, wrist_bottom, 4.6, skin)
    _paint_ellipse(frame, mask, cx - rx * 0.62, cy + ry * 0.42, 4.2, 6.0, skin)
    _paint_ellipse(frame, mask, cx, cy, rx, ry, skin)
    return mask


def _bbox_from_mask(mask: np.ndarray) -> list[int]:
    ys, xs = np.where(mask)
    if xs.size == 0:
        raise RuntimeError("手势掩码为空，无法生成动作区域真值")
    x_min, x_max = int(xs.min()), int(xs.max())
    y_min, y_max = int(ys.min()), int(ys.max())
    return [x_min, y_min, x_max - x_min + 1, y_max - y_min + 1]


def generate_sample(cfg: Config | None = None, seed: int | None = None) -> SampleBundle:
    """按固定种子生成完整样本；同一 ``(cfg, seed)`` 两次调用结果逐字节一致。"""
    cfg = cfg or Config()
    if seed is None:
        seed = cfg.seed
    if seed != cfg.seed:
        cfg = dataclasses_replace(cfg, seed=seed)

    bg = _build_background(cfg, seed)
    specs = _segment_specs()
    frames: list[np.ndarray] = [bg.copy() for _ in range(cfg.n_frames)]
    segments: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    labels: list[dict[str, Any]] = []

    event_counter = 0
    for spec in specs:
        f0, f1 = int(spec["start_frame"]), int(spec["end_frame"])
        gt_boxes: list[list[int]] = []
        for frame_index in range(cfg.n_frames):
            if f0 <= frame_index < f1:
                u = (frame_index - f0) / max(1, f1 - f0 - 1)
                gesture_mask = _render_gesture_frame(frames[frame_index], spec, u)
                gt_boxes.append(_bbox_from_mask(gesture_mask))

        seg_events: list[dict[str, Any]] = []
        for ev_spec in spec["events"]:
            event_id = f"E{event_counter:02d}"
            event_counter += 1
            event = {
                "event_id": event_id,
                "segment_id": spec["seg_id"],
                "word": ev_spec["word"],
                "label": spec["label"],
                "onset_s": round(f0 / cfg.fps + float(ev_spec["onset_offset"]), 6),
                "duration_s": float(ev_spec["duration"]),
                "intensity": float(ev_spec["intensity"]),
                "f0_hz": float(ev_spec["f0_hz"]),
                "phase": float(ev_spec["phase"]),
            }
            events.append(event)
            seg_events.append(event)

        segments.append({
            "segment_id": spec["seg_id"],
            "label": spec["label"],
            "start_frame": f0,
            "end_frame": f1,
            "gt_boxes": gt_boxes,
            "events": [e["event_id"] for e in seg_events],
        })
        labels.append({
            "label_id": f"L{len(labels):02d}",
            "segment_id": spec["seg_id"],
            "text": spec["label"],
            "start_frame": f0,
            "end_frame": f1,
        })

    frames_array = np.stack(frames, axis=0)
    noise = deterministic_integer_noise(seed ^ NOISE_SALT, cfg.n_frames * cfg.height * cfg.width,
                                       cfg.noise_amplitude).reshape(cfg.n_frames, cfg.height, cfg.width)
    frames_array = np.clip(
        frames_array.astype(np.int16) + noise[:, :, :, None], 0, 255
    ).astype(np.uint8)

    time_seconds = np.arange(cfg.n_frames, dtype=np.float64) / cfg.fps
    head = _head_trajectory(time_seconds)

    subtitle_x = 25 + np.rint(5.0 * np.sin(2.0 * np.pi * time_seconds / 6.5)).astype(np.int64)
    subtitle = np.stack([
        subtitle_x,
        np.full(cfg.n_frames, 97, dtype=np.int64),
        np.full(cfg.n_frames, 110, dtype=np.int64),
        np.full(cfg.n_frames, 18, dtype=np.int64),
    ], axis=1)

    return SampleBundle(
        cfg=cfg, seed=seed, frames=frames_array, head=head, subtitle=subtitle,
        segments=segments, events=events, labels=labels,
    )


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def truth_dict(sample: SampleBundle) -> dict[str, Any]:
    cfg = sample.cfg
    return {
        "format": "signmath-sample/v1",
        "seed": sample.seed,
        "determinism": "counter-based SplitMix64 noise + deterministic trig trajectories",
        "config": {
            "fps": cfg.fps,
            "width": cfg.width,
            "height": cfg.height,
            "n_frames": cfg.n_frames,
            "duration_s": cfg.duration_s,
            "hfov_deg": cfg.hfov_deg,
            "screen_distance_m": cfg.screen_distance_m,
            "audio_sr": cfg.audio_sr,
            "n_channels": cfg.n_channels,
            "channel_names": list(cfg.channel_names),
            "speaker_az_deg": list(cfg.speaker_az_deg),
            "coordinate_convention": (
                "image x right/y down; world X right, Y up, Z toward viewer; "
                "az=atan2(X,-Z) positive right; el=atan2(Y,hypot(X,Z)) positive up; "
                "head yaw positive turns gaze left; head pitch positive looks up"
            ),
        },
        "labels": sample.labels,
        "speech_events": sample.events,
        "segments": sample.segments,
        "head_trajectory_columns": ["yaw_deg", "pitch_deg"],
        "subtitle_rect_columns": ["x", "y", "w", "h"],
        "gt_box_note": "矩形动作区域真值 [x,y,w,h]，仅用于验收，禁止参与声源提取。",
    }


def write_sample(sample: SampleBundle, out_dir: Path | str) -> dict[str, str]:
    """把样本写入目录；返回数据文件 sha256 清单。所有序列化均无时间戳。"""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    np.save(out_dir / "frames.npy", sample.frames, allow_pickle=False)
    np.save(out_dir / "head_trajectory.npy", sample.head, allow_pickle=False)
    np.save(out_dir / "subtitle_rects.npy", sample.subtitle, allow_pickle=False)
    truth = truth_dict(sample)
    with open(out_dir / "truth.json", "w", encoding="utf-8") as handle:
        json.dump(truth, handle, indent=2, sort_keys=True, ensure_ascii=False)
        handle.write("\n")
    hashes = {
        name: sha256_file(out_dir / name)
        for name in ("frames.npy", "head_trajectory.npy", "subtitle_rects.npy", "truth.json")
    }
    manifest = {
        "format": "signmath-sample-manifest/v1",
        "seed": sample.seed,
        "files": hashes,
        "frame_shape": list(sample.frames.shape),
        "frame_dtype": str(sample.frames.dtype),
    }
    with open(out_dir / "manifest.json", "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=2, sort_keys=True, ensure_ascii=False)
        handle.write("\n")
    return hashes


def load_sample(sample_dir: Path | str) -> SampleBundle:
    sample_dir = Path(sample_dir)
    with open(sample_dir / "truth.json", "r", encoding="utf-8") as handle:
        truth = json.load(handle)
    cfg_data = truth["config"]
    cfg = Config(
        seed=int(truth["seed"]),
        fps=int(cfg_data["fps"]),
        width=int(cfg_data["width"]),
        height=int(cfg_data["height"]),
        n_frames=int(cfg_data["n_frames"]),
        audio_sr=int(cfg_data["audio_sr"]),
        n_channels=int(cfg_data["n_channels"]),
        hfov_deg=float(cfg_data["hfov_deg"]),
        screen_distance_m=float(cfg_data["screen_distance_m"]),
    )
    frames = np.load(sample_dir / "frames.npy")
    head = np.load(sample_dir / "head_trajectory.npy")
    subtitle = np.load(sample_dir / "subtitle_rects.npy")
    segments = truth["segments"]
    return SampleBundle(
        cfg=cfg,
        seed=int(truth["seed"]),
        frames=frames,
        head=head,
        subtitle=subtitle,
        segments=segments,
        events=truth["speech_events"],
        labels=truth["labels"],
    )
