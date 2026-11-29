"""Annular texture sample-patch library around the defect mask."""

from __future__ import annotations

from dataclasses import dataclass, asdict

import numpy as np

from . import structure, util

PATCH_SIZE = 15
PATCH_STRIDE = 8
RING_INNER = 4
RING_OUTER = 34


@dataclass
class SamplePatch:
    patch_id: int
    center_y: int
    center_x: int
    angle_deg: float
    confidence: float
    scale: float
    mean_intensity: float
    std_intensity: float
    excluded: bool
    exclusion_reason: str

    def to_record(self) -> dict:
        return asdict(self)


def annular_band(mask: np.ndarray,
                 inner: int = RING_INNER,
                 outer: int = RING_OUTER) -> np.ndarray:
    """Dilated-mask ring: pixels within ``outer`` but outside ``inner``."""
    outer_region = util.dilate(mask, outer)
    inner_region = util.dilate(mask, inner)
    return outer_region & ~inner_region


def build_sample_library(image: np.ndarray,
                         mask: np.ndarray,
                         field: structure.OrientationField,
                         patch_size: int = PATCH_SIZE,
                         stride: int = PATCH_STRIDE,
                         ) -> tuple[list[SamplePatch], np.ndarray, np.ndarray]:
    """Extract candidate texture patches from the defect neighbourhood ring.

    Returns
    -------
    patches:
        Patch descriptors, including low-confidence ones that are excluded.
    band:
        Boolean annular band mask.
    centers:
        (N, 2) array of accepted patch centers (y, x).
    """
    h, w = image.shape
    half = patch_size // 2
    band = annular_band(mask)
    patches: list[SamplePatch] = []
    accepted_centers: list[tuple[int, int]] = []
    patch_id = 0

    for cy in range(half, h - half, stride):
        for cx in range(half, w - half, stride):
            window = band[cy - half:cy + half + 1, cx - half:cx + half + 1]
            if not window.any():
                continue
            y0, y1 = cy - half, cy + half + 1
            x0, x1 = cx - half, cx + half + 1
            block = image[y0:y1, x0:x1]
            conf_region = field.confidence[y0:y1, x0:x1]
            angle_region = field.angle[y0:y1, x0:x1]
            scale_region = field.scale[y0:y1, x0:x1]
            # Circular-mean line angle inside the patch.
            mean_angle = float(np.mod(
                0.5 * np.arctan2(np.mean(np.sin(2 * angle_region)),
                                 np.mean(np.cos(2 * angle_region))),
                np.pi))
            mean_conf = float(np.mean(conf_region))
            # Dominant scale by deterministic mode (smallest scale on ties).
            vals, counts = np.unique(scale_region, return_counts=True)
            dominant_scale = float(vals[np.argmax(counts)])

            touches_defect = bool(mask[y0:y1, x0:x1].any())
            excluded = False
            reason = ""
            if mean_conf < structure.CONF_LOW:
                excluded = True
                reason = "low_confidence_textureless"
            elif touches_defect:
                excluded = True
                reason = "overlaps_defect_mask"

            descriptor = SamplePatch(
                patch_id=patch_id,
                center_y=int(cy),
                center_x=int(cx),
                angle_deg=float(np.rad2deg(mean_angle)),
                confidence=round(mean_conf, 6),
                scale=dominant_scale,
                mean_intensity=float(np.mean(block)),
                std_intensity=float(np.std(block)),
                excluded=excluded,
                exclusion_reason=reason,
            )
            patches.append(descriptor)
            if not excluded:
                accepted_centers.append((cy, cx))
            patch_id += 1

    centers = np.asarray(accepted_centers, dtype=np.int64)
    return patches, band, centers


def rank_candidates(patches: list[SamplePatch],
                    target_angle: float,
                    target_scale: float,
                    ) -> list[dict]:
    """Same-direction-first ordering with deterministic scale fallback.

    Candidates are grouped by orientation agreement; within each group the
    closest matching scale comes first.  When same-direction samples are
    exhausted the search widens its angular tolerance instead of reusing a
    previously picked patch.
    """
    usable = [p for p in patches if not p.excluded]
    ranked = []
    for patch in usable:
        angle_gap = float(util.angular_diff(
            np.deg2rad(patch.angle_deg), target_angle))
        scale_gap = abs(patch.scale - target_scale)
        # Angular agreement dominates; scale distance is the secondary key.
        priority = angle_gap * 10.0 + scale_gap
        ranked.append({
            "patch_id": patch.patch_id,
            "center_y": patch.center_y,
            "center_x": patch.center_x,
            "angle_gap_deg": float(np.rad2deg(angle_gap)),
            "scale_gap": float(scale_gap),
            "priority": float(priority),
        })
    ranked.sort(key=lambda item: (item["priority"], item["patch_id"]))
    return ranked


def library_report(patches: list[SamplePatch], band: np.ndarray) -> dict:
    accepted = [p for p in patches if not p.excluded]
    excluded = [p for p in patches if p.excluded]
    reasons: dict[str, int] = {}
    for patch in excluded:
        reasons[patch.exclusion_reason] = reasons.get(
            patch.exclusion_reason, 0) + 1
    return {
        "ring_band_pixels": int(band.sum()),
        "candidate_patches": len(patches),
        "accepted_patches": len(accepted),
        "excluded_patches": len(excluded),
        "exclusion_reasons": reasons,
        "patch_size": PATCH_SIZE,
        "stride": PATCH_STRIDE,
        "ring_inner": RING_INNER,
        "ring_outer": RING_OUTER,
    }
