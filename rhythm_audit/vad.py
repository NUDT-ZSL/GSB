"""双门限语音活动检测：能量 + 谱平坦度，滑动分位数本底估计与滞后回退。"""

from __future__ import annotations

from typing import Any

import numpy as np


def frame_signal(samples: np.ndarray, sample_rate: int, config: dict[str, Any]) -> dict[str, np.ndarray]:
    """分帧并返回帧级能量(dB)、谱平坦度与每帧起止采样点。"""
    frame_len = int(round(sample_rate * config["frame"]["length_ms"] / 1000.0))
    hop = int(round(sample_rate * config["frame"]["hop_ms"] / 1000.0))
    if frame_len <= 0 or hop <= 0:
        raise ValueError("帧长或帧移计算结果为 0")

    if len(samples) < frame_len:
        padded = np.concatenate([samples, np.zeros(frame_len - len(samples))])
    else:
        padded = samples

    starts = np.arange(0, max(1, len(padded) - frame_len + 1), hop)
    window = np.hanning(frame_len)
    energies = np.empty(len(starts), dtype=np.float64)
    flatness = np.empty(len(starts), dtype=np.float64)

    for index, start in enumerate(starts):
        frame = padded[start : start + frame_len] * window
        energies[index] = max(np.mean(frame**2), 1e-12)
        magnitude = np.abs(np.fft.rfft(frame)) + 1e-12
        geometric_mean = np.exp(np.mean(np.log(magnitude)))
        flatness[index] = float(geometric_mean / np.mean(magnitude))

    energy_db = 10.0 * np.log10(energies)
    ends = np.minimum(starts + frame_len, len(padded))
    return {
        "frame_start": starts,
        "frame_end": ends,
        "energy_db": energy_db,
        "spectral_flatness": flatness,
        "frame_length": frame_len,
        "hop": hop,
    }


def detect_voiced_segments(
    samples: np.ndarray,
    sample_rate: int,
    config: dict[str, Any],
) -> dict[str, Any]:
    """返回发音段/静音段（采样点区间）与判定依据。"""
    frames = frame_signal(samples, sample_rate, config)
    energy_db = frames["energy_db"]
    flatness = frames["spectral_flatness"]
    vad_cfg = config["vad"]

    history = int(vad_cfg["history_frames"])
    min_history = int(vad_cfg["min_history_frames"])
    quantile = float(vad_cfg["noise_quantile"])
    on_gain = float(vad_cfg["energy_on_gain_db"])
    off_gain = float(vad_cfg["energy_off_gain_db"])
    sf_cap = float(vad_cfg["spectral_flatness_cap"])
    sf_margin = float(vad_cfg["spectral_flatness_margin"])
    hangover = int(vad_cfg["hangover_frames"])

    voiced_flags = np.zeros(len(energy_db), dtype=bool)
    threshold_log: list[dict[str, float]] = []
    active = False
    off_counter = 0

    for index in range(len(energy_db)):
        window_start = max(0, index - history + 1)
        window = energy_db[window_start : index + 1]
        if len(window) >= min_history:
            noise_floor = float(np.quantile(window, quantile))
        else:
            noise_floor = float(np.min(window))
        sf_floor = float(np.min(flatness[window_start : index + 1]))

        sf_gate = max(sf_floor + sf_margin, sf_cap)
        on_threshold = noise_floor + on_gain
        off_threshold = noise_floor + off_gain

        if not active:
            if energy_db[index] >= on_threshold and flatness[index] < sf_gate:
                active = True
                off_counter = 0
        else:
            if energy_db[index] < off_threshold:
                off_counter += 1
            else:
                off_counter = 0
            if off_counter >= hangover:
                active = False

        voiced_flags[index] = active
        threshold_log.append(
            {
                "frame": index,
                "noise_floor_db": round(noise_floor, 4),
                "energy_on_db": round(on_threshold, 4),
                "energy_off_db": round(off_threshold, 4),
                "spectral_gate": round(sf_gate, 4),
            }
        )

    raw_segments = _flags_to_segments(voiced_flags, frames, sample_rate, vad_cfg)
    merged_segments = _merge_breath_gaps(raw_segments, sample_rate, vad_cfg, len(samples))
    silence_segments = _complement_silences(merged_segments, len(samples))

    return {
        "voiced_segments": merged_segments,
        "silence_segments": silence_segments,
        "raw_voiced_segments": raw_segments,
        "frame_count": len(energy_db),
        "frame_start": frames["frame_start"],
        "frame_end": frames["frame_end"],
        "energy_db": energy_db,
        "spectral_flatness": flatness,
        "voiced_flags": voiced_flags,
        "threshold_log": threshold_log,
    }


def _flags_to_segments(
    flags: np.ndarray,
    frames: dict[str, np.ndarray],
    sample_rate: int,
    vad_cfg: dict[str, Any],
) -> list[dict[str, int]]:
    segments: list[dict[str, int]] = []
    starts = frames["frame_start"]
    ends = frames["frame_end"]
    index = 0
    total = len(flags)
    while index < total:
        if not flags[index]:
            index += 1
            continue
        begin = index
        while index < total and flags[index]:
            index += 1
        finish = index - 1
        segments.append(
            {
                "start_sample": int(starts[begin]),
                "end_sample": int(ends[finish]),
                "start_frame": int(begin),
                "end_frame": int(finish),
            }
        )
    return segments


def _merge_breath_gaps(
    segments: list[dict[str, int]],
    sample_rate: int,
    vad_cfg: dict[str, Any],
    total_samples: int,
) -> list[dict[str, int]]:
    """合并短于气口阈值的静音缺口，避免发音段被气口拆断。"""
    if not segments:
        return []
    max_gap = int(round(sample_rate * float(vad_cfg["breath_max_ms"]) / 1000.0))
    merged = [dict(segments[0])]
    for segment in segments[1:]:
        gap = segment["start_sample"] - merged[-1]["end_sample"]
        if 0 <= gap <= max_gap:
            merged[-1]["end_sample"] = min(segment["end_sample"], total_samples)
            merged[-1]["end_frame"] = segment["end_frame"]
            merged[-1]["merged_breath_gap_samples"] = merged[-1].get("merged_breath_gap_samples", 0) + gap
        else:
            merged.append(dict(segment))
    for segment in merged:
        segment["start_sample"] = max(0, segment["start_sample"])
        segment["end_sample"] = min(total_samples, segment["end_sample"])
    return merged


def _complement_silences(
    voiced: list[dict[str, int]], total_samples: int
) -> list[dict[str, int]]:
    silences: list[dict[str, int]] = []
    cursor = 0
    for segment in voiced:
        if segment["start_sample"] > cursor:
            silences.append({"start_sample": cursor, "end_sample": segment["start_sample"]})
        cursor = segment["end_sample"]
    if cursor < total_samples:
        silences.append({"start_sample": cursor, "end_sample": total_samples})
    return silences

