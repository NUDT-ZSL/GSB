"""Mutual-exclusion arbitration between seal and signature candidates.

Class-specific heatmaps can still light up the wrong structure (a long
signature line can resemble a seal ring at low resolution, and a seal circle
contains strong edges).  Each candidate is therefore scored with explicit
shape evidence -- aspect ratio, area/size priors, edge density, horizontal
edge dominance, long horizontal runs and circle-perimeter response -- and
may be reclassified.  Remaining cross-class overlaps are flagged as conflicts
for manual confirmation instead of being silently merged.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .candidates import Candidate, deduplicate_candidates
from .config import Config


@dataclass
class ConflictPair:
    seal_candidate_id: str
    signature_candidate_id: str
    iou: float
    overlap_of_smaller: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "seal_candidate_id": self.seal_candidate_id,
            "signature_candidate_id": self.signature_candidate_id,
            "iou": round(self.iou, 4),
            "overlap_of_smaller": round(self.overlap_of_smaller, 4),
        }


@dataclass
class ArbitrationResult:
    seal_candidates: list[Candidate]
    signature_candidates: list[Candidate]
    conflicts: list[ConflictPair] = field(default_factory=list)
    reclassified: list[dict[str, str]] = field(default_factory=list)

    @property
    def has_conflict(self) -> bool:
        return bool(self.conflicts)

    def representative(self, class_name: str) -> Candidate | None:
        candidates = (
            self.seal_candidates if class_name == "seal" else self.signature_candidates
        )
        return candidates[0] if candidates else None


def _range_fit(value: float, low: float, high: float, decay: float) -> float:
    if low <= value <= high:
        return 1.0
    if value < low:
        return max(0.0, 1.0 - (low - value) / max(decay, 1e-6))
    return max(0.0, 1.0 - (value - high) / max(decay, 1e-6))


def shape_votes(candidate: Candidate, config: Config) -> tuple[float, float]:
    """Return ``(seal_shape_vote, signature_shape_vote)`` in [0, 1]."""
    evidence = candidate.evidence
    box = candidate.box
    aspect = float(evidence.get("aspect", box.width / max(box.height, 1)))
    edge_density = float(evidence.get("edge_density", 0.0))
    h_dom = float(evidence.get("horizontal_dominance", 1.0))
    long_run = float(evidence.get("long_run_ratio", 0.0))
    circle = float(evidence.get("circle_score", 0.0))

    seal_aspect = _range_fit(aspect, *config.seal_aspect_range, decay=0.22)
    diameter = max(box.width, box.height)
    seal_size = _range_fit(diameter, *config.seal_diameter_range, decay=28)
    edge_compact = min(1.0, edge_density / 0.22)
    seal_vote = (
        0.30 * seal_aspect
        + 0.25 * seal_size
        + 0.30 * circle
        + 0.15 * edge_compact
    )

    sig_aspect = _range_fit(aspect, *config.signature_aspect_range, decay=1.2)
    sig_width = _range_fit(box.width, *config.signature_width_range, decay=60)
    sig_height = _range_fit(box.height, *config.signature_height_range, decay=45)
    horizontal_bias = max(0.0, min(1.0, (h_dom - 1.0) / 1.6))
    long_line = max(0.0, min(1.0, long_run / 0.55))
    sig_vote = (
        0.25 * sig_aspect
        + 0.15 * sig_width
        + 0.15 * sig_height
        + 0.25 * horizontal_bias
        + 0.20 * long_line
    )
    return float(max(0.0, min(1.0, seal_vote))), float(max(0.0, min(1.0, sig_vote)))


def arbitrate(
    seal_candidates: list[Candidate],
    signature_candidates: list[Candidate],
    config: Config,
    *,
    reassign_margin: float = 0.18,
) -> ArbitrationResult:
    """Apply shape arbitration, reclassification, re-dedup and conflict check."""
    reclassified: list[dict[str, str]] = []

    for candidate in [*seal_candidates, *signature_candidates]:
        seal_vote, sig_vote = shape_votes(candidate, config)
        shape_class = "seal" if seal_vote >= sig_vote else "signature"
        margin = abs(seal_vote - sig_vote)
        heat_class = candidate.class_name
        candidate.evidence["shape_vote_seal"] = round(seal_vote, 4)
        candidate.evidence["shape_vote_signature"] = round(sig_vote, 4)
        candidate.evidence["shape_class"] = shape_class

        if shape_class != heat_class and margin >= reassign_margin:
            candidate.final_class = shape_class
            candidate.reclassified_from = heat_class
            reclassified.append(
                {
                    "candidate_id": candidate.candidate_id,
                    "from_class": heat_class,
                    "to_class": shape_class,
                    "seal_vote": round(seal_vote, 4),
                    "signature_vote": round(sig_vote, 4),
                }
            )
        else:
            candidate.final_class = heat_class

        candidate.source_basis = (
            f"heatmap_class={heat_class} peak={candidate.peak:.3f}; "
            f"shape_votes seal={seal_vote:.2f}/signature={sig_vote:.2f}; "
            f"aspect={candidate.evidence.get('aspect')}, "
            f"area={candidate.box.area}, edge_density={candidate.evidence.get('edge_density')}, "
            f"h_dominance={candidate.evidence.get('horizontal_dominance')}, "
            f"circle_score={candidate.evidence.get('circle_score')}, "
            f"long_run_ratio={candidate.evidence.get('long_run_ratio')}; "
            f"decision={'reclassified' if candidate.reclassified_from else 'heatmap_confirmed'}"
        )

    final_seal = [c for c in seal_candidates if c.final_class == "seal"]
    final_sig = [c for c in signature_candidates if c.final_class == "signature"]
    final_seal_other = [c for c in seal_candidates if c.final_class != "seal"]
    final_sig_other = [c for c in signature_candidates if c.final_class != "signature"]
    final_seal.extend(final_sig_other)
    final_sig.extend(final_seal_other)

    final_seal, seal_absorbed = deduplicate_candidates(final_seal, config)
    final_sig, sig_absorbed = deduplicate_candidates(final_sig, config)

    conflicts: list[ConflictPair] = []
    for seal_cand in final_seal:
        for sig_cand in final_sig:
            inter = seal_cand.box.intersection(sig_cand.box)
            if inter is None:
                continue
            iou = inter.area / (
                seal_cand.box.area + sig_cand.box.area - inter.area
            )
            overlap_small = inter.area / max(
                1, min(seal_cand.box.area, sig_cand.box.area)
            )
            if iou >= config.conflict_iou or overlap_small >= config.conflict_containment:
                seal_cand.conflict = True
                sig_cand.conflict = True
                conflicts.append(
                    ConflictPair(
                        seal_candidate_id=seal_cand.candidate_id,
                        signature_candidate_id=sig_cand.candidate_id,
                        iou=iou,
                        overlap_of_smaller=overlap_small,
                    )
                )

    final_seal.sort(key=lambda c: c.score, reverse=True)
    final_sig.sort(key=lambda c: c.score, reverse=True)
    for rank, candidate in enumerate(final_seal, start=1):
        candidate.rank = rank
    for rank, candidate in enumerate(final_sig, start=1):
        candidate.rank = rank

    return ArbitrationResult(
        seal_candidates=final_seal,
        signature_candidates=final_sig,
        conflicts=conflicts,
        reclassified=reclassified,
    )
