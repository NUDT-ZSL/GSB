"""Texture continuity metrics.

Local binary pattern (LBP) histograms and gradient orientation histograms
(HOG) are compared between the inpainted region and its annular reference
neighbourhood using the chi-square distance.  A sliding-window scan locates
sub-regions whose distance exceeds the configured limit.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import samples, util

LBP_BINS = 10          # 8 uniform codes + non-uniform + flat
HOG_BINS = 9
WINDOW = 17
CHI_LIMIT_LBP = 0.35
CHI_LIMIT_HOG = 0.30


def _uniform_lbp_table() -> np.ndarray:
    table = np.full(256, LBP_BINS - 2, dtype=np.int64)
    code = 1
    for value in range(256):
        transitions = 0
        for bit in range(8):
            a = (value >> bit) & 1
            b = (value >> ((bit + 1) % 8)) & 1
            transitions += int(a != b)
        if transitions <= 2:
            ones = bin(value).count("1")
            table[value] = 0 if ones == 0 else (
                LBP_BINS - 1 if ones == 8 else code)
            if 0 < ones < 8:
                code += 1
    return table


_LBP_TABLE = _uniform_lbp_table()


def local_binary_patterns(image: np.ndarray) -> np.ndarray:
    padded = np.pad(image, 1, mode="reflect")
    center = image
    neighbours = [
        padded[:-2, :-2], padded[:-2, 1:-1], padded[:-2, 2:],
        padded[1:-1, 2:], padded[2:, 2:], padded[2:, 1:-1],
        padded[2:, :-2], padded[1:-1, :-2],
    ]
    codes = np.zeros(image.shape, dtype=np.uint8)
    for bit, neighbour in enumerate(neighbours):
        codes |= (neighbour >= center).astype(np.uint8) << bit
    return _LBP_TABLE[codes]


def gradient_orientation_histogram(image: np.ndarray,
                                   region: np.ndarray) -> np.ndarray:
    gx, gy = util.image_gradients(image)
    magnitude = np.hypot(gx, gy)
    orientation = np.mod(np.arctan2(gy, gx), np.pi)
    bins = np.zeros(HOG_BINS, dtype=np.float64)
    selected_mag = magnitude[region]
    selected_ori = orientation[region]
    if selected_mag.size == 0:
        return bins
    indices = np.minimum((selected_ori / np.pi * HOG_BINS).astype(int),
                         HOG_BINS - 1)
    np.add.at(bins, indices, selected_mag)
    total = bins.sum()
    return bins / total if total > 0 else bins


def chi_square_distance(a: np.ndarray, b: np.ndarray) -> float:
    denominator = a + b
    mask = denominator > 1e-12
    return float(0.5 * np.sum(((a - b) ** 2)[mask] / denominator[mask]))


def _histogram_from(codes, region, bins):
    values = codes[region]
    hist = np.bincount(values.astype(np.int64),
                       minlength=bins)[:bins].astype(np.float64)
    total = hist.sum()
    return hist / total if total > 0 else hist


@dataclass
class ContinuityReport:
    score: float
    lbp_chi: float
    hog_chi: float
    excess_regions: list
    reference_histograms: dict
    fill_histograms: dict


def evaluate_continuity(restored: np.ndarray,
                        mask: np.ndarray,
                        ) -> ContinuityReport:
    band = samples.annular_band(mask)
    lbp = local_binary_patterns(restored)
    lbp_ref = _histogram_from(lbp, band, LBP_BINS)
    lbp_fill = _histogram_from(lbp, mask, LBP_BINS)
    lbp_chi = chi_square_distance(lbp_ref, lbp_fill)

    hog_ref = gradient_orientation_histogram(restored, band)
    hog_fill = gradient_orientation_histogram(restored, mask)
    hog_chi = chi_square_distance(hog_ref, hog_fill)

    excess_regions = _scan_excess(restored, lbp, mask, band)
    # Score: 100 when both distributions match, decreasing with chi distance.
    score = 100.0 * np.exp(-(
        1.4 * max(lbp_chi, 0.0) + 1.6 * max(hog_chi, 0.0)))
    return ContinuityReport(
        score=float(round(score, 4)),
        lbp_chi=float(round(lbp_chi, 6)),
        hog_chi=float(round(hog_chi, 6)),
        excess_regions=excess_regions,
        reference_histograms={
            "lbp": [round(float(v), 6) for v in lbp_ref],
            "hog": [round(float(v), 6) for v in hog_ref],
        },
        fill_histograms={
            "lbp": [round(float(v), 6) for v in lbp_fill],
            "hog": [round(float(v), 6) for v in hog_fill],
        },
    )


def _scan_excess(restored, lbp, mask, band,
                 window: int = WINDOW) -> list[dict]:
    half = window // 2
    h, w = mask.shape
    found = []
    region_id = 0
    step = half
    for cy in range(half, h - half, step):
        for cx in range(half, w - half, step):
            y0, y1 = cy - half, cy + half + 1
            x0, x1 = cx - half, cx + half + 1
            local_mask = mask[y0:y1, x0:x1]
            if local_mask.sum() < 8:
                continue
            local_lbp = lbp[y0:y1, x0:x1]
            local_band = band[y0:y1, x0:x1]
            local_image = restored[y0:y1, x0:x1]
            if local_band.sum() < 8:
                continue
            ref_hist = _histogram_from(local_lbp, local_band, LBP_BINS)
            fill_hist = _histogram_from(local_lbp, local_mask, LBP_BINS)
            lbp_dist = chi_square_distance(ref_hist, fill_hist)
            hog_dist = chi_square_distance(
                gradient_orientation_histogram(local_image, local_band),
                gradient_orientation_histogram(local_image, local_mask))
            if lbp_dist > CHI_LIMIT_LBP or hog_dist > CHI_LIMIT_HOG:
                found.append({
                    "region_id": region_id,
                    "center": [int(cy), int(cx)],
                    "bbox": [int(x0), int(y0), int(x1), int(y1)],
                    "lbp_chi": round(float(lbp_dist), 6),
                    "hog_chi": round(float(hog_dist), 6),
                    "exceeds": [
                        name for name, value, limit in (
                            ("lbp", lbp_dist, CHI_LIMIT_LBP),
                            ("hog", hog_dist, CHI_LIMIT_HOG),
                        ) if value > limit
                    ],
                })
                region_id += 1
    found.sort(key=lambda item: (-(item["lbp_chi"] + item["hog_chi"]),
                                 item["region_id"]))
    return found


def thresholds() -> dict:
    return {
        "lbp_chi_limit": CHI_LIMIT_LBP,
        "hog_chi_limit": CHI_LIMIT_HOG,
        "window": WINDOW,
    }
