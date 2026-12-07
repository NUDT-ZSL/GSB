"""Frame-level feature extraction and adaptive dual-threshold segmentation.

Pipeline
--------
1. Fixed-length overlapping framing; per-frame short-time energy and ZCR.
2. Trailing sliding-history quantile estimates the local background noise
   floor in dB; two adaptive thresholds (onset high / release low) implement
   hysteresis.
3. Active frame runs are filtered for click-length runs and short gaps
   (``short_pause_bridge_frames`` or fewer inactive frames) are bridged so
   intra-segment pauses keep one segment.  Longer gaps remain separated, so
   long pauses necessarily produce two segments.
4. Coarse frame runs are refined to sample-accurate edges with a fine block
   RMS envelope crossed against the local noise floor.

The returned segment sequence is monotonic and non-overlapping.
"""

from __future__ import annotations

from dataclasses import asdict

import numpy as np

from .config import DEFAULT_CONFIG, PipelineConfig, VADConfig
from .dsp import (
    block_rms_envelope,
    segment_local_snr_db,
    frame_energy,
    frame_signal,
    frame_zcr,
    log_energy_db,
    spectral_flatness,
    sliding_quantile_floor,
)


def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    runs: list[tuple[int, int]] = []
    start: int | None = None
    for i, flag in enumerate(mask):
        if flag and start is None:
            start = i
        elif not flag and start is not None:
            runs.append((start, i - 1))
            start = None
    if start is not None:
        runs.append((start, len(mask) - 1))
    return runs


def _bridge_runs(
    runs: list[tuple[int, int]], max_gap_frames: int
) -> list[tuple[int, int]]:
    if not runs:
        return []
    merged = [list(runs[0])]
    for run_start, run_end in runs[1:]:
        prev = merged[-1]
        inactive_gap = run_start - prev[1] - 1
        if inactive_gap <= max_gap_frames:
            prev[1] = run_end
        else:
            merged.append([run_start, run_end])
    return [(int(a), int(b)) for a, b in merged]


def _refine_edges(
    x: np.ndarray,
    fa: int,
    fb: int,
    frame_len: int,
    frame_shift: int,
    floor_db: np.ndarray,
    cfg: VADConfig,
) -> tuple[int, int, float]:
    """Refine a coarse frame run to sample boundaries via fine RMS blocks."""
    n_samples = x.shape[0]
    search_lo = max(0, fa * frame_shift - frame_len)
    search_hi = min(n_samples, (fb + 1) * frame_shift + frame_len)
    region = x[search_lo:search_hi]
    block = cfg.refine_block_samples
    rms, starts = block_rms_envelope(region, block)

    f_lo = max(0, fa - 5)
    f_hi = min(floor_db.shape[0], fb + 6)
    floor_power = np.power(10.0, floor_db[f_lo:f_hi] / 10.0)
    noise_rms = float(np.median(np.sqrt(floor_power / frame_len)))
    threshold = max(noise_rms * cfg.refine_threshold_ratio, 1e-4)

    hot = np.where(rms >= threshold)[0]
    if hot.size == 0:
        start_sample = fa * frame_shift
        end_sample = min(n_samples, (fb + 1) * frame_shift)
        return int(start_sample), int(end_sample), threshold

    first = int(hot[0])
    last = int(hot[-1])
    start_sample = search_lo + int(starts[first])
    last_start = int(starts[last])
    last_len = min(block, region.shape[0] - last_start)
    end_sample = search_lo + last_start + last_len
    start_sample = max(0, min(start_sample, n_samples - 1))
    end_sample = max(start_sample + 1, min(end_sample, n_samples))
    return int(start_sample), int(end_sample), threshold


def compute_frame_features(
    x: np.ndarray, cfg: VADConfig
) -> dict[str, np.ndarray]:
    frames = frame_signal(x, cfg.frame_len, cfg.frame_shift)
    energy = frame_energy(frames)
    zcr = frame_zcr(frames)
    log_energy = log_energy_db(energy)
    floor_db = sliding_quantile_floor(
        log_energy,
        cfg.quantile_window_frames,
        cfg.noise_quantile,
        cfg.quantile_warmup_frames,
    )
    flatness = spectral_flatness(frames)
    return {
        "frames": frames,
        "energy": energy,
        "zcr": zcr,
        "log_energy_db": log_energy,
        "floor_db": floor_db,
        "flatness": flatness,
    }


def segment_speech(
    x: np.ndarray, config: PipelineConfig = DEFAULT_CONFIG
) -> tuple[list[dict], dict]:
    """Run the full adaptive VAD and return ``(segments, diagnostics)``."""
    cfg = config.vad
    x = np.asarray(x, dtype=np.float64)
    n_samples = int(x.shape[0])
    features = compute_frame_features(x, cfg)
    energy = features["energy"]
    zcr = features["zcr"]
    log_energy = features["log_energy_db"]
    floor_db = features["floor_db"]
    flatness = features["flatness"]
    n_frames = log_energy.shape[0]

    high_threshold = floor_db + cfg.threshold_high_db
    low_threshold = floor_db + cfg.threshold_low_db

    active = np.zeros(n_frames, dtype=bool)
    state = False
    for i in range(n_frames):
        if not state:
            if log_energy[i] >= high_threshold[i]:
                state = True
        else:
            if log_energy[i] < low_threshold[i]:
                state = False
        active[i] = state

    raw_runs = _runs(active)
    kept_runs: list[tuple[int, int]] = []
    dropped_click_runs = 0
    for run_start, run_end in raw_runs:
        length = run_end - run_start + 1
        mean_zcr = float(np.mean(zcr[run_start : run_end + 1]))
        if length < cfg.min_active_frames and mean_zcr > cfg.zcr_noise_max:
            dropped_click_runs += 1
            continue
        kept_runs.append((run_start, run_end))

    bridged_runs = _bridge_runs(kept_runs, cfg.short_pause_bridge_frames)

    segments: list[dict] = []
    for fa, fb in bridged_runs:
        start_sample, end_sample, refine_thr = _refine_edges(
            x, fa, fb, cfg.frame_len, cfg.frame_shift, floor_db, cfg
        )
        snr_db = segment_local_snr_db(energy, fa, fb, noise_quantile=0.2)
        seg_flat = float(np.mean(flatness[fa : fb + 1])) if flatness.size else 0.0
        segments.append(
            {
                "start_sample": start_sample,
                "end_sample": end_sample,
                "frame_start": int(fa),
                "frame_end": int(fb),
                "n_frames": int(fb - fa + 1),
                "mean_energy_db": float(np.mean(log_energy[fa : fb + 1])),
                "mean_zcr": float(np.mean(zcr[fa : fb + 1])),
                "noise_floor_db": float(np.median(floor_db[fa : fb + 1])),
                "refine_threshold_rms": refine_thr,
                "snr_db": round(snr_db, 4),
                "flatness": round(seg_flat, 4),
            }
        )

    # Enforce monotonic, non-overlapping sample ranges after refinement.
    overlap_clamps = 0
    for idx, seg in enumerate(segments):
        seg["start_ms"] = round(seg["start_sample"] * 1000.0 / config.sample_rate, 3)
        seg["end_ms"] = round(seg["end_sample"] * 1000.0 / config.sample_rate, 3)
        seg["duration_ms"] = round(
            (seg["end_sample"] - seg["start_sample"]) * 1000.0
            / config.sample_rate,
            3,
        )
        if idx > 0 and seg["start_sample"] < segments[idx - 1]["end_sample"]:
            seg["start_sample"] = segments[idx - 1]["end_sample"]
            seg["start_ms"] = round(
                seg["start_sample"] * 1000.0 / config.sample_rate, 3
            )
            seg["duration_ms"] = round(
                (seg["end_sample"] - seg["start_sample"]) * 1000.0
                / config.sample_rate,
                3,
            )
            overlap_clamps += 1
        if seg["end_sample"] <= seg["start_sample"]:
            seg["end_sample"] = min(
                n_samples, seg["start_sample"] + cfg.frame_shift
            )
            seg["end_ms"] = round(
                seg["end_sample"] * 1000.0 / config.sample_rate, 3
            )

    for seg_id, seg in enumerate(segments, start=1):
        seg["seg_id"] = seg_id

    diagnostics = {
        "n_frames": int(n_frames),
        "n_raw_runs": len(raw_runs),
        "n_kept_runs": len(kept_runs),
        "n_segments": len(segments),
        "dropped_click_runs": dropped_click_runs,
        "overlap_clamps": overlap_clamps,
        "vad_config": asdict(cfg),
    }
    return segments, diagnostics
