"""Candidate box refinement, prior-aware scoring and overlap dedup."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .config import Box, Config
from .heatmap import HeatComponent


@dataclass
class Candidate:
    candidate_id: str
    class_name: str
    box: Box
    grid_box: Box
    peak: float
    score: float = 0.0
    rank: int = 0
    stage: str = "dual_threshold"
    component_id: str = ""
    refined: bool = True
    evidence: dict[str, Any] = field(default_factory=dict)
    final_class: str | None = None
    reclassified_from: str | None = None
    source_basis: str = ""
    conflict: bool = False
    absorbed_by: str | None = None
    absorption_reason: str | None = None
    absorbed: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "class_name": self.class_name,
            "final_class": self.final_class or self.class_name,
            "box": self.box.as_list(),
            "grid_box": self.grid_box.as_list(),
            "peak": round(float(self.peak), 6),
            "score": round(float(self.score), 6),
            "confidence": round(float(self.score), 6),
            "rank": self.rank,
            "stage": self.stage,
            "component_id": self.component_id,
            "refined": self.refined,
            "aspect": round(self.box.width / max(self.box.height, 1), 4),
            "area": self.box.area,
            "evidence": {k: (round(v, 4) if isinstance(v, float) else v)
                         for k, v in self.evidence.items()},
            "reclassified_from": self.reclassified_from,
            "source_basis": self.source_basis,
            "conflict": self.conflict,
            "absorbed_by": self.absorbed_by,
            "absorption_reason": self.absorption_reason,
            "absorbed": self.absorbed,
        }


# ------------------------------------------------------------------ helpers
def _range_fit(value: float, low: float, high: float, decay: float) -> float:
    if low <= value <= high:
        return 1.0
    if value < low:
        return float(max(0.0, 1.0 - (low - value) / max(decay, 1e-6)))
    return float(max(0.0, 1.0 - (value - high) / max(decay, 1e-6)))


def _log_area_score(area: float, median_area: float, sigma: float = 0.45) -> float:
    if area <= 0:
        return 0.0
    return float(np.exp(-((np.log(area) - np.log(median_area)) / sigma) ** 2))


def _longest_dark_run(row_mask: np.ndarray) -> int:
    if not bool(row_mask.any()):
        return 0
    transitions = np.flatnonzero(np.diff(np.r_[False, row_mask, False]))
    if transitions.size < 2:
        return 0
    return int((transitions[1::2] - transitions[0::2]).max())


def _longest_run_extent(row_mask: np.ndarray) -> tuple[int, int, int]:
    """Return ``(start, end_exclusive, length)`` of the longest True run."""
    if not bool(row_mask.any()):
        return 0, 0, 0
    transitions = np.flatnonzero(np.diff(np.r_[False, row_mask, False]))
    if transitions.size < 2:
        return 0, 0, 0
    starts = transitions[0::2]
    ends = transitions[1::2]
    lengths = ends - starts
    best = int(np.argmax(lengths))
    return int(starts[best]), int(ends[best]), int(lengths[best])


def circle_ring_score(
    edge_bin: np.ndarray,
    dark_bin: np.ndarray,
    cx: int,
    cy: int,
    radius: int,
    *,
    samples: int = 72,
) -> float:
    """Fraction of sampled circle perimeter lying on an edge/ink response."""
    height, width = edge_bin.shape
    angles = np.linspace(0.0, 2.0 * np.pi, samples, endpoint=False)
    xs = np.rint(cx + radius * np.cos(angles)).astype(int)
    ys = np.rint(cy + radius * np.sin(angles)).astype(int)
    valid = (xs >= 0) & (xs < width) & (ys >= 0) & (ys < height)
    if valid.sum() < samples * 0.8:
        return 0.0
    xs, ys = xs[valid], ys[valid]
    response = edge_bin[ys, xs] | dark_bin[ys, xs]
    return float(response.mean())


def dilate_bool(mask: np.ndarray, radius: int = 2) -> np.ndarray:
    """Dilate a boolean mask with a small 8-neighborhood radius."""
    out = mask
    for _ in range(max(0, radius)):
        padded = np.pad(out, 1, mode="constant", constant_values=False)
        out = (
            padded[1:-1, 1:-1]
            | padded[:-2, 1:-1]
            | padded[2:, 1:-1]
            | padded[1:-1, :-2]
            | padded[1:-1, 2:]
        )
    return out


def refine_seal_box(
    gray_u8: np.ndarray, edge_mag: np.ndarray, coarse: Box, config: Config
) -> tuple[Box, dict[str, Any]]:
    """Fit the seal's outer circle from the heat-seeded coarse box.

    Exhaustive coarse-to-fine joint search over center and radius avoids the
    inner-ring lock (~0.7R gives ~0.49 IoU).  An outer-radius scan then picks
    the largest strong circular ring at the fitted center.  A page-wide
    fallback search rescues seeds whose heat component is offset.
    """
    edge_bin = edge_mag > config.edge_threshold
    dark_bin = gray_u8 < config.ink_threshold
    height, width = gray_u8.shape
    ccx = int(round((coarse.x0 + coarse.x1) / 2.0))
    ccy = int(round((coarse.y0 + coarse.y1) / 2.0))
    r_min = max(40, config.seal_diameter_range[0] // 2 - 12)
    r_max = min(118, config.seal_diameter_range[1] // 2 + 12)

    # Dilated ring support makes the score tolerant to 1-2px sampling and
    # stroke-width mismatch during the coarse search.
    hit_bin = dilate_bool(edge_bin | dark_bin, radius=2)

    def score_at(cx: int, cy: int, radius: int) -> float:
        return circle_ring_score(hit_bin, hit_bin, cx, cy, radius)

    def joint_search(
        cx_lo: int, cx_hi: int, cy_lo: int, cy_hi: int,
        r_lo: int, r_hi: int, c_step: int, r_step: int,
    ) -> tuple[float, int, int, int]:
        best = (-1.0, ccx, ccy, (r_min + r_max) // 2)
        for cy in range(max(0, cy_lo), min(height, cy_hi) + 1, c_step):
            for cx in range(max(0, cx_lo), min(width, cx_hi) + 1, c_step):
                for radius in range(r_lo, r_hi + 1, r_step):
                    score = score_at(cx, cy, radius)
                    if score > best[0]:
                        best = (score, cx, cy, radius)
        return best

    # Local coarse-to-fine search around the heat component center.  The
    # saliency component can be biased toward one arc of a stamped seal, so
    # the center range is wider than one grid cell.
    best = joint_search(
        ccx - 92, ccx + 92, ccy - 92, ccy + 92,
        r_min, r_max, c_step=8, r_step=4,
    )
    best = joint_search(
        best[1] - 12, best[1] + 12, best[2] - 12, best[2] + 12,
        max(r_min, best[3] - 10), min(r_max, best[3] + 10),
        c_step=2, r_step=2,
    )
    score, cx, cy, radius = best
    method = "circle_search"

    # The seal has an inner ring (~0.7R), tick marks (~0.85R) and the outer
    # ring (R).  At the fitted center use the un-dilated ring score profile and
    # choose the outermost radius with strong support so the box matches the
    # full outer circle rather than the inner ring.
    raw_profile = [
        (probe_r, circle_ring_score(edge_bin, dark_bin, cx, cy, probe_r))
        for probe_r in range(r_min, r_max + 1, 2)
    ]
    profile_peak = max((item[1] for item in raw_profile), default=0.0)
    strong_outer = [
        (probe_r, probe_score)
        for probe_r, probe_score in raw_profile
        if probe_score >= max(0.60, 0.8 * profile_peak)
    ]
    if strong_outer:
        outer_r, outer_score = max(strong_outer, key=lambda item: item[0])
        if outer_r >= radius + 4 and outer_score >= 0.60:
            radius, score = outer_r, outer_score

    if score < 0.28:
        return coarse, {"refine_method": "none", "circle_score": round(score, 4)}
    box = Box(
        int(np.clip(cx - radius, 0, width - 1)),
        int(np.clip(cy - radius, 0, height - 1)),
        int(np.clip(cx + radius, 1, width)),
        int(np.clip(cy + radius, 1, height)),
    )
    return box, {"refine_method": "circle_search", "circle_score": round(score, 4),
                 "fit_radius": radius, "fit_center": [cx, cy]}


def refine_signature_box(
    gray_u8: np.ndarray, edge_mag: np.ndarray, coarse: Box, config: Config
) -> tuple[Box, dict[str, Any]]:
    """Reconstruct the signature frame from its long horizontal lines.

    The signature block is the only structure in the lower page band with
    solid horizontal runs longer than ~95px (frame edges and baseline).  We
    scan the full lower band (the heat seed only proposes the class/region),
    cluster line-like rows into bands and take the union of run extents.
    This is robust to a heat seed that lands on a nearby structure.
    """
    dark = gray_u8 < config.text_dark_threshold
    height, width = gray_u8.shape
    scan_y0 = max(0, min(coarse.y0, int(height * 0.60)) - 40)
    scan_y1 = height
    rx0, rx1 = 0, width
    roi_dark = dark[scan_y0:scan_y1, rx0:rx1]

    line_records: list[tuple[int, int, int, int]] = []
    for row in range(roi_dark.shape[0]):
        start, end, length = _longest_run_extent(roi_dark[row])
        if length >= 95:
            line_records.append((scan_y0 + row, rx0 + start, rx0 + end, length))

    if not line_records:
        return coarse, {"refine_method": "none", "horizontal_lines": 0}

    line_records.sort(key=lambda item: item[0])
    bands: list[list[tuple[int, int, int, int]]] = [[line_records[0]]]
    for record in line_records[1:]:
        if record[0] - bands[-1][-1][0] <= 5:
            bands[-1].append(record)
        else:
            bands.append([record])

    strong_bands = [
        band for band in bands if max(item[3] for item in band) >= 110
    ] or bands

    y0 = min(item[0] for band in strong_bands for item in band) - 1
    y1 = max(item[0] for band in strong_bands for item in band) + 2
    x0 = min(item[1] for band in strong_bands for item in band) - 2
    x1 = max(item[2] for band in strong_bands for item in band) + 2

    box = Box(
        int(np.clip(x0, 0, width - 1)),
        int(np.clip(y0, 0, height - 1)),
        int(np.clip(x1, 1, width)),
        int(np.clip(y1, 1, height)),
    )
    return box, {
        "refine_method": "horizontal_run_reconstruction",
        "horizontal_line_bands": len(strong_bands),
        "horizontal_lines": len(line_records),
        "max_run_length": max(item[3] for item in line_records),
    }


def shape_features(gray_u8: np.ndarray, edge_mag: np.ndarray, box: Box) -> dict[str, float]:
    crop = gray_u8[box.y0:box.y1, box.x0:box.x1]
    if crop.size == 0:
        return {"aspect": 1.0, "area": 0, "edge_density": 0.0,
                "horizontal_dominance": 1.0, "long_run_ratio": 0.0, "circle_score": 0.0}
    a = crop.astype(np.float32) / 255.0
    gy, gx = np.gradient(a)
    mag = np.hypot(gx, gy)
    edge_density = float(np.mean(mag > 0.12))
    mean_gx = float(np.mean(np.abs(gx)))
    mean_gy = float(np.mean(np.abs(gy)))
    horizontal_dominance = mean_gy / (mean_gx + 1e-6)
    dark = crop < 160
    longest = max(_longest_dark_run(dark[row]) for row in range(dark.shape[0]))
    long_run_ratio = longest / max(box.width, 1)
    edge_bin = edge_mag[box.y0:box.y1, box.x0:box.x1] > 0.12
    dark_bin = crop < 170
    radius = max(8, min(box.width, box.height) // 2)
    circle_score = circle_ring_score(
        edge_bin, dark_bin, (box.x0 + box.x1) // 2, (box.y0 + box.y1) // 2, radius
    )
    return {
        "aspect": round(box.width / max(box.height, 1), 4),
        "area": int(box.area),
        "edge_density": round(edge_density, 4),
        "horizontal_dominance": round(horizontal_dominance, 4),
        "long_run_ratio": round(long_run_ratio, 4),
        "circle_score": round(circle_score, 4),
    }


def score_candidate(candidate: Candidate, config: Config) -> float:
    evidence = candidate.evidence
    box = candidate.box
    template = config.template
    safe = template.safe_rect()
    inside = box.intersection(safe)
    margin_fit = (inside.area / box.area) if inside is not None and box.area else 0.0

    if candidate.class_name == "seal":
        aspect_fit = _range_fit(evidence.get("aspect", 1.0),
                                *config.seal_aspect_range, decay=0.22)
        diameter = max(box.width, box.height)
        diameter_fit = _range_fit(diameter, *config.seal_diameter_range, decay=28)
        shape_prior = 0.45 * aspect_fit + 0.55 * diameter_fit
        median_area = ((config.seal_diameter_range[0] + config.seal_diameter_range[1]) / 2) ** 2
        area_score = _log_area_score(box.area, median_area, sigma=0.32)
    else:
        aspect_fit = _range_fit(evidence.get("aspect", box.width / max(box.height, 1)),
                                *config.signature_aspect_range, decay=1.2)
        width_fit = _range_fit(box.width, *config.signature_width_range, decay=60)
        height_fit = _range_fit(box.height, *config.signature_height_range, decay=45)
        shape_prior = 0.4 * aspect_fit + 0.3 * width_fit + 0.3 * height_fit
        median_area = (
            (config.signature_width_range[0] + config.signature_width_range[1]) / 2
            * (config.signature_height_range[0] + config.signature_height_range[1]) / 2
        )
        area_score = _log_area_score(box.area, median_area, sigma=0.5)

    prior_fit = 0.6 * shape_prior + 0.4 * margin_fit
    weights = config.score_weights
    score = (
        weights["peak"] * float(candidate.peak)
        + weights["area"] * float(area_score)
        + weights["prior"] * float(prior_fit)
    )
    candidate.evidence.update({
        "aspect_fit": round(aspect_fit, 4),
        "shape_prior": round(shape_prior, 4),
        "margin_fit": round(margin_fit, 4),
        "area_score": round(area_score, 4),
        "prior_fit": round(prior_fit, 4),
    })
    candidate.score = float(np.clip(score, 0.0, 1.0))
    return candidate.score


def build_candidates(
    components: list[HeatComponent],
    gray_u8: np.ndarray,
    edge_mag: np.ndarray,
    config: Config,
    page_id: str,
) -> list[Candidate]:
    """Refine, evidence-featurize and score all components of one class."""
    candidates: list[Candidate] = []
    for index, component in enumerate(components):
        candidate_id = f"{page_id}-{component.class_name}-C{index:02d}"
        if component.class_name == "seal":
            box, refine_info = refine_seal_box(gray_u8, edge_mag, component.grid_box, config)
        else:
            box, refine_info = refine_signature_box(
                gray_u8, edge_mag, component.grid_box, config
            )
        evidence = shape_features(gray_u8, edge_mag, box)
        evidence.update(refine_info)
        candidate = Candidate(
            candidate_id=candidate_id,
            class_name=component.class_name,
            box=box,
            grid_box=component.grid_box,
            peak=component.peak,
            component_id=component.component_id,
            refined=refine_info.get("refine_method", "coarse") != "coarse",
            evidence=evidence,
        )
        score_candidate(candidate, config)
        candidates.append(candidate)
    candidates.sort(key=lambda item: item.score, reverse=True)
    return candidates


def deduplicate_candidates(
    candidates: list[Candidate], config: Config
) -> tuple[list[Candidate], list[Candidate]]:
    """Sort by score and absorb overlapping lower-ranked candidates.

    Returns ``(kept_sorted_by_rank, absorbed)``.  Every absorbed candidate
    records the id of the candidate that absorbed it and the overlap reason.
    """
    ordered = sorted(candidates, key=lambda item: item.score, reverse=True)
    kept: list[Candidate] = []
    absorbed: list[Candidate] = []
    for candidate in ordered:
        absorber: Candidate | None = None
        reason = ""
        for kept_candidate in kept:
            inter = candidate.box.intersection(kept_candidate.box)
            if inter is None:
                continue
            iou = inter.area / (candidate.box.area + kept_candidate.box.area - inter.area)
            overlap_small = inter.area / max(1, min(candidate.box.area, kept_candidate.box.area))
            if iou >= config.dedup_iou or overlap_small >= config.dedup_containment:
                absorber = kept_candidate
                reason = (
                    f"overlap with {kept_candidate.candidate_id}: "
                    f"iou={iou:.3f}, overlap_of_smaller={overlap_small:.3f}"
                )
                break
        if absorber is not None:
            candidate.absorbed_by = absorber.candidate_id
            candidate.absorption_reason = reason
            absorber.absorbed.append(
                {
                    "candidate_id": candidate.candidate_id,
                    "score": round(candidate.score, 6),
                    "reason": reason,
                }
            )
            absorbed.append(candidate)
        else:
            kept.append(candidate)
    for rank, candidate in enumerate(kept, start=1):
        candidate.rank = rank
    return kept, absorbed
