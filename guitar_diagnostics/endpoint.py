"""Causal dual-threshold endpoint detection with hysteresis and gap merging."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np


@dataclass(frozen=True)
class EndpointConfig:
    frame_length: int = 400
    hop_length: int = 160
    noise_history_frames: int = 30
    noise_percentile: float = 20.0
    energy_high_factor: float = 6.0
    energy_low_factor: float = 2.35
    zcr_upper: float = 0.90
    onset_frames: int = 2
    release_frames: int = 2
    min_silence_samples: int = 1120
    min_segment_samples: int = 1600
    max_silence_ratio: float = 0.55


@dataclass
class EndpointResult:
    status: str
    valid_segments: list[dict[str, int]] = field(default_factory=list)
    gaps: list[dict[str, int]] = field(default_factory=list)
    issues: list[dict[str, Any]] = field(default_factory=list)
    total_samples: int = 0
    silent_samples: int = 0
    silence_ratio: float = 0.0
    noise_floor: dict[str, float] = field(default_factory=dict)
    config: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "valid_segments": list(self.valid_segments),
            "gaps": list(self.gaps),
            "issues": list(self.issues),
            "total_samples": self.total_samples,
            "silent_samples": self.silent_samples,
            "silence_ratio": round(float(self.silence_ratio), 6),
            "noise_floor": dict(self.noise_floor),
            "config": dict(self.config),
        }


def detect_endpoints(
    samples: np.ndarray,
    sample_rate: int,
    config: EndpointConfig | None = None,
) -> EndpointResult:
    config = config or EndpointConfig()
    samples = np.asarray(samples)
    n_samples = int(samples.size)
    base = EndpointResult(
        status="ok",
        total_samples=n_samples,
        config=asdict(config),
    )
    if n_samples == 0:
        base.status = "error"
        base.issues.append(
            {
                "code": "EMPTY_AUDIO",
                "location": "samples[0:0]",
                "message": "录音为空，无法进行端点检测",
            }
        )
        return base
    if n_samples < config.frame_length:
        base.status = "error"
        base.issues.append(
            {
                "code": "AUDIO_TOO_SHORT",
                "location": f"samples[0:{n_samples}]",
                "message": (
                    f"录音仅 {n_samples} 点，短于分析帧 "
                    f"{config.frame_length} 点"
                ),
            }
        )
        return base

    float_samples = samples.astype(np.float64) / 32768.0
    frame_count = 1 + (n_samples - config.frame_length) // config.hop_length
    energies = np.empty(frame_count, dtype=np.float64)
    zcr = np.empty(frame_count, dtype=np.float64)
    for frame_index in range(frame_count):
        start = frame_index * config.hop_length
        frame = float_samples[start : start + config.frame_length]
        energies[frame_index] = float(np.mean(frame * frame))
        zcr[frame_index] = float(np.mean(np.abs(np.diff(np.signbit(frame))))
        )

    noise_floors = np.empty(frame_count, dtype=np.float64)
    quiet_history: list[float] = []
    global_floor = max(1e-10, float(np.percentile(energies, 10.0)))
    for frame_index, energy in enumerate(energies):
        if quiet_history:
            floor = max(
                float(
                    np.percentile(
                        quiet_history[-config.noise_history_frames :],
                        config.noise_percentile,
                    )
                ),
                global_floor * 0.35,
                1e-9,
            )
        else:
            floor = max(energy, global_floor, 1e-9)
        noise_floors[frame_index] = floor
        # Update the causal history only with quiet candidates.  A long
        # utterance must not raise its own floor and truncate a later phone.
        if energy <= max(
            floor * config.energy_low_factor,
            global_floor * 1.2,
        ):
            quiet_history.append(float(energy))

    high_thresholds = noise_floors * config.energy_high_factor
    low_thresholds = noise_floors * config.energy_low_factor
    raw_active = (energies > high_thresholds) & (zcr <= config.zcr_upper)
    hysteresis_active = np.zeros(frame_count, dtype=bool)
    onset_run = 0
    release_run = 0
    active = False
    for frame_index in range(frame_count):
        if not active:
            if raw_active[frame_index]:
                onset_run += 1
            else:
                onset_run = 0
            if onset_run >= config.onset_frames:
                active = True
                release_run = 0
                for back in range(onset_run):
                    hysteresis_active[max(0, frame_index - back)] = True
        else:
            continued = (
                energies[frame_index] > low_thresholds[frame_index]
                and zcr[frame_index] <= config.zcr_upper
            )
            if continued:
                hysteresis_active[frame_index] = True
                release_run = 0
            else:
                release_run += 1
                if release_run < config.release_frames:
                    hysteresis_active[frame_index] = True
                else:
                    active = False
                    onset_run = 0
                    release_run = 0

    raw_regions = _boolean_regions(hysteresis_active)
    regions: list[tuple[int, int]] = []
    for start_frame, end_frame in raw_regions:
        active_indices = np.flatnonzero(raw_active[start_frame:end_frame])
        if active_indices.size:
            first_active = start_frame + int(active_indices[0])
            last_active = start_frame + int(active_indices[-1])
            search_start = first_active * config.hop_length
            search_end = min(
                n_samples,
                (last_active + 1) * config.hop_length + config.frame_length,
            )
            floor = noise_floors[first_active]
            start_sample, end_sample = _refine_spoken_samples(
                float_samples,
                search_start,
                search_end,
                floor * config.energy_high_factor,
                config.zcr_upper,
            )
        else:
            start_sample = start_frame * config.hop_length
            end_sample = min(
                n_samples,
                (end_frame - 1) * config.hop_length + config.frame_length,
            )
        end_sample = min(
            n_samples,
            max(end_sample, start_sample + 1),
        )
        if regions and start_sample - regions[-1][1] <= config.min_silence_samples:
            regions[-1] = (regions[-1][0], end_sample)
        else:
            regions.append((start_sample, end_sample))

    valid_segments: list[dict[str, int]] = []
    short_segments: list[dict[str, int]] = []
    for start_sample, end_sample in regions:
        length = end_sample - start_sample
        if length < config.min_segment_samples:
            short_segments.append(
                {
                    "start_sample": int(start_sample),
                    "end_sample": int(end_sample),
                    "duration_samples": int(length),
                }
            )
        else:
            valid_segments.append(
                {
                    "start_sample": int(start_sample),
                    "end_sample": int(end_sample),
                    "duration_samples": int(length),
                }
            )
    gaps: list[dict[str, int]] = []
    for left, right in zip(valid_segments, valid_segments[1:]):
        gap_length = int(right["start_sample"] - left["end_sample"])
        gaps.append(
            {
                "start_sample": int(left["end_sample"]),
                "end_sample": int(right["start_sample"]),
                "duration_samples": int(gap_length),
            }
        )
    covered = sum(segment["duration_samples"] for segment in valid_segments)
    base.valid_segments = valid_segments
    base.gaps = gaps
    base.silent_samples = n_samples - covered
    base.silence_ratio = base.silent_samples / n_samples
    base.noise_floor = {
        "initial": round(float(noise_floors[0]), 10),
        "median": round(float(np.median(noise_floors)), 10),
        "max": round(float(np.max(noise_floors)), 10),
        "percentile": config.noise_percentile,
    }

    for short in short_segments:
        base.issues.append(
            {
                "code": "SHORT_SEGMENT",
                "location": (
                    f"samples[{short['start_sample']}:{short['end_sample']}]"
                ),
                "message": (
                    f"有效段仅 {short['duration_samples']} 点，短于最小时长 "
                    f"{config.min_segment_samples} 点"
                ),
                "start_sample": short["start_sample"],
                "end_sample": short["end_sample"],
            }
        )
    if not valid_segments:
        base.status = "error"
        base.issues.append(
            {
                "code": "NO_VALID_SEGMENT",
                "location": f"samples[0:{n_samples}]",
                "message": "未检出达到最小时长的有效发声段",
            }
        )
        return base
    if base.silence_ratio > config.max_silence_ratio:
        base.status = "error"
        base.issues.append(
            {
                "code": "EXCESSIVE_SILENCE",
                "location": f"samples[0:{n_samples}]",
                "message": (
                    f"静音占比 {base.silence_ratio:.3f} 超过阈值 "
                    f"{config.max_silence_ratio:.3f}"
                ),
            }
        )
        return base
    if short_segments:
        base.status = "ok_with_warnings"
    return base


def _refine_spoken_samples(
    samples: np.ndarray,
    search_start: int,
    search_end: int,
    energy_threshold: float,
    zcr_upper: float,
) -> tuple[int, int]:
    """Trim at 5 ms granularity inside a frame-level active region."""

    window = 80
    step = 20
    if search_end - search_start < window:
        return search_start, search_end
    starts = np.arange(search_start, search_end - window + 1, step)
    energies = np.empty(starts.size, dtype=np.float64)
    crossings = np.empty(starts.size, dtype=np.float64)
    for index, start in enumerate(starts):
        local = samples[start : start + window]
        energies[index] = float(np.mean(local * local))
        crossings[index] = float(
            np.mean((local[:-1] >= 0.0) != (local[1:] >= 0.0))
        )
    active = (energies > energy_threshold) & (crossings <= zcr_upper)
    indices = np.flatnonzero(active)
    if indices.size == 0:
        return search_start, search_end
    # Require two adjacent 5 ms windows for onset and release stability.
    onset = int(indices[0])
    if onset + 1 < active.size and active[onset] and active[onset + 1]:
        onset_sample = int(starts[onset])
    else:
        onset_sample = int(starts[onset])
    release = int(indices[-1])
    end_sample = int(starts[release] + window)
    return max(search_start, onset_sample), min(search_end, end_sample)


def _boolean_regions(mask: np.ndarray) -> list[tuple[int, int]]:
    if mask.size == 0:
        return []
    padded = np.concatenate(([False], mask.astype(bool), [False]))
    changes = np.flatnonzero(padded[1:] != padded[:-1])
    return [
        (int(changes[index]), int(changes[index + 1]))
        for index in range(0, len(changes), 2)
    ]

