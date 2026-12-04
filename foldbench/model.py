"""Spec data model helpers.

The dieline document is a plain JSON-serializable dict with this shape::

    {
      "schema": "foldbench.spec/1",
      "generator": "foldbench-generator/1",
      "seed": 20261205,
      "canvas": {"width": 1800, "height": 1240, "background": "#f6f1e7"},
      "panels": [{"id": "P0", "name": "前面板", "role": "body",
                  "bbox": [x0,y0,x1,y1], "width": 280, "height": 600,
                  "edges": {"left": null, "right": "C_V01", ...},
                  "base_crease_id": "C_V01"}],
      "creases": [{"id": "C_V01", "kind": "vertical", "p0": [x,y], "p1": [x,y],
                   "fold_angle_deg": 90.0, "adjacent_panels": ["P0","P1"]}],
      "art_regions": [{"id": "ART_CROSS", "kind": "cross_crease",
                       "shape": {...}, "bbox": [...], "color": [...],
                       "anchor": [x,y], "nominal_anchor": [x,y],
                       "crosses": ["C_V01"], "label": "..."}],
      "marks": [{"id": "M_P0_1", "panel_id": "P0", "xy": [x,y],
                 "nominal_xy": [x,y], "truth_uv": [u,v],
                 "expected_residual_px": 0.0, "kind": "reg"}]
      "ground_truth": {...}
    }
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any, Dict, Optional

from PIL import Image

from . import SCHEMA_VERSION


def load_spec(path: str) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as handle:
        spec = json.load(handle)
    spec.setdefault("schema", SCHEMA_VERSION)
    return spec


def save_spec(spec: Dict[str, Any], path: str) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(spec, handle, ensure_ascii=False, indent=2, sort_keys=False)


def find_by_id(items, item_id):
    for item in items or []:
        if str(item.get("id")) == str(item_id):
            return item
    return None


def find_crease(spec: Dict[str, Any], crease_id: str) -> Optional[Dict[str, Any]]:
    return find_by_id(spec.get("creases", []), crease_id)


def find_panel(spec: Dict[str, Any], panel_id: str) -> Optional[Dict[str, Any]]:
    return find_by_id(spec.get("panels", []), panel_id)


def find_region(spec: Dict[str, Any], region_id: str) -> Optional[Dict[str, Any]]:
    return find_by_id(spec.get("art_regions", []), region_id)


def image_to_rgba_array(image: Image.Image):
    import numpy as np
    return np.asarray(image.convert("RGBA"), dtype=np.uint8)


@dataclass
class Project:
    """A loaded/generated workbench project: spec + flat artwork image."""

    cfg: Dict[str, Any]
    spec: Dict[str, Any]
    image: Image.Image
    source_dir: Optional[str] = None
    source_kind: str = "generated"

    @property
    def image_array(self):
        return image_to_rgba_array(self.image)
