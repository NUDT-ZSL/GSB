"""Synthesis of the edited glyph with per-point provenance and spacing gate."""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any

import numpy as np

from . import geometry as geo
from .codes import spacing_error
from .draft import Glyph
from .generator import GenerationResult

SOURCE_ORIGINAL = "original"
SOURCE_REDRAWN = "redrawn"


@dataclass
class SynthesizedContour:
    contour_id: str
    stroke_id: str | None
    points: list[list[float]]
    point_sources: list[str]
    regenerated: bool
    source_contour_index: int | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "contour_id": self.contour_id,
            "stroke_id": self.stroke_id,
            "regenerated": self.regenerated,
            "source_contour_index": self.source_contour_index,
            "n_points": len(self.points),
            "point_sources": self.point_sources,
            "points": self.points,
        }


@dataclass
class SynthesizedGlyph:
    char: str
    advance_pt: float
    contours: list[SynthesizedContour]
    target_stroke_id: str
    replaced_contour_indices: list[int]

    def to_dict(self) -> dict[str, Any]:
        return {
            "char": self.char,
            "advance_pt": self.advance_pt,
            "target_stroke_id": self.target_stroke_id,
            "replaced_contour_indices": self.replaced_contour_indices,
            "contours": [c.to_dict() for c in self.contours],
        }

    def redrawn_points(self) -> np.ndarray:
        for contour in self.contours:
            if contour.regenerated:
                return np.asarray(contour.points, dtype=float)
        return np.zeros((0, 2))


def synthesize_glyph(
    glyph: Glyph,
    target_stroke_id: str,
    generation: GenerationResult,
) -> SynthesizedGlyph:
    """Replace exactly the target stroke's contour interval.

    Every other contour is copied verbatim (same vertex order and coordinates)
    and tagged ``original``; the regenerated ring is tagged ``redrawn``.
    """
    stroke = glyph.stroke(target_stroke_id)
    if stroke is None:
        raise KeyError(f"stroke {target_stroke_id} not found in glyph {glyph.char}")
    target_indices = set(stroke.contour_indices)

    synth_contours: list[SynthesizedContour] = []
    for contour in glyph.contours:
        if contour.index in target_indices:
            # The stroke interval is regenerated as one closed ring.  For the
            # supported draft contract each interval contains one contour; if
            # an interval spans several contours they are all replaced by the
            # single generated stroke outline.
            if contour.index != stroke.contour_range[0]:
                continue
            points = np.round(generation.points, 6).tolist()
            synth_contours.append(
                SynthesizedContour(
                    contour_id=contour.contour_id,
                    stroke_id=stroke.stroke_id,
                    points=points,
                    point_sources=[SOURCE_REDRAWN] * len(points),
                    regenerated=True,
                    source_contour_index=contour.index,
                )
            )
        else:
            points = contour.points.tolist()
            synth_contours.append(
                SynthesizedContour(
                    contour_id=contour.contour_id,
                    stroke_id=_stroke_id_of_contour(glyph, contour.index),
                    points=points,
                    point_sources=[SOURCE_ORIGINAL] * len(points),
                    regenerated=False,
                    source_contour_index=contour.index,
                )
            )
    return SynthesizedGlyph(
        char=glyph.char,
        advance_pt=glyph.advance_pt,
        contours=synth_contours,
        target_stroke_id=target_stroke_id,
        replaced_contour_indices=stroke.contour_indices,
    )


def _stroke_id_of_contour(glyph: Glyph, contour_index: int) -> str | None:
    for stroke in glyph.strokes:
        if contour_index in stroke.contour_indices:
            return stroke.stroke_id
    return None


def audit_immutability(glyph: Glyph, synth: SynthesizedGlyph) -> dict[str, Any]:
    """Prove that every non-target contour is point-for-point unchanged."""
    target_indices = set(synth.replaced_contour_indices)
    contour_by_id = {c.contour_id: c for c in glyph.contours}
    checks: list[dict[str, Any]] = []
    all_unchanged = True
    original_point_total = 0
    for sc in synth.contours:
        if sc.regenerated:
            checks.append(
                {
                    "contour_id": sc.contour_id,
                    "role": "redrawn",
                    "n_points": len(sc.points),
                    "all_points_redrawn": all(s == SOURCE_REDRAWN for s in sc.point_sources),
                }
            )
            continue
        source = contour_by_id[sc.contour_id]
        draft_points = source.points
        synth_points = np.asarray(sc.points, dtype=float)
        exact = draft_points.shape == synth_points.shape and bool(np.array_equal(draft_points, synth_points))
        sources_ok = all(s == SOURCE_ORIGINAL for s in sc.point_sources)
        all_unchanged = all_unchanged and exact and sources_ok
        original_point_total += len(sc.points)
        checks.append(
            {
                "contour_id": sc.contour_id,
                "role": "original",
                "source_contour_index": sc.source_contour_index,
                "n_points": len(sc.points),
                "pointwise_equal_to_draft": exact,
                "all_points_marked_original": sources_ok,
            }
        )
    return {
        "scope": "all contour points outside the target stroke interval",
        "target_contour_indices": sorted(target_indices),
        "non_target_contours_preserved_exactly": bool(all_unchanged),
        "original_source_point_count": int(original_point_total),
        "checks": checks,
    }


def check_spacing(
    draft_glyph: Glyph,
    synth: SynthesizedGlyph,
    safe_gap_lookup,
) -> dict[str, Any]:
    """Reject the result if the redrawn stroke crowding a neighbour breaches
    the kerning-table safe spacing.

    ``safe_gap_lookup(char, stroke_a, stroke_b) -> float`` comes from the
    loaded kerning table.
    """
    redrawn = synth.redrawn_points()
    conflicts: list[dict[str, Any]] = []
    pair_records: list[dict[str, Any]] = []
    target_id = synth.target_stroke_id

    for sc in synth.contours:
        if sc.regenerated:
            continue
        neighbour_id = sc.stroke_id or sc.contour_id
        neighbour_points = np.asarray(sc.points, dtype=float)
        distance = geo.min_distance_between_rings(redrawn, neighbour_points)
        safe_gap = float(safe_gap_lookup(draft_glyph.char, target_id, neighbour_id))
        record = {
            "pair": [target_id, neighbour_id],
            "neighbour_contour_id": sc.contour_id,
            "min_distance_pt": round(distance, 4),
            "safe_gap_pt": round(safe_gap, 4),
            "violation": bool(distance < safe_gap - 1e-9),
        }
        pair_records.append(record)
        if record["violation"]:
            conflicts.append(record)

    baseline: dict[str, float] = {}
    target_stroke = draft_glyph.stroke(target_id)
    if target_stroke is not None:
        target_points = target_stroke.all_points()
        for stroke in draft_glyph.strokes:
            if stroke.stroke_id == target_id:
                continue
            best = min(
                geo.min_distance_between_rings(tc.points, nc.points)
                for tc in target_stroke.contours
                for nc in stroke.contours
            )
            baseline[stroke.stroke_id] = round(best, 4)

    result = {
        "checked_pairs": pair_records,
        "baseline_min_distance_pt": baseline,
        "conflicts": conflicts,
        "spacing_ok": not conflicts,
    }
    if conflicts:
        raise spacing_error(
            f"重绘笔画 {target_id} 与相邻笔画的最小间距低于字距表安全间距",
            target_char=draft_glyph.char,
            target_stroke_id=target_id,
            safe_gap_policy="kerning_table",
            conflict_pairs=[
                {
                    "pair": c["pair"],
                    "min_distance_pt": c["min_distance_pt"],
                    "safe_gap_pt": c["safe_gap_pt"],
                }
                for c in conflicts
            ],
            spacing_check=result,
        )
    return result


def deep_copy_synth(synth: SynthesizedGlyph) -> SynthesizedGlyph:
    return copy.deepcopy(synth)
