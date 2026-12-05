from __future__ import annotations

from typing import Any, Dict, List

import numpy as np


def build_diagnostic_items(result: Dict[str, Any]) -> List[Dict[str, Any]]:
    mesh = result["mesh"]
    vox = result["vox"]
    deviation = result["deviation"]
    actions_report = result["actions_report"]
    items: List[Dict[str, Any]] = []
    counter = 0

    def add(item: Dict[str, Any]) -> None:
        nonlocal counter
        counter += 1
        item["item_id"] = f"ITEM-{counter:03d}"
        items.append(item)

    for layer in result.get("sparse_layers", []):
        mask = vox.layer == layer
        center = np.mean(vox.centers[mask], axis=0) if np.any(mask) else np.array([0.0, 0.0, layer * result["cfg"]["layer_height"]])
        add(
            {
                "kind": "sparse",
                "label": f"稀疏层 L{layer}",
                "layer": int(layer),
                "segment_id": None,
                "component_id": None,
                "centroid": [float(v) for v in center],
                "radius": 0.85,
                "detail": {
                    "point_count": int(vox.layer_counts.get(int(layer), 0)),
                    "voxel_count": int(np.sum(vox.layer == layer)),
                    "filled_voxels": int(np.sum(vox.filled & (vox.layer == layer))),
                },
            }
        )

    for region in result.get("flip_regions", []):
        add(
            {
                "kind": "flip",
                "label": f"法线翻转 {region['region_id']} L{region['layer']}",
                "layer": int(region["layer"]),
                "segment_id": None,
                "component_id": None,
                "centroid": list(region["center"]),
                "radius": 0.55,
                "detail": region,
            }
        )

    tolerance = float(deviation.get("tolerance", result["cfg"].get("tolerance", 0.10)))
    for row in deviation.get("layer_summary", []):
        if not row.get("over_tolerance"):
            continue
        layer = int(row["layer"])
        layer_mask = mesh["vertex_layer"] == layer
        over_mask = layer_mask & (mesh["abs_distance"] > tolerance) if "abs_distance" in mesh else layer_mask
        center = np.mean(mesh["vertices"][over_mask], axis=0) if np.any(over_mask) else np.array([0.0, 0.0, row["layer_z"]])
        component_ids = sorted(set(str(value) for value in mesh["vertex_component"][over_mask]))
        segment_ids = sorted(set(str(value) for value in mesh["vertex_segment"][over_mask])) if "vertex_segment" in mesh else []
        add(
            {
                "kind": "deviation",
                "label": f"超差层 L{layer}（{row['over_vertex_count']}点）",
                "layer": layer,
                "segment_id": segment_ids[0] if segment_ids else None,
                "component_id": None,
                "centroid": [float(v) for v in center],
                "radius": 0.65,
                "detail": {
                    "layer": layer,
                    "tolerance": tolerance,
                    "over_vertex_count": int(row["over_vertex_count"]),
                    "layer_vertex_count": int(row["vertex_count"]),
                    "over_ratio": float(row["over_ratio"]),
                    "max_abs_deviation": float(row["max_abs_deviation"]),
                    "component_ids": component_ids,
                    "segment_ids": segment_ids,
                    "component_items": [
                        item for item in deviation.get("anomaly_layers", []) if int(item["layer"]) == layer
                    ],
                },
            }
        )

    for action in actions_report.get("actions", []):
        if action["judgement_type"] == "unsupported_overhang":
            region = action["check_region"]
            center = np.array(
                [
                    (region["x_min"] + region["x_max"]) / 2.0,
                    (region["y_min"] + region["y_max"]) / 2.0,
                    (region["z_min"] + region["z_max"]) / 2.0,
                ]
            )
        else:
            layer_mask = mesh["vertex_segment"] == action["segment_id"]
            layer_mask &= (mesh["vertex_layer"] >= action["start_layer"]) & (mesh["vertex_layer"] <= action["end_layer"])
            center = np.mean(mesh["vertices"][layer_mask], axis=0) if np.any(layer_mask) else np.array([0.0, 0.0, action["start_layer"] * result["cfg"]["layer_height"]])
        add(
            {
                "kind": "action",
                "judgement_type": action["judgement_type"],
                "label": f"{action['judgement_cn']} {action['segment_id']} L{action['start_layer']}",
                "layer": int(action["start_layer"]),
                "segment_id": action["segment_id"],
                "component_id": None,
                "centroid": [float(v) for v in center],
                "radius": 0.65,
                "detail": action,
            }
        )
    return items
