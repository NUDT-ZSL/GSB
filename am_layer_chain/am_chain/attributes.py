from __future__ import annotations

from collections import Counter
from typing import Any, Dict, List, Sequence, Tuple

import numpy as np

from .config import PipelineConfig
from .geometry import nearest_primitive


def assign_structure(mesh: Dict[str, np.ndarray], primitives: Sequence[Dict]) -> None:
    vertices = mesh["vertices"]
    signed, absolute, primitive_index = nearest_primitive(vertices, primitives)
    mesh["signed_distance"] = signed
    mesh["abs_distance"] = absolute
    mesh["primitive_index"] = primitive_index
    mesh["vertex_structure"] = np.asarray([primitives[int(index)]["id"] for index in primitive_index], dtype="<U32")
    mesh["vertex_segment"] = np.asarray([primitives[int(index)]["segment_id"] for index in primitive_index], dtype="<U32")
    mesh["vertex_role"] = np.asarray([primitives[int(index)]["role"] for index in primitive_index], dtype="<U16")


def build_component_table(mesh: Dict[str, np.ndarray]) -> List[Dict[str, Any]]:
    component_ids = mesh["vertex_component"]
    structures = mesh["vertex_structure"]
    segments = mesh["vertex_segment"]
    vertices = mesh["vertices"]
    faces = mesh["faces"]
    rows: List[Dict[str, Any]] = []
    for component_id in sorted(set(str(value) for value in component_ids)):
        mask = component_ids == component_id
        component_vertices = vertices[mask]
        structure_votes = Counter(str(value) for value in structures[mask])
        segment_votes = Counter(str(value) for value in segments[mask])
        face_count = int(np.sum(component_ids[faces[:, 0]] == component_id)) if len(faces) else 0
        rows.append(
            {
                "component_id": component_id,
                "vertex_count": int(np.sum(mask)),
                "face_count": face_count,
                "dominant_structure_id": structure_votes.most_common(1)[0][0],
                "dominant_segment_id": segment_votes.most_common(1)[0][0],
                "structure_votes": dict(structure_votes),
                "segment_votes": dict(segment_votes),
                "bbox_min": np.min(component_vertices, axis=0).tolist(),
                "bbox_max": np.max(component_vertices, axis=0).tolist(),
                "layer_min": int(np.min(mesh["vertex_layer"][mask])),
                "layer_max": int(np.max(mesh["vertex_layer"][mask])),
            }
        )
    return rows


def layer_colors(n_layers: int) -> np.ndarray:
    import matplotlib

    cmap = matplotlib.colormaps.get_cmap("turbo")
    if n_layers <= 1:
        return np.asarray([cmap(0.5)])
    return np.asarray([cmap(float(layer) / float(n_layers - 1)) for layer in range(n_layers)])


def transfer_support_attributes(
    mesh: Dict[str, np.ndarray],
    ray_bundle: Dict[str, Any],
    cfg: PipelineConfig,
    n_layers: int,
    support_segments: Sequence[str],
) -> Dict[str, Any]:
    vertices = mesh["vertices"]
    normals = mesh["vertex_normals"]
    vertex_count = len(vertices)
    visibility_weight = np.zeros(vertex_count, dtype=float)
    visible_views = np.zeros(vertex_count, dtype=np.int64)

    for view_map in ray_bundle["maps"]:
        camera = view_map["camera"]
        u_values = camera["u_values"]
        v_values = camera["v_values"]
        target = camera["target"]
        right = camera["right"]
        up = camera["up"]
        forward = camera["forward"]
        u = (vertices - target) @ right
        v = (vertices - target) @ up
        nu, nv = len(u_values), len(v_values)
        ii = np.clip(np.round((u - u_values[0]) / (u_values[-1] - u_values[0]) * (nu - 1)).astype(np.int64), 0, nu - 1)
        jj = np.clip(np.round((v - v_values[0]) / (v_values[-1] - v_values[0]) * (nv - 1)).astype(np.int64), 0, nv - 1)
        mapped_points = view_map["points"][jj, ii]
        mapped_hit = view_map["hit"][jj, ii]
        distances = np.linalg.norm(vertices - mapped_points, axis=1)
        visible = mapped_hit & (distances < 0.22)
        incidence = np.clip(-normals @ forward, 0.0, 1.0)
        view_weight = float(camera["sight_weight"]) * (0.25 + 0.75 * incidence)
        visibility_weight += visible.astype(float) * view_weight
        visible_views += visible.astype(np.int64)

    mesh["sight_weight"] = visibility_weight
    mesh["visible_view_count"] = visible_views
    colors_rgba = layer_colors(n_layers)
    vertex_layer = mesh["vertex_layer"]
    safe_layers = np.clip(vertex_layer, 0, n_layers - 1)
    mesh["vertex_color"] = colors_rgba[safe_layers]

    segment_columns = list(support_segments)
    segment_to_column = {segment: index for index, segment in enumerate(segment_columns)}
    atlas = np.zeros((n_layers, len(segment_columns), 4), dtype=float)
    accumulation = np.zeros((n_layers, len(segment_columns), 3), dtype=float)
    weight_sum = np.zeros((n_layers, len(segment_columns)), dtype=float)
    mapping_rows: List[Dict[str, Any]] = []
    support_mask = mesh["vertex_role"] == "support"

    for vertex_id in np.flatnonzero(support_mask):
        segment = str(mesh["vertex_segment"][vertex_id])
        if segment not in segment_to_column:
            continue
        row = int(np.clip(vertex_layer[vertex_id], 0, n_layers - 1))
        column = segment_to_column[segment]
        weight = float(max(visibility_weight[vertex_id], 1.0e-6))
        rgb = mesh["vertex_color"][vertex_id, :3]
        accumulation[row, column] += rgb * weight
        weight_sum[row, column] += weight
        mapping_rows.append(
            {
                "vertex_id": int(vertex_id),
                "atlas_row": row,
                "atlas_column": column,
                "layer_id": row,
                "source_layer_z": float(row * cfg.layer_height + cfg.layer_origin),
                "segment_id": segment,
                "component_id": str(mesh["vertex_component"][vertex_id]),
                "visible_view_count": int(visible_views[vertex_id]),
                "sight_weight": float(visibility_weight[vertex_id]),
                "color_r": float(rgb[0]),
                "color_g": float(rgb[1]),
                "color_b": float(rgb[2]),
                "atlas_u": float(column / max(1, len(segment_columns) - 1)),
                "atlas_v": float(row / max(1, n_layers - 1)),
            }
        )

    occupied = weight_sum > 1.0e-8
    atlas[:, :, :3] = np.divide(accumulation, np.maximum(weight_sum[:, :, None], 1.0e-12))
    atlas[:, :, 3] = np.clip(weight_sum / 2.5, 0.0, 1.0) * occupied
    atlas[~occupied, :] = 0.0

    atlas_rows: List[Dict[str, Any]] = []
    for row in range(n_layers):
        for column, segment in enumerate(segment_columns):
            if occupied[row, column]:
                atlas_rows.append(
                    {
                        "layer_id": row,
                        "layer_z": float(row * cfg.layer_height),
                        "segment_column": column,
                        "segment_id": segment,
                        "rgba": atlas[row, column].tolist(),
                        "fused_r": float(atlas[row, column, 0]),
                        "fused_g": float(atlas[row, column, 1]),
                        "fused_b": float(atlas[row, column, 2]),
                        "coverage_alpha": float(atlas[row, column, 3]),
                        "support_vertex_count": int(
                            np.sum(
                                support_mask
                                & (vertex_layer == row)
                                & (mesh["vertex_segment"] == segment)
                            )
                        ),
                        "sight_weight_sum": float(weight_sum[row, column]),
                    }
                )
    mesh["support_mask"] = support_mask
    return {
        "atlas": atlas,
        "atlas_rows": atlas_rows,
        "vertex_mapping_rows": mapping_rows,
        "support_segment_columns": segment_columns,
        "layer_colors": colors_rgba,
    }
