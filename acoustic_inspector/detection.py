"""Defect candidate detection on registered acoustic maps (req 2).

Local contrast normalisation removes the room-scale trend; a multi-scale
blob response then extracts two independent response classes:
  - broadband reverberation elevation (mean normalised level over bands)
  - narrowband resonance peaks (per-pixel spectral prominence)
Overlapping anomalies of the two classes yield two independent candidate
boxes, reported in registered room-plan coordinates.
"""

import numpy as np
from scipy.ndimage import gaussian_filter, label

from .constants import (
    BACKGROUND_SIGMA_M,
    DETECTION_THRESHOLD,
    DOG_RATIO,
    GRID_RESOLUTION_M,
    MAD_FLOOR,
    MIN_REGION_PIXELS,
    MULTISCALE_SIGMAS_M,
    N_BANDS,
    THIRD_OCTAVE_BANDS_HZ,
)


def local_contrast_normalize(field, bg_sigma_px):
    """Remove the room-scale background; scale by the global residual MAD."""
    background = gaussian_filter(field, bg_sigma_px)
    residual = field - background
    mad = 1.4826 * np.median(np.abs(residual - np.median(residual)))
    return residual / (mad + MAD_FLOOR)


def multiscale_response(field, sigmas_px):
    responses = [
        gaussian_filter(field, s) - gaussian_filter(field, DOG_RATIO * s)
        for s in sigmas_px
    ]
    return np.max(np.stack(responses), axis=0)


EDGE_MASK_PX = 2  # outermost pixels rely on extrapolated fill; ignore them


def _extract_regions(response, maps, kind, norm_bands):
    mask = response >= DETECTION_THRESHOLD
    mask[:EDGE_MASK_PX, :] = False
    mask[-EDGE_MASK_PX:, :] = False
    mask[:, :EDGE_MASK_PX] = False
    mask[:, -EDGE_MASK_PX:] = False
    labelled, count = label(mask)
    regions = []
    for region_idx in range(1, count + 1):
        rows, cols = np.nonzero(labelled == region_idx)
        if len(rows) < MIN_REGION_PIXELS:
            continue
        strengths = response[rows, cols]
        peak = int(np.argmax(strengths))
        py, px = int(rows[peak]), int(cols[peak])
        x0 = float(maps.grid_x[cols.min()])
        x1 = float(maps.grid_x[cols.max()])
        y0 = float(maps.grid_y[rows.min()])
        y1 = float(maps.grid_y[rows.max()])
        signature = [round(float(norm_bands[b, py, px]), 6) for b in range(N_BANDS)]
        elevation = float(np.mean(signature))
        prominence = float(max(signature) - np.median(signature))
        peak_band = None
        if kind == "resonance_narrowband":
            peak_band = int(THIRD_OCTAVE_BANDS_HZ[int(np.argmax(signature))])
        regions.append(
            {
                "kind": kind,
                "box": [round(x0, 3), round(y0, 3), round(x1, 3), round(y1, 3)],
                "center": [
                    round(float(maps.grid_x[px]), 3),
                    round(float(maps.grid_y[py]), 3),
                ],
                "peak_band_hz": peak_band,
                "strength": round(float(strengths[peak]), 6),
                "spectrum_signature": signature,
                "broadband_elevation": round(elevation, 6),
                "narrowband_prominence": round(prominence, 6),
            }
        )
    return regions


def detect_regions(maps, grid_resolution=GRID_RESOLUTION_M):
    """Detect reverberation and resonance candidate regions on the maps."""
    sigma_bg = BACKGROUND_SIGMA_M / grid_resolution
    sigmas_px = [s / grid_resolution for s in MULTISCALE_SIGMAS_M]
    norm_bands = np.stack(
        [local_contrast_normalize(maps.bands[b], sigma_bg) for b in range(N_BANDS)]
    )

    # Broadband reverberation: mean normalised elevation across bands.
    broadband_field = norm_bands.mean(axis=0)
    rev_response = multiscale_response(broadband_field, sigmas_px)
    reverberation = _extract_regions(
        rev_response, maps, "reverberation_broadband", norm_bands
    )

    # Narrowband resonance: per-pixel spectral prominence over the band median.
    prominence_field = norm_bands.max(axis=0) - np.median(norm_bands, axis=0)
    res_response = multiscale_response(prominence_field, sigmas_px)
    resonance = _extract_regions(
        res_response, maps, "resonance_narrowband", norm_bands
    )

    regions = reverberation + resonance
    for i, region in enumerate(regions):
        region["region_id"] = f"r_{i:03d}"
    return regions
