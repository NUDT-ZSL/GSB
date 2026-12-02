"""Source-aware seam metrology.

For each seam the delivered panorama is compared with the canonical source
frame on each side.  This recovers the placement shift of the left and right
contributions separately; their difference is the physical seam displacement.
The same aligned comparison isolates brightness added by stitching from real
texture differences in the source frames.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from .imageops import highfreq_energy, shift_y
from .validation import Dataset


def _ncc_score(base: np.ndarray, moving: np.ndarray, d: int) -> float:
    """NCC of ``base[y]`` against ``moving[y + d]``."""
    h = base.shape[0]
    if d >= 0:
        if h <= d:
            return -1.0
        a = base[: h - d, :]
        b = moving[d:h, :]
    else:
        if h <= -d:
            return -1.0
        a = base[-d:h, :]
        b = moving[: h + d, :]
    a = a.ravel().astype(np.float64)
    b = b.ravel().astype(np.float64)
    a -= a.mean()
    b -= b.mean()
    den = float(np.sqrt(np.sum(a * a) * np.sum(b * b)))
    if den <= 1e-12:
        return 0.0
    return float(np.sum(a * b) / den)


def _estimate_shift(src: np.ndarray, pano: np.ndarray, max_d: int,
                    min_corr: float) -> tuple[int, float, float, dict[int, float]]:
    """Return (shift, subpixel, confidence, score map).

    A positive shift means panorama content is placed lower than the canonical
    source frame.
    """
    scores = {d: _ncc_score(src, pano, d) for d in range(-max_d, max_d + 1)}
    best_d = max(scores, key=lambda d: (scores[d], -abs(d)))
    best = scores[best_d]
    outside = [v for d, v in scores.items() if abs(d - best_d) > 1]
    second = max(outside) if outside else -1.0
    peak_conf = float(np.clip((best - min_corr) / max(1e-9, 1.0 - min_corr), 0.0, 1.0))
    margin = float(np.clip((best - second) / max(1e-9, 1.0 - second), 0.0, 1.0))

    h = src.shape[0]
    if h >= 40:
        split = h // 2
        d_top = max(range(-max_d, max_d + 1),
                    key=lambda d: (_ncc_score(src[:split], pano[:split], d), -abs(d)))
        d_bot = max(range(-max_d, max_d + 1),
                    key=lambda d: (_ncc_score(src[split:], pano[split:], d), -abs(d)))
        stability = 1.0 if d_top == d_bot == best_d else (0.65 if d_top == d_bot else 0.35)
    else:
        stability = 0.7
    conf = float(np.clip(best * (0.55 + 0.45 * stability) * (0.70 + 0.30 * margin), 0.0, 1.0))

    subpixel = float(best_d)
    if best_d - 1 in scores and best_d + 1 in scores:
        y0, y1, y2 = scores[best_d - 1], scores[best_d], scores[best_d + 1]
        den = y0 - 2.0 * y1 + y2
        if abs(den) > 1e-12:
            subpixel = float(best_d + np.clip(0.5 * (y0 - y2) / den, -0.5, 0.5))
    return int(best_d), subpixel, conf, scores


def _side_measurement(pano: np.ndarray, src: np.ndarray, src_x0: int, x0: int, x1: int,
                      y0: int, y1: int, max_d: int, min_corr: float
                      ) -> dict[str, Any]:
    sx0 = max(0, x0 - src_x0)
    sx1 = max(0, x1 - src_x0)
    pano_patch = np.asarray(pano[y0:y1, x0:x1], dtype=np.float64)
    src_patch = np.asarray(src[y0:y1, sx0:sx1], dtype=np.float64)
    if pano_patch.size == 0 or src_patch.shape != pano_patch.shape:
        raise ValueError("empty or misaligned seam side patch")
    dy, subpixel, conf, scores = _estimate_shift(src_patch, pano_patch, max_d, min_corr)
    aligned = shift_y(src_patch, dy) if dy else src_patch.copy()
    row_delta = np.mean(pano_patch, axis=1) - np.mean(aligned, axis=1)
    trimmed = row_delta[2:-2] if row_delta.size > 4 else row_delta
    delta = float(np.median(trimmed))
    spread = float(np.median(np.abs(trimmed - delta)) + 1e-9)
    hf_src = highfreq_energy(src_patch)
    hf_pano = highfreq_energy(pano_patch)
    hf_ratio = float(np.sqrt((hf_pano + 1e-12) / (hf_src + 1e-12)))
    return {
        "shift_px": int(dy),
        "subpixel_shift_px": float(subpixel),
        "shift_confidence": float(conf),
        "peak_correlation": float(scores[dy]),
        "brightness_offset_luma": delta,
        "brightness_offset_confidence": float(np.clip(
            1.0 / (1.0 + spread), 0.0, 1.0
        )),
        "brightness_spread": spread,
        "hf_ratio": hf_ratio,
        "patch_columns": [int(x0), int(x1)],
    }


def measure_seam_segment(dataset: Dataset, seam: dict[str, Any],
                         cfg: dict[str, Any]) -> dict[str, Any]:
    s = cfg["seams"]
    nw = int(s["normal_half_width"])
    max_d = int(s["max_displacement_px"])
    x = int(seam["x_column"])
    height, width = dataset.panorama.shape
    y0, y1 = max(0, int(seam["y_start"])), min(height, int(seam["y_end"]))
    left_id = str(seam["left_frame"])
    right_id = str(seam["right_frame"])
    left_meta = dataset.frame_meta[left_id]
    right_meta = dataset.frame_meta[right_id]
    left_src = dataset.frames[left_id]
    right_src = dataset.frames[right_id]

    probe = max(2 * nw, 24)
    lx0 = max(int(left_meta["stitch_left"]), x - probe, int(left_meta["x0"]))
    lx1 = min(x, int(left_meta["x0"]) + int(left_meta["width"]))
    rx0 = max(x, int(right_meta["x0"]))
    rx1 = min(int(right_meta["stitch_right"]), x + probe,
              int(right_meta["x0"]) + int(right_meta["width"]))
    if lx1 <= lx0 or rx1 <= rx0:
        raise ValueError(f"seam {seam['segment_id']} has no usable side probe")

    left = _side_measurement(dataset.panorama, left_src, int(left_meta["x0"]),
                             lx0, lx1, y0, y1, max_d,
                             float(s["min_correlation_for_offset"]))
    right = _side_measurement(dataset.panorama, right_src, int(right_meta["x0"]),
                              rx0, rx1, y0, y1, max_d,
                              float(s["min_correlation_for_offset"]))

    displacement = right["subpixel_shift_px"] - left["subpixel_shift_px"]
    offset_conf = float(min(left["shift_confidence"], right["shift_confidence"]))
    brightness = float(right["brightness_offset_luma"] - left["brightness_offset_luma"])
    combined_brightness_spread = float(left["brightness_spread"] + right["brightness_spread"])
    brightness_conf = float(np.clip(
        abs(brightness) / (abs(brightness) + 2.0 * combined_brightness_spread + 1e-9),
        0.0, 1.0,
    ))
    hf_balance = float(min(left["hf_ratio"], right["hf_ratio"]))
    peak = float(min(left["peak_correlation"], right["peak_correlation"]))

    if abs(displacement) >= float(s["min_offset_px"]) \
            and offset_conf >= float(s["min_offset_confidence"]):
        cause = "stitch_misalignment"
    elif abs(brightness) >= float(cfg["classification"]["brightness_min_luma"]) \
            and brightness_conf >= float(s["brightness_confidence_floor"]):
        cause = "stitch_brightness_step"
    elif hf_balance <= float(cfg["classification"]["blur_max_hf_ratio"]):
        cause = "stitch_blur"
    elif peak < float(s["texture_peak_correlation"]):
        cause = "texture_variation_only"
    else:
        cause = "none"

    return {
        **seam,
        "displacement_px": int(round(displacement)),
        "subpixel_displacement_px": float(displacement),
        "displacement_confidence": offset_conf,
        "peak_correlation": peak,
        "correlation_margin": float(min(1.0 - abs(left["peak_correlation"]),
                                        1.0 - abs(right["peak_correlation"]))),
        "brightness_delta_luma": brightness,
        "brightness_confidence": brightness_conf,
        "brightness_row_spread": combined_brightness_spread,
        "hf_left": float(left["hf_ratio"]),
        "hf_right": float(right["hf_ratio"]),
        "hf_balance_ratio": hf_balance,
        "left_shift_px": left["shift_px"],
        "right_shift_px": right["shift_px"],
        "left_brightness_offset_luma": left["brightness_offset_luma"],
        "right_brightness_offset_luma": right["brightness_offset_luma"],
        "left_probe_columns": left["patch_columns"],
        "right_probe_columns": right["patch_columns"],
        "cause": cause,
    }


def measure_all_seams(dataset: Dataset, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    rows = [measure_seam_segment(dataset, seam, cfg) for seam in dataset.seams]
    rows.sort(key=lambda r: (int(r["x_column"]), int(r["y_start"]), r["segment_id"]))
    return rows
