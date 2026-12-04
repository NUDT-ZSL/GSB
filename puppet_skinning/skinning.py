"""Linear blend skinning and dual-quaternion skinning."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

import numpy as np

from .hierarchy import PaletteResult
from .mathutil import (
    blend_dual_quaternions,
    decompose_skinning_matrix,
    dual_quaternion_from_rigid,
    dual_quaternion_rotate_normal,
    dual_quaternion_transform_point,
    safe_normalize,
)
from .weights import WeightNormalizationResult


@dataclass
class SkinResult:
    method: str
    positions: np.ndarray
    normals: np.ndarray
    bind_pose_mask: np.ndarray
    fallback_mask: np.ndarray


def _check_palette(palette: PaletteResult) -> None:
    if not palette.ok:
        raise ValueError(f"{palette.code}: {palette.message}")


def linear_blend_skin(
    bind_vertices: np.ndarray,
    bind_normals: np.ndarray,
    weights: WeightNormalizationResult,
    palette: PaletteResult,
) -> SkinResult:
    """Execute per-vertex LBS using normalized weights and the matrix palette."""
    _check_palette(palette)
    vertices = np.asarray(bind_vertices, dtype=float)
    normals = np.asarray(bind_normals, dtype=float)
    count = int(vertices.shape[0])
    positions = np.empty_like(vertices)
    out_normals = np.empty_like(normals)
    bind_mask = np.zeros(count, dtype=bool)

    for vertex in range(count):
        influences = weights.normalized_weights[vertex]
        if not influences:
            positions[vertex] = vertices[vertex]
            out_normals[vertex] = normals[vertex]
            bind_mask[vertex] = True
            continue
        p = np.zeros(3, dtype=float)
        n = np.zeros(3, dtype=float)
        for bone, weight in influences:
            matrix = palette.skinning_matrices[bone]
            p += weight * (matrix[:3, :3] @ vertices[vertex] + matrix[:3, 3])
            n += weight * (matrix[:3, :3] @ normals[vertex])
        positions[vertex] = p
        out_normals[vertex] = safe_normalize(n, fallback=normals[vertex])

    return SkinResult(
        method="lbs",
        positions=positions,
        normals=out_normals,
        bind_pose_mask=bind_mask | ~weights.deformable,
        fallback_mask=weights.fallback_used.copy(),
    )


def dual_quaternion_skin(
    bind_vertices: np.ndarray,
    bind_normals: np.ndarray,
    weights: WeightNormalizationResult,
    palette: PaletteResult,
) -> SkinResult:
    """Execute dual-quaternion skinning with normalized weights."""
    _check_palette(palette)
    vertices = np.asarray(bind_vertices, dtype=float)
    normals = np.asarray(bind_normals, dtype=float)
    count = int(vertices.shape[0])
    positions = np.empty_like(vertices)
    out_normals = np.empty_like(normals)
    bind_mask = np.zeros(count, dtype=bool)

    bone_dqs = {}
    for bone in palette.order:
        if bone in palette.skinning_rotations and bone in palette.skinning_translations:
            q = palette.skinning_rotations[bone]
            t = palette.skinning_translations[bone]
        else:
            q, t = decompose_skinning_matrix(palette.skinning_matrices[bone])
        bone_dqs[bone] = dual_quaternion_from_rigid(q, t)

    for vertex in range(count):
        influences = weights.normalized_weights[vertex]
        if not influences:
            positions[vertex] = vertices[vertex]
            out_normals[vertex] = normals[vertex]
            bind_mask[vertex] = True
            continue
        dqs = [bone_dqs[bone] for bone, _ in influences]
        blend_weights = np.array([weight for _, weight in influences], dtype=float)
        blended = blend_dual_quaternions(blend_weights, dqs)
        positions[vertex] = dual_quaternion_transform_point(blended, vertices[vertex])
        out_normals[vertex] = safe_normalize(
            dual_quaternion_rotate_normal(blended, normals[vertex]),
            fallback=normals[vertex],
        )

    return SkinResult(
        method="dqs",
        positions=positions,
        normals=out_normals,
        bind_pose_mask=bind_mask | ~weights.deformable,
        fallback_mask=weights.fallback_used.copy(),
    )


def skin_with_palette(
    bind_vertices: np.ndarray,
    bind_normals: np.ndarray,
    weights: WeightNormalizationResult,
    palette: PaletteResult,
    methods: Sequence[str] = ("lbs", "dqs"),
) -> dict[str, SkinResult]:
    results: dict[str, SkinResult] = {}
    for method in methods:
        if method == "lbs":
            results[method] = linear_blend_skin(bind_vertices, bind_normals, weights, palette)
        elif method == "dqs":
            results[method] = dual_quaternion_skin(bind_vertices, bind_normals, weights, palette)
        else:
            raise ValueError(f"unknown skinning method: {method}")
    return results

