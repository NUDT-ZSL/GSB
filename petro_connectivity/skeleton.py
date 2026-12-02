from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .errors import PetroError
from .masks import NEIGHBORS_8, degree_at, label_components


@dataclass
class SkeletonResult:
    skeleton: np.ndarray
    iterations: int
    changed_last_iteration: bool
    removed_pixels: int
    cleanup_iterations: int


def _neighbor_layers(mask: np.ndarray) -> tuple[np.ndarray, ...]:
    padded = np.pad(mask, 1, mode="constant", constant_values=False)
    p2 = padded[0:-2, 1:-1]
    p3 = padded[0:-2, 2:]
    p4 = padded[1:-1, 2:]
    p5 = padded[2:, 2:]
    p6 = padded[2:, 1:-1]
    p7 = padded[2:, 0:-2]
    p8 = padded[1:-1, 0:-2]
    p9 = padded[0:-2, 0:-2]
    return p2, p3, p4, p5, p6, p7, p8, p9


def zhang_suen_thin(mask: np.ndarray, max_iterations: int = 1000) -> SkeletonResult:
    """Zhang-Suen 8-connected thinning."""
    image = np.asarray(mask, dtype=bool).copy()
    original_image = image.copy()
    iterations = 0
    changed_in_last = False
    original_labels, original_components = label_components(original_image, connectivity=8)

    for iteration in range(1, max_iterations + 1):
        changed = False
        layers = _neighbor_layers(image)
        p2, p3, p4, p5, p6, p7, p8, p9 = layers
        neighbors = sum(layer.astype(np.uint8) for layer in layers)
        transitions = (
            ((~p2) & p3).astype(np.uint8)
            + ((~p3) & p4).astype(np.uint8)
            + ((~p4) & p5).astype(np.uint8)
            + ((~p5) & p6).astype(np.uint8)
            + ((~p6) & p7).astype(np.uint8)
            + ((~p7) & p8).astype(np.uint8)
            + ((~p8) & p9).astype(np.uint8)
            + ((~p9) & p2).astype(np.uint8)
        )
        condition_a = transitions == 1
        condition_b = (neighbors >= 2) & (neighbors <= 6)
        step_one = (
            image
            & condition_a
            & condition_b
            & ((p2 & p4 & p6) == 0)
            & ((p4 & p6 & p8) == 0)
        )
        if np.any(step_one):
            image[step_one] = False
            changed = True

        layers = _neighbor_layers(image)
        p2, p3, p4, p5, p6, p7, p8, p9 = layers
        neighbors = sum(layer.astype(np.uint8) for layer in layers)
        transitions = (
            ((~p2) & p3).astype(np.uint8)
            + ((~p3) & p4).astype(np.uint8)
            + ((~p4) & p5).astype(np.uint8)
            + ((~p5) & p6).astype(np.uint8)
            + ((~p6) & p7).astype(np.uint8)
            + ((~p7) & p8).astype(np.uint8)
            + ((~p8) & p9).astype(np.uint8)
            + ((~p9) & p2).astype(np.uint8)
        )
        condition_a = transitions == 1
        condition_b = (neighbors >= 2) & (neighbors <= 6)
        step_two = (
            image
            & condition_a
            & condition_b
            & ((p2 & p4 & p8) == 0)
            & ((p2 & p6 & p8) == 0)
        )
        if np.any(step_two):
            image[step_two] = False
            changed = True

        if not changed:
            break
        iterations = iteration
        changed_in_last = changed

    cleanup_iterations = _remove_redundant_skeleton_pixels(image)
    _repair_empty_components(image, original_image, original_labels, original_components)
    return SkeletonResult(
        skeleton=image,
        iterations=iterations,
        changed_last_iteration=changed_in_last,
        removed_pixels=int(np.count_nonzero(original_image)) - int(np.count_nonzero(image)),
        cleanup_iterations=cleanup_iterations,
    )


def _neighbors(image: np.ndarray, y: int, x: int) -> list[tuple[int, int]]:
    height, width = image.shape
    return [
        (y + dy, x + dx)
        for dy, dx in NEIGHBORS_8
        if 0 <= y + dy < height
        and 0 <= x + dx < width
        and image[y + dy, x + dx]
    ]


def _component_count(points: list[tuple[int, int]]) -> int:
    if not points:
        return 0
    remaining = set(points)
    count = 0
    while remaining:
        count += 1
        seed = next(iter(remaining))
        stack = [seed]
        remaining.remove(seed)
        while stack:
            y, x = stack.pop()
            for dy, dx in NEIGHBORS_8:
                neighbor = (y + dy, x + dx)
                if neighbor in remaining:
                    remaining.remove(neighbor)
                    stack.append(neighbor)
    return count


def _is_redundant_pixel(image: np.ndarray, y: int, x: int) -> bool:
    neighbors = _neighbors(image, y, x)
    if len(neighbors) < 2:
        return False
    return _component_count(neighbors) == 1


def _remove_redundant_skeleton_pixels(image: np.ndarray, max_iterations: int = 200) -> int:
    """Remove staircase/redundant pixels while preserving 8-connectivity.

    A pixel is removable only when its remaining 8-neighbours stay in one
    8-connected local component.  Endpoints (fewer than two neighbours) are
    always retained.
    """
    for iteration in range(1, max_iterations + 1):
        changed = 0
        for y, x in np.argwhere(image):
            yy, xx = int(y), int(x)
            if image[yy, xx] and _is_redundant_pixel(image, yy, xx):
                image[yy, xx] = False
                changed += 1
        if changed == 0:
            return iteration - 1
    return max_iterations


def _repair_empty_components(
    image: np.ndarray,
    original: np.ndarray,
    original_labels: np.ndarray,
    original_components: list[Any],
) -> None:
    present_labels = set(int(original_labels[y, x]) for y, x in np.argwhere(image))
    for component in original_components:
        if component.label in present_labels:
            continue
        cy, cx = component.centroid
        pixel = min(
            component.pixels,
            key=lambda point: (point[0] - cy) ** 2 + (point[1] - cx) ** 2,
        )
        image[pixel] = True


def validate_skeleton(
    skeleton: np.ndarray,
    denoised_mask: np.ndarray,
    *,
    original_mask: np.ndarray | None = None,
    require_containment: bool = True,
    require_connectivity: bool = True,
) -> dict[str, Any]:
    skeleton_array = np.asarray(skeleton, dtype=bool)
    mask_array = np.asarray(denoised_mask, dtype=bool)
    if skeleton_array.shape != mask_array.shape:
        raise PetroError(
            "E_SKELETON",
            "skeleton and denoised mask shapes differ",
            "skeleton",
            details={
                "skeleton_shape": list(skeleton_array.shape),
                "mask_shape": list(mask_array.shape),
            },
        )

    outside_pixels = np.argwhere(skeleton_array & ~mask_array)
    outside = [[int(x), int(y)] for y, x in outside_pixels]
    if require_containment and outside:
        raise PetroError(
            "E_SKELETON",
            f"detected {len(outside)} skeleton pixels outside the denoised mask",
            "skeleton",
            details={
                "outside_pixel_count": len(outside),
                "coordinates_xy": outside[:100],
                "outside_coordinates_xy": outside[:100],
                "coordinates_truncated": len(outside) > 100,
            },
        )

    original_outside: list[list[int]] = []
    if original_mask is not None:
        original_array = np.asarray(original_mask, dtype=bool)
        if original_array.shape != mask_array.shape:
            raise PetroError(
                "E_SKELETON",
                "skeleton and original mask shapes differ",
                "skeleton",
                details={
                    "skeleton_shape": list(skeleton_array.shape),
                    "original_mask_shape": list(original_array.shape),
                },
            )
        original_outside_pixels = np.argwhere(skeleton_array & ~original_array)
        original_outside = [
            [int(x), int(y)] for y, x in original_outside_pixels
        ]
        if require_containment and original_outside:
            raise PetroError(
                "E_SKELETON",
                f"detected {len(original_outside)} skeleton pixels outside "
                "the original mask",
                "skeleton",
                details={
                    "outside_pixel_count": len(original_outside),
                    "outside_coordinates_xy": original_outside[:100],
                    "coordinates_truncated": len(original_outside) > 100,
                },
            )

    _, mask_components = label_components(mask_array, connectivity=8)
    _, skeleton_components = label_components(skeleton_array, connectivity=8)
    connectivity_preserved = len(skeleton_components) == len(mask_components)

    isolated_pixels = [
        (int(y), int(x))
        for y, x in np.argwhere(skeleton_array)
        if degree_at(skeleton_array, int(y), int(x)) == 0
    ]
    new_isolated_pixels = []
    if not connectivity_preserved and mask_components:
        # When the one-to-one component count fails, every singleton skeleton
        # component is treated as a possible newly isolated feature.
        new_isolated_pixels = [
            [int(x), int(y)]
            for (y, x) in isolated_pixels
        ]

    if require_connectivity and not connectivity_preserved:
        raise PetroError(
            "E_SKELETON",
            "thinning changed the number of 8-connected foreground components",
            "skeleton",
            details={
                "mask_component_count": len(mask_components),
                "skeleton_component_count": len(skeleton_components),
                "new_isolated_pixel_count": len(new_isolated_pixels),
                "new_isolated_coordinates_xy": new_isolated_pixels[:100],
            },
        )

    two_by_two_count = 0
    height, width = skeleton_array.shape
    if height > 1 and width > 1:
        two_by_two = (
            skeleton_array[:-1, :-1]
            & skeleton_array[:-1, 1:]
            & skeleton_array[1:, :-1]
            & skeleton_array[1:, 1:]
        )
        two_by_two_count = int(np.count_nonzero(two_by_two))

    return {
        "contained": len(outside) == 0,
        "outside_pixel_count": len(outside),
        "outside_coordinates_xy": outside[:100],
        "contained_in_denoised_mask": len(outside) == 0,
        "contained_in_original_mask": (
            len(original_outside) == 0 if original_mask is not None else None
        ),
        "original_mask_outside_pixel_count": len(original_outside),
        "original_mask_outside_coordinates_xy": original_outside[:100],
        "connectivity_preserved": connectivity_preserved,
        "mask_component_count": len(mask_components),
        "skeleton_component_count": len(skeleton_components),
        "isolated_pixel_count": len(isolated_pixels),
        "isolated_pixels_xy": [[int(x), int(y)] for y, x in isolated_pixels],
        "new_isolated_pixel_count": len(new_isolated_pixels),
        "new_isolated_pixels_xy": new_isolated_pixels[:100],
        "two_by_two_block_count": two_by_two_count,
        "skeleton_pixel_count": int(np.count_nonzero(skeleton_array)),
    }
def skeleton_diagnostics(skeleton: np.ndarray) -> dict[str, Any]:
    labels, components = label_components(skeleton, connectivity=8)
    endpoints = []
    branches = []
    for y, x in np.argwhere(skeleton):
        degree = degree_at(skeleton, int(y), int(x))
        if degree == 1:
            endpoints.append(
                {
                    "x": int(x),
                    "y": int(y),
                    "component_id": f"SK{int(labels[y, x])}",
                    "degree": degree,
                }
            )
        if degree >= 3:
            branches.append(
                {
                    "x": int(x),
                    "y": int(y),
                    "component_id": f"SK{int(labels[y, x])}",
                    "degree": degree,
                }
            )
    return {
        "component_count": len(components),
        "components": [
            {
                "component_id": f"SK{component.label}",
                "pixel_count": component.size,
                "centroid_xy": [
                    round(component.centroid[1], 2),
                    round(component.centroid[0], 2),
                ],
                "bbox_xy": [
                    component.bbox[1],
                    component.bbox[0],
                    component.bbox[3],
                    component.bbox[2],
                ],
            }
            for component in components
        ],
        "endpoint_count": len(endpoints),
        "endpoints": endpoints,
        "branchpoint_count": len(branches),
        "branchpoints": branches,
    }
