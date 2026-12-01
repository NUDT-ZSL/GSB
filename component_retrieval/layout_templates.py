"""Canonical layout intents shared by query parsing and sample generation."""

from __future__ import annotations

from .models import LayoutElement


COMPONENT_TYPES = (
    "card",
    "button",
    "list_item",
    "banner",
    "dialog",
    "form",
    "table",
    "tab",
    "menu",
    "alert",
    "avatar",
    "badge",
)


def template_elements(
    component_type: str,
    orientation: str = "horizontal",
    subtitle: bool = True,
) -> tuple[LayoutElement, ...]:
    """Return a deterministic layout template for a component type."""
    if component_type == "card":
        if orientation == "vertical":
            boxes = [
                ("surface", (0.02, 0.08, 0.96, 0.84)),
                ("title", (0.12, 0.18, 0.66, 0.16)),
                ("subtitle", (0.12, 0.39, 0.56, 0.12)),
                ("icon", (0.72, 0.56, 0.18, 0.28)),
            ]
        else:
            boxes = [
                ("surface", (0.02, 0.08, 0.96, 0.84)),
                ("title", (0.12, 0.22, 0.48, 0.17)),
                ("subtitle", (0.12, 0.48, 0.42, 0.12)),
                ("icon", (0.75, 0.30, 0.17, 0.30)),
            ]
        if not subtitle:
            boxes = [box for box in boxes if box[0] != "subtitle"]
            boxes[2] = ("icon", (0.71, 0.34, 0.19, 0.34))
        return tuple(LayoutElement(role, box) for role, box in boxes)
    if component_type == "button":
        return (
            LayoutElement("surface", (0.18, 0.22, 0.64, 0.56)),
            LayoutElement("label", (0.31, 0.39, 0.38, 0.18)),
        )
    if component_type == "list_item":
        if orientation == "vertical":
            boxes = [
                ("surface", (0.06, 0.08, 0.88, 0.84)),
                ("icon", (0.40, 0.14, 0.20, 0.30)),
                ("title", (0.18, 0.48, 0.64, 0.14)),
                ("subtitle", (0.22, 0.66, 0.56, 0.10)),
            ]
        else:
            boxes = [
                ("surface", (0.06, 0.12, 0.88, 0.76)),
                ("icon", (0.10, 0.28, 0.16, 0.44)),
                ("title", (0.32, 0.30, 0.52, 0.16)),
                ("subtitle", (0.32, 0.54, 0.44, 0.10)),
            ]
        if not subtitle:
            boxes = [box for box in boxes if box[0] != "subtitle"]
            boxes[1] = ("icon", (0.10, 0.31, 0.16, 0.38))
            boxes[2] = ("title", (0.32, 0.40, 0.52, 0.18))
        return tuple(LayoutElement(role, box) for role, box in boxes)
    if component_type in ("banner", "alert"):
        if orientation == "vertical":
            boxes = [
                ("surface", (0.02, 0.06, 0.96, 0.88)),
                ("icon", (0.40, 0.13, 0.20, 0.27)),
                ("title", (0.16, 0.47, 0.68, 0.15)),
                ("subtitle", (0.22, 0.67, 0.56, 0.10)),
            ]
        else:
            boxes = [
                ("surface", (0.02, 0.16, 0.96, 0.68)),
                ("icon", (0.08, 0.29, 0.18, 0.34)),
                ("title", (0.31, 0.28, 0.48, 0.16)),
                ("subtitle", (0.31, 0.51, 0.48, 0.10)),
            ]
        if not subtitle:
            boxes = [box for box in boxes if box[0] != "subtitle"]
            boxes[2] = ("title", (0.31, 0.39, 0.52, 0.18))
        return tuple(LayoutElement(role, box) for role, box in boxes)
    if component_type == "dialog":
        return (
            LayoutElement("surface", (0.12, 0.08, 0.76, 0.84)),
            LayoutElement("title", (0.19, 0.16, 0.45, 0.13)),
            LayoutElement("body", (0.19, 0.35, 0.62, 0.30)),
            LayoutElement("button", (0.62, 0.72, 0.20, 0.12)),
        )
    if component_type == "form":
        return (
            LayoutElement("surface", (0.08, 0.06, 0.84, 0.88)),
            LayoutElement("label", (0.16, 0.15, 0.28, 0.09)),
            LayoutElement("control", (0.16, 0.27, 0.68, 0.18)),
            LayoutElement("button", (0.58, 0.68, 0.26, 0.14)),
        )
    if component_type == "table":
        return (
            LayoutElement("surface", (0.04, 0.08, 0.92, 0.84)),
            LayoutElement("header", (0.08, 0.16, 0.84, 0.15)),
            LayoutElement("row_a", (0.08, 0.38, 0.84, 0.14)),
            LayoutElement("row_b", (0.08, 0.59, 0.84, 0.14)),
        )
    if component_type == "tab":
        return (
            LayoutElement("surface", (0.05, 0.24, 0.90, 0.58)),
            LayoutElement("active_tab", (0.10, 0.16, 0.24, 0.16)),
            LayoutElement("tab_a", (0.37, 0.16, 0.22, 0.15)),
            LayoutElement("tab_b", (0.63, 0.16, 0.22, 0.15)),
        )
    if component_type == "menu":
        return (
            LayoutElement("surface", (0.24, 0.06, 0.52, 0.88)),
            LayoutElement("item_a", (0.30, 0.15, 0.40, 0.16)),
            LayoutElement("item_b", (0.30, 0.38, 0.40, 0.15)),
            LayoutElement("item_c", (0.30, 0.60, 0.40, 0.15)),
        )
    if component_type == "avatar":
        return (
            LayoutElement("media", (0.31, 0.08, 0.38, 0.62)),
            LayoutElement("title", (0.28, 0.77, 0.44, 0.11)),
        )
    if component_type == "badge":
        return (
            LayoutElement("surface", (0.28, 0.32, 0.44, 0.34)),
            LayoutElement("label", (0.35, 0.42, 0.30, 0.13)),
        )
    if orientation == "vertical":
        return (
            LayoutElement("icon", (0.40, 0.10, 0.20, 0.28)),
            LayoutElement("text", (0.18, 0.47, 0.64, 0.36)),
        )
    return (
        LayoutElement("icon", (0.08, 0.28, 0.20, 0.40)),
        LayoutElement("text", (0.34, 0.25, 0.58, 0.50)),
    )
