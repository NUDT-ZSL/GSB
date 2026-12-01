"""Glyph draft loading and the per-character / per-stroke inventory."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from . import geometry as geo
from .io_utils import load_json


@dataclass
class Contour:
    index: int
    contour_id: str
    points: np.ndarray  # Nx2, implicit closed ring
    declared_closed: bool
    explicit_endpoint: bool

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        return geo.bbox_of(self.points)


@dataclass
class Stroke:
    stroke_id: str
    name: str
    kind: str
    order: int
    contour_range: tuple[int, int]  # inclusive contour indices
    contours: list[Contour] = field(default_factory=list)

    @property
    def contour_indices(self) -> list[int]:
        return list(range(self.contour_range[0], self.contour_range[1] + 1))

    def all_points(self) -> np.ndarray:
        return np.vstack([c.points for c in self.contours]) if self.contours else np.zeros((0, 2))

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        return geo.bbox_union([c.bbox for c in self.contours])


@dataclass
class Glyph:
    char: str
    advance_pt: float
    origin: tuple[float, float]
    contours: list[Contour]
    strokes: list[Stroke]
    raw: dict[str, Any]

    def stroke(self, stroke_id: str) -> Stroke | None:
        for stroke in self.strokes:
            if stroke.stroke_id == stroke_id:
                return stroke
        return None

    def stroke_by_order(self, order: int) -> Stroke | None:
        for stroke in self.strokes:
            if stroke.order == order:
                return stroke
        return None


@dataclass
class KerningTable:
    raw: dict[str, Any]
    global_safe_gap_pt: float
    stroke_safe_gap_pt: float
    char_safe_gap_pt: float
    glyph_advances_pt: dict[str, float]
    pair_kerning_pt: dict[tuple[str, str], float]
    stroke_pair_safe_gap_pt: dict[str, float]

    def advance_for(self, char: str, fallback: float) -> float:
        return float(self.glyph_advances_pt.get(char, fallback))

    def pair_kern(self, a: str, b: str) -> float:
        if (a, b) in self.pair_kerning_pt:
            return self.pair_kerning_pt[(a, b)]
        if (b, a) in self.pair_kerning_pt:
            return self.pair_kerning_pt[(b, a)]
        return 0.0

    def safe_gap_for_stroke_pair(self, char: str, stroke_a: str, stroke_b: str) -> float:
        key_direct = f"{char}:{stroke_a}|{stroke_b}"
        key_reverse = f"{char}:{stroke_b}|{stroke_a}"
        if key_direct in self.stroke_pair_safe_gap_pt:
            return float(self.stroke_pair_safe_gap_pt[key_direct])
        if key_reverse in self.stroke_pair_safe_gap_pt:
            return float(self.stroke_pair_safe_gap_pt[key_reverse])
        by_char = self.raw.get("stroke_safe_gap_by_char_pt", {})
        if char in by_char:
            return float(by_char[char])
        return self.stroke_safe_gap_pt


@dataclass
class Draft:
    path: Path
    raw: dict[str, Any]
    library: str
    units: str
    kerning: KerningTable
    glyphs: list[Glyph]

    def glyph(self, char: str) -> Glyph | None:
        for glyph in self.glyphs:
            if glyph.char == char:
                return glyph
        return None

    @property
    def chars(self) -> list[str]:
        return [g.char for g in self.glyphs]


def _parse_kerning(raw: dict[str, Any]) -> KerningTable:
    table = raw.get("kerning_table", raw)  # allow the table at top level too
    advances = {str(k): float(v) for k, v in table.get("glyph_advances_pt", {}).items()}
    pair_kern: dict[tuple[str, str], float] = {}
    for item in table.get("pair_kerning_pt", []):
        pair_kern[(str(item["a"]), str(item["b"]))] = float(item.get("kern_pt", 0.0))
    pair_safe: dict[str, float] = {}
    for item in table.get("stroke_pair_safe_gap_pt", []):
        pair_safe[str(item["key"])] = float(item.get("safe_gap_pt", table.get("stroke_safe_gap_pt", 2.0)))
    return KerningTable(
        raw=table,
        global_safe_gap_pt=float(table.get("default_safe_gap_pt", table.get("stroke_safe_gap_pt", 2.0))),
        stroke_safe_gap_pt=float(table.get("stroke_safe_gap_pt", table.get("default_safe_gap_pt", 2.0))),
        char_safe_gap_pt=float(table.get("char_safe_gap_pt", 8.0)),
        glyph_advances_pt=advances,
        pair_kerning_pt=pair_kern,
        stroke_pair_safe_gap_pt=pair_safe,
    )


def load_draft(path: str | Path) -> Draft:
    path = Path(path)
    raw = load_json(path)
    if not isinstance(raw, dict) or "glyphs" not in raw:
        raise ValueError(f"draft {path} missing 'glyphs' list")
    kerning = _parse_kerning(raw)
    glyphs: list[Glyph] = []
    for g_raw in raw["glyphs"]:
        char = str(g_raw["char"])
        contours: list[Contour] = []
        for idx, c_raw in enumerate(g_raw.get("contours", [])):
            points, explicit = geo.normalize_ring(c_raw.get("points", []))
            contours.append(
                Contour(
                    index=idx,
                    contour_id=str(c_raw.get("contour_id", f"{char}-c{idx}")),
                    points=points,
                    declared_closed=bool(c_raw.get("closed", True)),
                    explicit_endpoint=explicit,
                )
            )
        strokes: list[Stroke] = []
        for s_raw in g_raw.get("stroke_intervals", []):
            if "contour_range" in s_raw:
                rng = s_raw["contour_range"]
                lo, hi = int(rng[0]), int(rng[1])
            else:
                indices = [int(i) for i in s_raw.get("contour_indices", [])]
                if not indices:
                    raise ValueError(f"stroke {s_raw.get('stroke_id')} has no contour range")
                lo, hi = min(indices), max(indices)
            if lo < 0 or hi >= len(contours) or lo > hi:
                raise ValueError(
                    f"glyph {char} stroke {s_raw.get('stroke_id')} contour_range [{lo},{hi}] "
                    f"out of range for {len(contours)} contours"
                )
            strokes.append(
                Stroke(
                    stroke_id=str(s_raw["stroke_id"]),
                    name=str(s_raw.get("name", s_raw["stroke_id"])),
                    kind=str(s_raw.get("kind", "")),
                    order=int(s_raw.get("order", len(strokes) + 1)),
                    contour_range=(lo, hi),
                    contours=[contours[i] for i in range(lo, hi + 1)],
                )
            )
        glyphs.append(
            Glyph(
                char=char,
                advance_pt=float(g_raw.get("advance_pt", kerning.advance_for(char, 100.0))),
                origin=tuple(g_raw.get("origin", [0.0, 0.0])) if isinstance(g_raw.get("origin"), (list, tuple)) else (0.0, 0.0),
                contours=contours,
                strokes=strokes,
                raw=g_raw,
            )
        )
    return Draft(
        path=path,
        raw=raw,
        library=str(raw.get("library", path.stem)),
        units=str(raw.get("units", "pt")),
        kerning=kerning,
        glyphs=glyphs,
    )


def _stroke_pair_distances(glyph: Glyph) -> list[dict[str, Any]]:
    pairs: list[dict[str, Any]] = []
    for i, sa in enumerate(glyph.strokes):
        for sb in glyph.strokes[i + 1 :]:
            best = float("inf")
            for ca in sa.contours:
                for cb in sb.contours:
                    best = min(best, geo.min_distance_between_rings(ca.points, cb.points))
            pairs.append(
                {
                    "a_stroke_id": sa.stroke_id,
                    "a_name": sa.name,
                    "b_stroke_id": sb.stroke_id,
                    "b_name": sb.name,
                    "min_distance_pt": round(best, 4),
                }
            )
    return pairs


def build_inventory(draft: Draft) -> dict[str, Any]:
    """Requirement 1 deliverable: intervals, bboxes, closure and spacing."""
    glyph_records: list[dict[str, Any]] = []
    for glyph in draft.glyphs:
        pairs = _stroke_pair_distances(glyph)
        nearest: dict[str, tuple[float, str]] = {}
        for pair in pairs:
            d = pair["min_distance_pt"]
            for sid, other in (
                (pair["a_stroke_id"], pair["b_stroke_id"]),
                (pair["b_stroke_id"], pair["a_stroke_id"]),
            ):
                if sid not in nearest or d < nearest[sid][0]:
                    nearest[sid] = (d, other)
        stroke_records: list[dict[str, Any]] = []
        for stroke in glyph.strokes:
            x0, y0, x1, y1 = stroke.bbox
            closed = all(geo.ring_is_closed(c.points) for c in stroke.contours)
            closure_kinds = [
                "explicit-repeated-endpoint" if c.explicit_endpoint else "implicit-closed-ring"
                for c in stroke.contours
            ]
            near = nearest.get(stroke.stroke_id)
            stroke_records.append(
                {
                    "stroke_id": stroke.stroke_id,
                    "name": stroke.name,
                    "kind": stroke.kind,
                    "order": stroke.order,
                    "contour_range": list(stroke.contour_range),
                    "contour_indices": stroke.contour_indices,
                    "contour_ids": [c.contour_id for c in stroke.contours],
                    "n_contours": len(stroke.contours),
                    "n_points": int(sum(len(c.points) for c in stroke.contours)),
                    "bbox_pt": [round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4)],
                    "bbox_width_pt": round(x1 - x0, 4),
                    "bbox_height_pt": round(y1 - y0, 4),
                    "closed": closed,
                    "closure": closure_kinds[0] if len(closure_kinds) == 1 else closure_kinds,
                    "min_spacing_to_other_strokes_pt": round(near[0], 4) if near else None,
                    "nearest_stroke_id": near[1] if near else None,
                }
            )
        glyph_records.append(
            {
                "char": glyph.char,
                "advance_pt": glyph.advance_pt,
                "origin_pt": list(glyph.origin),
                "units": draft.units,
                "n_contours": len(glyph.contours),
                "n_strokes": len(glyph.strokes),
                "table_stroke_safe_gap_pt": draft.kerning.stroke_safe_gap_pt,
                "strokes": stroke_records,
                "stroke_pairs": pairs,
            }
        )
    return {
        "schema": "stroke-inventory/v1",
        "library": draft.library,
        "units": draft.units,
        "coordinate_origin": "glyph-baseline-reference-point",
        "coordinate_convention": "x-right-y-up; 1 unit = 1 pt",
        "glyphs": glyph_records,
    }
