"""Form-row clustering, label binding and same-row grouping."""

from __future__ import annotations

from typing import Any

import numpy as np

from .candidates import ImageContext
from .geometry import Box, clamp, median, overlap_1d
from .imaging import color_distance, connected_components


def _box_xywh(box: Box) -> list[int]:
    x1, y1, x2, y2 = box
    return [int(x1), int(y1), int(x2 - x1), int(y2 - y1)]


def detect_text_labels(
    ctx: ImageContext,
    control_boxes: list[Box],
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    """Group small glyph components into conservative text-line boxes."""
    contrast = color_distance(ctx.rgb, ctx.background) >= max(
        24.0, float(config["thresholds"]["contrast_floor"]) * 1.45
    )
    labels_mask = np.zeros_like(contrast)
    for x1, y1, x2, y2 in control_boxes:
        pad = 3
        labels_mask[max(0, y1 - pad) : min(ctx.height, y2 + pad), max(0, x1 - pad) : min(ctx.width, x2 + pad)] = True
    _, components = connected_components(contrast & ~labels_mask, connectivity=8)
    glyphs: list[dict[str, Any]] = []
    max_height = max(8, int(ctx.height * 0.042))
    for component in components:
        x1, y1, x2, y2 = component.bbox
        w, h = x2 - x1, y2 - y1
        if h < 4 or h > max_height or w > ctx.width * 0.24:
            continue
        if component.area < 3 or w > h * 5.5:
            continue
        glyphs.append({"bbox": component.bbox, "cx": (x1 + x2) / 2.0, "cy": (y1 + y2) / 2.0})
    if not glyphs:
        return []
    glyphs.sort(key=lambda item: (item["bbox"][1], item["bbox"][0]))
    lines: list[list[dict[str, Any]]] = []
    for glyph in glyphs:
        placed = False
        for line in lines:
            last = line[-1]
            heights = [item["bbox"][3] - item["bbox"][1] for item in line[-3:]]
            reference_h = median(heights, 12.0)
            vertical = abs(glyph["cy"] - last["cy"]) <= max(3.0, reference_h * 0.55)
            gap = glyph["bbox"][0] - last["bbox"][2]
            horizontal = -2 <= gap <= max(8.0, reference_h * 0.95)
            if vertical and horizontal:
                line.append(glyph)
                placed = True
                break
        if not placed:
            lines.append([glyph])
    # Components are discovered by raster scan order, so a same-line glyph can
    # arrive out of x order. Merge compatible line fragments in a second pass.
    merged = True
    while merged:
        merged = False
        for left_index in range(len(lines)):
            if merged:
                break
            for right_index in range(left_index + 1, len(lines)):
                first, second = lines[left_index], lines[right_index]
                first_h = median([item["bbox"][3] - item["bbox"][1] for item in first], 12.0)
                second_h = median([item["bbox"][3] - item["bbox"][1] for item in second], 12.0)
                reference_h = max(first_h, second_h)
                first_cy = median([item["cy"] for item in first], 0.0)
                second_cy = median([item["cy"] for item in second], 0.0)
                if abs(first_cy - second_cy) > max(3.0, reference_h * 0.55):
                    continue
                first_x1 = min(item["bbox"][0] for item in first)
                first_x2 = max(item["bbox"][2] for item in first)
                second_x1 = min(item["bbox"][0] for item in second)
                second_x2 = max(item["bbox"][2] for item in second)
                gap = max(first_x1 - second_x2, second_x1 - first_x2)
                if gap <= max(8.0, reference_h * 0.95):
                    lines[left_index] = first + second
                    lines.pop(right_index)
                    merged = True
                    break
    labels: list[dict[str, Any]] = []
    for line in lines:
        x1 = min(item["bbox"][0] for item in line)
        y1 = min(item["bbox"][1] for item in line)
        x2 = max(item["bbox"][2] for item in line)
        y2 = max(item["bbox"][3] for item in line)
        w, h = x2 - x1, y2 - y1
        if w < 8 or h < 5 or w / float(max(1, h)) > 14.0:
            continue
        labels.append(
            {
                "bbox": [int(x1), int(y1), int(w), int(h)],
                "role": "label",
                "confidence": round(clamp(0.45 + 0.04 * min(len(line), 8)), 4),
                "glyph_count": len(line),
            }
        )
    labels.sort(key=lambda item: (item["bbox"][1], item["bbox"][0]))
    return labels


def build_rows_and_groups(
    controls: list[dict[str, Any]],
    labels: list[dict[str, Any]],
    image_width: int,
    image_height: int,
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    if not controls:
        return []
    tolerance_factor = float(config["thresholds"]["row_center_tolerance"])
    heights = [control["bbox"][3] for control in controls]
    base_height = median(heights, max(12.0, image_height * 0.03))
    tolerance = max(7.0, base_height * tolerance_factor)
    ordered = sorted(
        controls,
        key=lambda item: (item["bbox"][1] + item["bbox"][3] / 2.0, item["bbox"][0]),
    )
    clusters: list[list[dict[str, Any]]] = []
    for control in ordered:
        cy = control["bbox"][1] + control["bbox"][3] / 2.0
        best_index: int | None = None
        best_distance = float("inf")
        for index, cluster in enumerate(clusters):
            centers = [item["bbox"][1] + item["bbox"][3] / 2.0 for item in cluster]
            center_value = float(np.median(centers))
            distance = abs(cy - center_value)
            if distance <= tolerance and distance < best_distance:
                best_index = index
                best_distance = distance
        if best_index is None:
            clusters.append([control])
        else:
            clusters[best_index].append(control)
    clusters.sort(
        key=lambda cluster: float(
            np.median([item["bbox"][1] + item["bbox"][3] / 2.0 for item in cluster])
        )
    )
    used_labels: set[int] = set()
    rows: list[dict[str, Any]] = []
    for row_index, cluster in enumerate(clusters, start=1):
        cluster.sort(key=lambda item: item["bbox"][0])
        row_id = f"row_{row_index}"
        group_id = f"group_{row_index}"
        row_y1 = min(item["bbox"][1] for item in cluster)
        row_y2 = max(item["bbox"][1] + item["bbox"][3] for item in cluster)
        row_height = max(1, row_y2 - row_y1)
        row_labels: list[dict[str, Any]] = []
        for label_index, label in enumerate(labels):
            lx, ly, lw, lh = label["bbox"]
            label_cy = ly + lh / 2.0
            if not (row_y1 - row_height * 0.35 <= label_cy <= row_y2 + row_height * 0.35):
                continue
            overlaps_row = overlap_1d(ly, ly + lh, row_y1, row_y2) > 0
            if not overlaps_row:
                continue
            # Bind a label only to the nearest control immediately to its right.
            nearest: dict[str, Any] | None = None
            nearest_gap = float("inf")
            max_gap = max(35.0, base_height * 3.2)
            for control in cluster:
                cx = control["bbox"][0]
                gap = cx - (lx + lw)
                if -4 <= gap <= max_gap and gap < nearest_gap:
                    nearest = control
                    nearest_gap = float(gap)
            if nearest is None:
                continue
            label_copy = dict(label)
            label_copy["bound_control_id"] = nearest["id"]
            row_labels.append(label_copy)
            used_labels.add(label_index)
        for control in cluster:
            control["row_id"] = row_id
            control["group_id"] = group_id
            control["row_index"] = row_index
            control["column_index"] = cluster.index(control) + 1
            control["name"] = f"r{row_index:02d}_c{cluster.index(control) + 1:02d}"
        category_sequence = [control["category"] for control in cluster]
        elements: list[dict[str, Any]] = [
            {
                "kind": "control",
                "id": control["id"],
                "category": control["category"],
                "bbox": control["bbox"],
            }
            for control in cluster
        ]
        for label in row_labels:
            elements.append(
                {
                    "kind": "label",
                    "id": f"{row_id}_label_{len(elements) + 1}",
                    "category": "label",
                    "bbox": label["bbox"],
                    "bound_control_id": label["bound_control_id"],
                }
            )
        elements.sort(key=lambda item: (item["bbox"][0], item["bbox"][1]))
        token_sequence = [item["category"] for item in elements]
        bindings = [
            {
                "label_id": item["id"],
                "control_id": item["bound_control_id"],
                "relation": "label_to_control",
            }
            for item in elements
            if item["kind"] == "label"
        ]
        rows.append(
            {
                "id": row_id,
                "group_id": group_id,
                "bbox": [0, int(row_y1), int(image_width), int(row_height)],
                "center_y": round(row_y1 + row_height / 2.0, 3),
                "control_ids": [control["id"] for control in cluster],
                "category_sequence": category_sequence,
                "element_sequence": token_sequence,
                "labels": row_labels,
                "bindings": bindings,
                "elements": elements,
                "same_row_group": True,
            }
        )
    return rows
