"""Translation- and mild-scale-tolerant sequence layout distance."""

from __future__ import annotations

import math
from typing import Any, Iterable

from .models import Component, LayoutElement, LayoutRecord


ROLE_FAMILIES = {
    "background": "surface",
    "surface": "surface",
    "container": "surface",
    "icon": "icon",
    "glyph": "icon",
    "image": "media",
    "media": "media",
    "title": "text",
    "heading": "text",
    "text": "text",
    "subtitle": "text",
    "body": "text",
    "label": "text",
    "button": "control",
    "control": "control",
    "badge": "ornament",
    "divider": "ornament",
}


def role_family(role: str) -> str:
    return ROLE_FAMILIES.get(role.lower(), "other")


def normalize_layout(layout: LayoutRecord) -> list[dict[str, Any]]:
    """Sort elements by area descending and centre/scale-normalise geometry.

    The union bounding box is used as a frame. Subtracting its centre makes an
    overall translation disappear; dividing by its span makes a mild overall
    scale change largely disappear. Element order by area remains stable.
    """
    if not layout.elements:
        return []
    elements = sorted(layout.elements, key=lambda item: (-item.area, item.role))
    min_x = min(element.bbox[0] for element in elements)
    min_y = min(element.bbox[1] for element in elements)
    max_x = max(element.bbox[0] + element.bbox[2] for element in elements)
    max_y = max(element.bbox[1] + element.bbox[3] for element in elements)
    span_x = max(max_x - min_x, 1e-6)
    span_y = max(max_y - min_y, 1e-6)
    centre_x = (min_x + max_x) / 2.0
    centre_y = (min_y + max_y) / 2.0
    normalized = []
    for element in elements:
        x, y, width, height = element.bbox
        cx = (x + width / 2.0 - centre_x) / span_x
        cy = (y + height / 2.0 - centre_y) / span_y
        normalized.append(
            {
                "role": element.role,
                "family": role_family(element.role),
                "bbox": tuple(element.bbox),
                "area": element.area,
                "centre": (cx, cy),
                "size": (width / span_x, height / span_y),
            }
        )
    return normalized


def layout_distance(
    left: LayoutRecord | Iterable[LayoutElement],
    right: LayoutRecord | Iterable[LayoutElement],
) -> float:
    """Return a non-negative distance in [0, roughly 3].

    Corresponding elements are aligned by descending area, then compared by
    normalised centre offset, normalised size, and role-family mismatch. This
    makes left-icon/right-text very different from top-icon/bottom-text while
    identical layouts shifted by a constant vector stay close.
    """
    left_elements = _as_elements(left)
    right_elements = _as_elements(right)
    if not left_elements or not right_elements:
        return 1.0
    left_norm = normalize_layout(LayoutRecord("left", tuple(left_elements)))
    right_norm = normalize_layout(LayoutRecord("right", tuple(right_elements)))
    count = max(len(left_norm), len(right_norm))
    total = 0.0
    for index in range(count):
        if index >= len(left_norm) or index >= len(right_norm):
            total += 0.75
            continue
        item_left = left_norm[index]
        item_right = right_norm[index]
        position = math.dist(item_left["centre"], item_right["centre"])
        size = abs(item_left["size"][0] - item_right["size"][0]) + abs(
            item_left["size"][1] - item_right["size"][1]
        )
        area = abs(item_left["area"] - item_right["area"])
        role_penalty = (
            0.0
            if item_left["family"] == item_right["family"]
            else 0.35
        )
        total += (
            0.46 * position
            + 0.30 * min(size, 1.5)
            + 0.14 * min(area, 1.0)
            + role_penalty
        )
    return total / count


def layout_similarity(
    left: LayoutRecord | Iterable[LayoutElement],
    right: LayoutRecord | Iterable[LayoutElement],
) -> float:
    distance = layout_distance(left, right)
    return float(math.exp(-2.4 * distance))


def _as_elements(
    value: LayoutRecord | Iterable[LayoutElement],
) -> list[LayoutElement]:
    if isinstance(value, LayoutRecord):
        return list(value.elements)
    return list(value)


class LayoutIndex:
    def __init__(self, components: Iterable[Component]) -> None:
        self.components = list(components)
        self.normalized = {
            component.component_id: normalize_layout(component.layout)
            for component in self.components
        }

    def search(
        self, target: Iterable[LayoutElement] | LayoutRecord, limit: int
    ) -> dict[str, Any]:
        target_elements = _as_elements(target)
        if not target_elements:
            return {
                "hits": [],
                "distance_definition": _distance_definition(),
                "target_normalized": [],
            }
        scored = []
        for component in self.components:
            distance = layout_distance(target_elements, component.layout)
            scored.append((component.component_id, distance))
        scored.sort(key=lambda pair: (pair[1], pair[0]))
        hits = []
        for rank, (component_id, distance) in enumerate(scored[:limit], start=1):
            hits.append(
                {
                    "component_id": component_id,
                    "score": round(layout_similarity_from_distance(distance), 6),
                    "evidence": {
                        "distance": round(distance, 6),
                        "target_order": [
                            item["role"] for item in normalize_layout(
                                LayoutRecord("target", tuple(target_elements))
                            )
                        ],
                        "candidate_order": [
                            item["role"]
                            for item in self.normalized[component_id]
                        ],
                    },
                }
            )
        return {
            "hits": hits,
            "distance_definition": _distance_definition(),
            "target_normalized": normalize_layout(
                LayoutRecord("target", tuple(target_elements))
            ),
        }


def layout_similarity_from_distance(distance: float) -> float:
    return float(math.exp(-2.4 * max(distance, 0.0)))


def _distance_definition() -> dict[str, Any]:
    return {
        "sort": "element area descending",
        "translation_invariance": "subtract union-bounding-box centre",
        "scale_tolerance": "divide centre/size by union span",
        "terms": {
            "centre_position": 0.46,
            "size_delta": 0.30,
            "area_delta": 0.14,
            "role_family_mismatch": 0.35,
        },
        "similarity": "exp(-2.4 * distance)",
    }
