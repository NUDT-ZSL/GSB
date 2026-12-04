"""Pure spec mutation helpers used by the UI and the acceptance checks.

Mutating a crease coordinate also re-derives the adjacent panel analytic
boundaries (that is how "改折痕与拼版尺寸" propagates into panel sizes).
Art-position edits move shape geometry + anchor but keep the generator
``nominal_anchor`` baseline fixed, so the resulting offset is measurable.
"""
from __future__ import annotations

import copy
from typing import Any, Dict, List, Tuple

from .model import find_crease, find_panel, find_region


def mutate_crease_coord(spec: Dict[str, Any], crease_id: str, new_coord: float) -> Dict[str, Any]:
    """Move a vertical crease to ``x=new_coord`` or a horizontal one to ``y``."""
    crease = find_crease(spec, crease_id)
    if crease is None:
        raise KeyError(f"unknown crease {crease_id}")
    kind = crease.get("kind")
    if kind == "vertical":
        old = float(crease["p0"][0])
        delta = float(new_coord) - old
        crease["p0"][0] = float(new_coord)
        crease["p1"][0] = float(new_coord)
        for panel in spec["panels"]:
            edges = panel.get("edges", {})
            bbox = panel["bbox"]
            if edges.get("right") == crease_id:
                bbox[2] = round(bbox[2] + delta, 3)
                panel["width"] = round(bbox[2] - bbox[0], 3)
            if edges.get("left") == crease_id:
                bbox[0] = round(bbox[0] + delta, 3)
                panel["width"] = round(bbox[2] - bbox[0], 3)
    elif kind == "horizontal":
        old = float(crease["p0"][1])
        delta = float(new_coord) - old
        crease["p0"][1] = float(new_coord)
        crease["p1"][1] = float(new_coord)
        for panel in spec["panels"]:
            edges = panel.get("edges", {})
            bbox = panel["bbox"]
            if edges.get("top") == crease_id:
                bbox[1] = round(bbox[1] + delta, 3)
                panel["height"] = round(bbox[3] - bbox[1], 3)
            if edges.get("bottom") == crease_id:
                bbox[3] = round(bbox[3] + delta, 3)
                panel["height"] = round(bbox[3] - bbox[1], 3)
    else:
        raise ValueError(f"unsupported crease kind {kind}")
    return {"type": "crease_coord", "entity_id": crease_id, "old": old,
            "new": float(new_coord), "delta": round(delta, 3)}


def mutate_crease_angle(spec: Dict[str, Any], crease_id: str, angle_deg: float) -> Dict[str, Any]:
    crease = find_crease(spec, crease_id)
    if crease is None:
        raise KeyError(f"unknown crease {crease_id}")
    old = float(crease.get("fold_angle_deg", 90.0))
    crease["fold_angle_deg"] = float(angle_deg)
    return {"type": "crease_angle", "entity_id": crease_id, "old": old,
            "new": float(angle_deg), "delta": round(float(angle_deg) - old, 3)}


def shift_art_region(spec: Dict[str, Any], region_id: str, dx: float, dy: float) -> Dict[str, Any]:
    """Translate a region's shape, bbox and actual anchor by (dx, dy)."""
    region = find_region(spec, region_id)
    if region is None:
        raise KeyError(f"unknown region {region_id}")
    dx, dy = float(dx), float(dy)
    shape = region["shape"]
    if shape.get("type") == "rect":
        shape["bbox"] = [shape["bbox"][0] + dx, shape["bbox"][1] + dy,
                         shape["bbox"][2] + dx, shape["bbox"][3] + dy]
    elif shape.get("type") == "ellipse":
        shape["cx"] += dx
        shape["cy"] += dy
    elif shape.get("type") == "polygon":
        shape["points"] = [[p[0] + dx, p[1] + dy] for p in shape["points"]]
    if "bbox" in region and region["bbox"]:
        region["bbox"] = [region["bbox"][0] + dx, region["bbox"][1] + dy,
                          region["bbox"][2] + dx, region["bbox"][3] + dy]
    if region.get("anchor"):
        region["anchor"] = [region["anchor"][0] + dx, region["anchor"][1] + dy]
    return {"type": "art_shift", "entity_id": region_id, "dx": dx, "dy": dy}


def copy_spec(spec: Dict[str, Any]) -> Dict[str, Any]:
    return copy.deepcopy(spec)


def crease_coordinate(crease: Dict[str, Any]) -> float:
    return float(crease["p0"][0] if crease.get("kind") == "vertical" else crease["p0"][1])
