from __future__ import annotations

from typing import Any


FDI_ORDER = ("17", "16", "15", "14", "13", "12", "11", "21", "22", "23", "24", "25", "26", "27")


def tooth_type(tooth_id: str) -> str:
    digit = tooth_id[-1]
    if digit in {"8", "7", "6"}:
        return "molar"
    if digit in {"5", "4"}:
        return "premolar"
    if digit == "3":
        return "canine"
    return "incisor"


def default_layout(canonical_width: int = 1600, canonical_height: int = 560) -> dict[str, Any]:
    margin = 76.0
    spacing = (canonical_width - 2.0 * margin) / (len(FDI_ORDER) - 1)
    centers = []
    for slot_index, tooth_id in enumerate(FDI_ORDER):
        centers.append(
            {
                "slot_index": slot_index,
                "tooth_id": tooth_id,
                "tooth_type": tooth_type(tooth_id),
                "center_x": round(margin + spacing * slot_index, 4),
                "center_y": 280.0,
            }
        )
    return {
        "kind": "arch_surface_2d",
        "canonical_width": canonical_width,
        "canonical_height": canonical_height,
        "gingival_axis": "negative_y",
        "occlusal_axis": "positive_y",
        "slot_spacing": round(spacing, 4),
        "nominal_half_width": round(spacing * 0.43, 4),
        "nominal_crown_y": [132.0, 414.0],
        "slots": centers,
    }


def slot_by_id(layout: dict[str, Any], tooth_id: str) -> dict[str, Any]:
    for slot in layout["slots"]:
        if slot["tooth_id"] == tooth_id:
            return slot
    raise KeyError(tooth_id)


def slot_by_index(layout: dict[str, Any], slot_index: int) -> dict[str, Any]:
    slots = layout["slots"]
    if slot_index < 0 or slot_index >= len(slots):
        raise IndexError(slot_index)
    return slots[slot_index]
