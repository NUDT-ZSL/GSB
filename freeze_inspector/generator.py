"""固定种子的井筒/换热演示帧序列生成器。

所有随机性均来自基于显式 seed 的 numpy 随机数生成器，同一配置重复运行
得到的帧数据、时间戳与真值标注逐元素一致，不依赖外部素材或网络。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import SequenceConfig


@dataclass(frozen=True)
class GeneratedSequence:
    frames: np.ndarray  # shape (N, H, W), dtype uint8
    frame_ids: list[int]
    timestamps_ms: list[int]
    truth_intervals: list[dict]
    static_frames: list[int]


def _base_frame(
    frame_id: int,
    scene: str,
    height: int,
    width: int,
    stationary: bool,
) -> np.ndarray:
    """生成无噪声的确定性基础画面（float，便于后续叠加噪声）。"""
    rows = np.arange(height, dtype=np.float64).reshape(height, 1)
    cols = np.arange(width, dtype=np.float64).reshape(1, width)
    if scene == "borehole":
        phase = 0.0 if stationary else frame_id * 0.31
        flow = 18.0 * np.sin(cols / 7.5 + phase) + 8.0 * np.cos(
            (rows + cols) / 11.0 + frame_id * 0.17
        )
        base = 96.0 + 1.15 * rows + 0.55 * cols + flow
    elif scene == "heatexchanger":
        phase = 0.0 if stationary else frame_id * 0.23
        pulse = 20.0 * np.sin(rows / 6.0 + phase) + 10.0 * np.cos(
            cols / 9.0 - frame_id * 0.13
        )
        base = 110.0 + 0.7 * rows + 0.9 * cols + pulse
    else:
        raise ValueError(f"未知场景: {scene}")
    return base


def _build_truth(cfg: SequenceConfig) -> list[dict]:
    """根据注入配置生成区间真值，gap_link 在间断处拆成两个区间。"""
    truth: list[dict] = []
    for anchor, length, kind in cfg.freeze_segments:
        end = anchor + length - 1
        if kind == "gap_link" and anchor <= cfg.gap_after_frame < end:
            left_end = cfg.gap_after_frame
            right_start = cfg.gap_after_frame + 1
            truth.append(
                {
                    "start_frame": anchor,
                    "end_frame": left_end,
                    "duration_frames": left_end - anchor + 1,
                    "cause": "transmission_freeze",
                    "source": "injected_gap_link",
                }
            )
            truth.append(
                {
                    "start_frame": right_start,
                    "end_frame": end,
                    "duration_frames": end - right_start + 1,
                    "cause": "transmission_freeze",
                    "source": "injected_gap_link",
                }
            )
        elif kind == "link":
            truth.append(
                {
                    "start_frame": anchor,
                    "end_frame": end,
                    "duration_frames": length,
                    "cause": "transmission_freeze",
                    "source": "injected_link",
                }
            )
        else:
            raise ValueError(f"未知冻结类型: {kind}")
    for start, length in cfg.static_segments:
        truth.append(
            {
                "start_frame": start,
                "end_frame": start + length - 1,
                "duration_frames": length,
                "cause": "true_static",
                "source": "injected_static",
            }
        )
    truth.sort(key=lambda item: (item["start_frame"], item["end_frame"]))
    return truth


def generate_sequence(cfg: SequenceConfig) -> GeneratedSequence:
    """按配置生成演示序列、解码时间戳与真值标注。"""
    _validate_config(cfg)
    rng = np.random.default_rng(cfg.seed)
    height, width = cfg.frame_height, cfg.frame_width
    frames = np.empty((cfg.frame_count, height, width), dtype=np.uint8)

    freeze_map: dict[int, int] = {}
    for anchor, length, _kind in cfg.freeze_segments:
        for offset in range(length):
            freeze_map[anchor + offset] = anchor

    static_set = {
        frame_id
        for start, length in cfg.static_segments
        for frame_id in range(start, start + length)
    }

    anchor_frames: dict[int, np.ndarray] = {}
    for frame_id in range(cfg.frame_count):
        if frame_id in freeze_map:
            anchor = freeze_map[frame_id]
            if anchor not in anchor_frames:
                # 锚帧正常叠加一次轻噪声，形成该冻结段的“被重复帧”。
                anchor_noise = rng.integers(
                    -cfg.noise_amplitude,
                    cfg.noise_amplitude + 1,
                    size=(height, width),
                    dtype=np.int16,
                )
                anchor_base = _base_frame(
                    anchor, cfg.scene, height, width, stationary=False
                )
                anchor_frames[anchor] = np.clip(
                    np.rint(anchor_base).astype(np.int16) + anchor_noise,
                    0,
                    255,
                ).astype(np.uint8)
            else:
                # 重复帧不产生新噪声，但仍按固定顺序消费随机流，
                # 保证后续普通帧与真值在同一参数下完全可重放。
                rng.integers(
                    -cfg.noise_amplitude,
                    cfg.noise_amplitude + 1,
                    size=(height, width),
                    dtype=np.int16,
                )
            # 链路冻结即编码器原样重复同一帧：逐像素完全一致。
            frames[frame_id] = anchor_frames[anchor]
            continue

        noise = rng.integers(
            -cfg.noise_amplitude,
            cfg.noise_amplitude + 1,
            size=(height, width),
            dtype=np.int16,
        )
        frame = _base_frame(
            frame_id,
            cfg.scene,
            height,
            width,
            stationary=frame_id in static_set,
        )
        frames[frame_id] = np.clip(
            np.rint(frame).astype(np.int16) + noise, 0, 255
        ).astype(np.uint8)

    truth = _build_truth(cfg)
    return GeneratedSequence(
        frames=frames,
        frame_ids=cfg.frame_ids(),
        timestamps_ms=cfg.timestamps_ms(),
        truth_intervals=truth,
        static_frames=sorted(static_set),
    )


def _validate_config(cfg: SequenceConfig) -> None:
    ranges: list[tuple[int, int, str]] = []
    for anchor, length, kind in cfg.freeze_segments:
        if kind not in ("link", "gap_link"):
            raise ValueError(f"未知冻结类型: {kind}")
        if anchor < 0 or length < 1 or anchor + length > cfg.frame_count:
            raise ValueError(f"冻结区间越界: anchor={anchor}, length={length}")
        ranges.append((anchor, anchor + length - 1, f"freeze:{kind}"))
    for start, length in cfg.static_segments:
        if start < 0 or length < 1 or start + length > cfg.frame_count:
            raise ValueError(f"静止区间越界: start={start}, length={length}")
        ranges.append((start, start + length - 1, "static"))
    ranges.sort()
    for (left_start, left_end, left_kind), (
        right_start,
        right_end,
        right_kind,
    ) in zip(ranges, ranges[1:]):
        if right_start <= left_end:
            raise ValueError(
                f"注入区间重叠: {left_kind}[{left_start},{left_end}] 与 "
                f"{right_kind}[{right_start},{right_end}]"
            )


def generate_replacement_segment(
    cfg: SequenceConfig, start_frame: int, end_frame: int, replacement_seed: int
) -> np.ndarray:
    """模拟视频段被替换后重新解码：用独立固定种子生成新的画面段。

    返回 shape 为 (end-start+1, H, W) 的 uint8 数组，时间戳与帧号不变。
    """
    if not 0 <= start_frame <= end_frame < cfg.frame_count:
        raise ValueError("替换区间帧号越界")
    rng = np.random.default_rng(replacement_seed)
    height, width = cfg.frame_height, cfg.frame_width
    length = end_frame - start_frame + 1
    segment = np.empty((length, height, width), dtype=np.uint8)
    for index, frame_id in enumerate(range(start_frame, end_frame + 1)):
        base = _base_frame(frame_id, cfg.scene, height, width, stationary=False)
        noise = rng.integers(
            -cfg.noise_amplitude,
            cfg.noise_amplitude + 1,
            size=(height, width),
            dtype=np.int16,
        )
        # 替换段改用换热流程的确定性调制，保证与原始画面可区分。
        modulation = 12.0 * np.sin(
            (np.arange(height).reshape(height, 1) + index) / 5.0
        )
        segment[index] = np.clip(
            np.rint(base + modulation).astype(np.int16) + noise, 0, 255
        ).astype(np.uint8)
    return segment
