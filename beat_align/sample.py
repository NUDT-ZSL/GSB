"""固定种子的动作-节拍样本生成器。

样本中埋入的真值有两套等价表述：

* 埋入（表演）参数 ``embedded_shift / embedded_scale``：
  ``t_observed = embedded_shift + embedded_scale * t_ideal``；
* 对齐（校正）参数 ``true_shift / true_scale``：
  ``t_aligned = true_shift + true_scale * t_observed``，
  且 ``t_aligned = t_ideal`` 时 ``true_scale = 1/embedded_scale``、
  ``true_shift = -embedded_shift/embedded_scale``。

对齐内核求解的是校正参数，真值清单同时保留两套表述便于核对。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import AlignConfig


@dataclass(frozen=True)
class SegmentSpec:
    segment_id: int
    n_frames: int
    base_duration: float
    start_time: float
    end_time: float
    embedded_shift: float
    embedded_scale: float
    true_shift: float
    true_scale: float


@dataclass
class Sample:
    config: AlignConfig
    segments: list[SegmentSpec]
    # 节拍：(时间秒, 强度)
    beats: np.ndarray  # shape (n_beats, 2)，列：time, intensity
    # 关键帧 (片段编号, 帧序, 关节编号, 关节坐标 xyz, 时间秒, 模板偏移秒)
    keyframes: list[dict]
    # 去重后的帧时间线（同一 (segment, frame) 的关节共享时间）
    frames: np.ndarray  # 列：segment_id, frame_idx, template_time, observed_time
    beat_generation: dict

    @property
    def beat_times(self) -> np.ndarray:
        return self.beats[:, 0]

    @property
    def beat_intensities(self) -> np.ndarray:
        return self.beats[:, 1]

    @property
    def n_frames_total(self) -> int:
        return int(self.frames.shape[0])


def generate_sample(config: AlignConfig) -> Sample:
    """按固定种子生成节拍点表与带埋入真值的骨骼关键帧时间线。"""
    rng = np.random.default_rng(config.seed)

    # 1) 片段清单：帧数、基础时长、埋入时移与缩放
    n_frames_seq = rng.integers(
        config.frames_per_segment_range[0],
        config.frames_per_segment_range[1] + 1,
        size=config.n_segments,
    )
    base_durations = rng.uniform(
        *config.base_duration_range, size=config.n_segments
    )
    embedded_shifts = rng.uniform(
        *config.embedded_shift_range, size=config.n_segments
    )
    embedded_scales = rng.uniform(
        *config.embedded_scale_range, size=config.n_segments
    )

    segments: list[SegmentSpec] = []
    cursor = config.beat_spacing
    frame_rows: list[tuple[int, int, float, float]] = []
    keyframes: list[dict] = []

    for sid, n_frames in enumerate(n_frames_seq):
        duration = float(base_durations[sid])
        start, end = cursor, cursor + duration
        e_shift = float(embedded_shifts[sid])
        e_scale = float(embedded_scales[sid])
        true_scale = 1.0 / e_scale
        true_shift = -e_shift * true_scale

        spec = SegmentSpec(
            segment_id=sid,
            n_frames=int(n_frames),
            base_duration=duration,
            start_time=start,
            end_time=end,
            embedded_shift=e_shift,
            embedded_scale=e_scale,
            true_shift=true_shift,
            true_scale=true_scale,
        )
        segments.append(spec)

        # 片段内模板偏移：包含首尾的均匀帧时间（理想时间 = start + offset）
        offsets = (
            np.linspace(0.0, duration, int(n_frames))
            if int(n_frames) > 1
            else np.array([0.0])
        )
        for frame_idx, offset in enumerate(offsets):
            ideal_time = start + float(offset)
            observed_time = e_shift + e_scale * ideal_time
            frame_rows.append((sid, frame_idx, ideal_time, observed_time))
            for joint_id in range(config.n_joints):
                coord = rng.normal(size=3)
                keyframes.append(
                    {
                        "segment_id": sid,
                        "frame_idx": int(frame_idx),
                        "joint_id": joint_id,
                        "joint_xyz": [float(v) for v in coord],
                        "template_time": float(ideal_time),
                        "observed_time": float(observed_time),
                    }
                )
        cursor = end + config.segment_gap

    frames = np.asarray(frame_rows, dtype=np.float64)

    # 2) 带强度节拍点表：强拍锚定理想帧时间并加入演奏抖动，弱拍位于网格间隙
    ideal_times = frames[:, 2].copy()
    strong_jitter = rng.normal(
        0.0, config.strong_beat_jitter_std, size=ideal_times.size
    )
    strong_times = ideal_times + strong_jitter
    strong_intensities = rng.uniform(
        *config.strong_intensity_range, size=strong_times.size
    )

    # 弱拍只放在相邻强拍的中点附近，保证强拍两侧保留安全吸引域，
    # 避免梯度更新把关键帧推过邻近弱拍而选错最近节拍。
    strong_sorted = np.sort(ideal_times)
    midpoints = 0.5 * (strong_sorted[:-1] + strong_sorted[1:])
    head = np.array(
        [strong_sorted[0] - config.beat_spacing]
    )
    tail = np.array(
        [strong_sorted[-1] + config.beat_spacing]
    )
    grid = np.concatenate([head, midpoints, tail])
    weak_rows: list[tuple[float, float]] = []
    for grid_time in grid:
        if np.any(np.abs(grid_time - strong_sorted) < 1e-9):
            continue
        jitter = rng.normal(0.0, config.beat_jitter_std)
        weak_time = float(grid_time + jitter)
        roll = rng.random()
        if roll < config.zero_intensity_ratio:
            intensity = 0.0  # 强度为零的节拍保留在表中但不参与选择
        else:
            intensity = float(rng.uniform(*config.weak_intensity_range))
        weak_rows.append((weak_time, intensity))

    beat_rows = [
        (float(t), float(i))
        for t, i in zip(strong_times, strong_intensities)
    ]
    existing_times = np.sort(strong_times)
    kept_weak: list[tuple[float, float]] = []
    dropped_near_duplicate = 0
    for weak_time, intensity in weak_rows:
        if np.min(np.abs(existing_times - weak_time)) < (
            config.min_beat_separation
        ):
            dropped_near_duplicate += 1
            continue
        kept_weak.append((weak_time, intensity))
        existing_times = np.sort(
            np.concatenate([existing_times, [weak_time]])
        )
    beat_rows.extend(kept_weak)
    beats = np.asarray(beat_rows, dtype=np.float64)
    order = np.argsort(beats[:, 0], kind="stable")
    beats = beats[order]

    beat_generation = {
        "strong_beat_count": int(strong_times.size),
        "zero_intensity_beat_count": int(np.sum(beats[:, 1] == 0.0)),
        "grid_spacing": config.beat_spacing,
        "jitter_std": config.beat_jitter_std,
        "strong_beats_at_ideal_frame_times": True,
        "strong_beat_jitter_std": config.strong_beat_jitter_std,
        "min_beat_separation": config.min_beat_separation,
        "dropped_near_duplicate_weak_beats": dropped_near_duplicate,
    }

    return Sample(
        config=config,
        segments=segments,
        beats=beats,
        keyframes=keyframes,
        frames=frames,
        beat_generation=beat_generation,
    )


def embedded_truth_table(sample: Sample) -> list[dict]:
    """返回逐片段埋入真值与等价校正真值。"""
    return [
        {
            "segment_id": spec.segment_id,
            "embedded_shift": spec.embedded_shift,
            "embedded_scale": spec.embedded_scale,
            "true_shift": spec.true_shift,
            "true_scale": spec.true_scale,
        }
        for spec in sample.segments
    ]
