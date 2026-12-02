from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from .kinematics import (
    FKResult,
    pixels_to_plane,
    plane_to_pixels,
    project_points,
)
from .schema import ProjectionPlane, Scene


@dataclass(frozen=True)
class ShadowSegment:
    name: str
    start_bone: str
    end_bone: str | None
    start: np.ndarray
    end: np.ndarray


@dataclass
class ShadowRender:
    mask: np.ndarray
    image: Image.Image
    segments: tuple[ShadowSegment, ...]
    projected_joints: dict[str, np.ndarray]
    endpoint: np.ndarray

    def analysis(self, plane: ProjectionPlane) -> dict[str, Any]:
        return analyze_shadow_mask(self.mask, plane)


def _shadow_segments(scene: Scene, fk: FKResult) -> tuple[ShadowSegment, ...]:
    segments: list[ShadowSegment] = []
    for name in scene.order:
        bone = scene.bones[name]
        if bone.parent is None:
            continue
        segments.append(
            ShadowSegment(
                name=f"{bone.parent}->{name}",
                start_bone=bone.parent,
                end_bone=name,
                start=fk.joint_positions[bone.parent],
                end=fk.joint_positions[name],
            )
        )
    segments.append(
        ShadowSegment(
            name=f"{fk.end_effector_bone}->tip",
            start_bone=fk.end_effector_bone,
            end_bone=None,
            start=fk.joint_positions[fk.end_effector_bone],
            end=fk.end_effector,
        )
    )
    return tuple(segments)


def render_shadow(
    scene: Scene,
    fk: FKResult,
    *,
    forced_gaps: list[dict[str, Any]] | None = None,
) -> ShadowRender:
    """Rasterize the articulated arm as a thick shadow silhouette.

    ``forced_gaps`` is a diagnostic hook for validating break detection.  Each
    item may target a segment index with ``segment_index``, a center fraction
    and a gap width in pixels.  Normal solves leave it empty.
    """
    plane = scene.projection
    width_px, height_px = plane.resolution
    image = Image.new("L", (width_px, height_px), 0)
    draw = ImageDraw.Draw(image)
    segments = _shadow_segments(scene, fk)
    pixel_segments: list[tuple[np.ndarray, np.ndarray]] = []
    for segment in segments:
        projected = project_points(
            np.stack([segment.start, segment.end]), plane
        )
        pixel_segments.append(plane_to_pixels(projected, plane))

    px_per_unit_x = width_px / plane.width
    px_per_unit_y = height_px / plane.height
    stroke_width = max(1, int(round(plane.shadow_width * (px_per_unit_x + px_per_unit_y) / 2.0)))
    joint_radius = max(1, stroke_width // 2)
    gap_specs: dict[int, dict[str, float]] = {}
    for gap in forced_gaps or []:
        index = gap.get("segment_index")
        if isinstance(index, int) and 0 <= index < len(segments):
            center = float(gap.get("center_fraction", 0.5))
            gap_px = float(gap.get("gap_width_px", stroke_width * 2.0))
            gap_specs[index] = {
                "center": max(0.0, min(1.0, center)),
                "gap_px": max(0.0, gap_px),
            }

    for index, (start_px, end_px) in enumerate(pixel_segments):
        if index not in gap_specs:
            draw.line(
                [tuple(start_px), tuple(end_px)],
                fill=255,
                width=stroke_width,
            )
        else:
            delta = end_px - start_px
            length_px = float(np.linalg.norm(delta))
            if length_px <= 1e-12:
                continue
            gap = gap_specs[index]
            half_fraction = min(1.0, gap["gap_px"] / (2.0 * length_px))
            start_fraction = max(0.0, gap["center"] - half_fraction)
            end_fraction = min(1.0, gap["center"] + half_fraction)
            hidden_start = start_px + delta * start_fraction
            hidden_end = start_px + delta * end_fraction
            if start_fraction > 0:
                draw.line(
                    [tuple(start_px), tuple(hidden_start)],
                    fill=255,
                    width=stroke_width,
                )
            if end_fraction < 1:
                draw.line(
                    [tuple(hidden_end), tuple(end_px)],
                    fill=255,
                    width=stroke_width,
                )

    for point in pixel_segments:
        for endpoint in point:
            x, y = float(endpoint[0]), float(endpoint[1])
            draw.ellipse(
                (
                    x - joint_radius,
                    y - joint_radius,
                    x + joint_radius,
                    y + joint_radius,
                ),
                fill=255,
            )

    for segment in segments:
        if segment.end_bone is None:
            projected = project_points(np.stack([segment.end]), plane)
            px = plane_to_pixels(projected, plane)[0]
            if len(segments) - 1 not in gap_specs:
                x, y = float(px[0]), float(px[1])
                draw.ellipse(
                    (
                        x - joint_radius,
                        y - joint_radius,
                        x + joint_radius,
                        y + joint_radius,
                    ),
                    fill=255,
                )

    mask = np.asarray(image, dtype=np.uint8) > 0
    projected_joints = {
        name: plane_to_pixels(
            project_points(np.stack([point]), plane), plane
        )[0]
        for name, point in fk.joint_positions.items()
    }
    endpoint_px = plane_to_pixels(
        project_points(np.stack([fk.end_effector]), plane), plane
    )[0]
    return ShadowRender(
        mask=mask,
        image=image,
        segments=segments,
        projected_joints=projected_joints,
        endpoint=endpoint_px,
    )


class _UnionFind:
    def __init__(self) -> None:
        self.parent: list[int] = []
        self.rank: list[int] = []

    def add(self) -> int:
        index = len(self.parent)
        self.parent.append(index)
        self.rank.append(0)
        return index

    def find(self, item: int) -> int:
        root = item
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[item] != item:
            parent = self.parent[item]
            self.parent[item] = root
            item = parent
        return root

    def union(self, left: int, right: int) -> int:
        root_left = self.find(left)
        root_right = self.find(right)
        if root_left == root_right:
            return root_left
        if self.rank[root_left] < self.rank[root_right]:
            root_left, root_right = root_right, root_left
        self.parent[root_right] = root_left
        if self.rank[root_left] == self.rank[root_right]:
            self.rank[root_left] += 1
        return root_left


def _label_components(mask: np.ndarray, *, connectivity: int) -> tuple[int, list[np.ndarray], np.ndarray]:
    height, width = mask.shape
    foreground = np.asarray(mask, dtype=bool)
    labels = np.full(mask.shape, -1, dtype=np.int32)
    union_find = _UnionFind()

    if connectivity == 8:
        previous = ((-1, -1), (-1, 0), (-1, 1), (0, -1))
    else:
        previous = ((-1, 0), (0, -1))

    for y in range(height):
        for x in range(width):
            if not foreground[y, x]:
                continue
            neighbor_labels: list[int] = []
            for dy, dx in previous:
                ny, nx = y + dy, x + dx
                if 0 <= ny < height and 0 <= nx < width:
                    label = labels[ny, nx]
                    if label >= 0:
                        neighbor_labels.append(int(label))
            if neighbor_labels:
                chosen = min(neighbor_labels)
                labels[y, x] = chosen
                for neighbor in neighbor_labels:
                    union_find.union(chosen, neighbor)
            else:
                labels[y, x] = union_find.add()

    roots = [union_find.find(label) for label in range(len(union_find.parent))]
    canonical: dict[int, int] = {}
    for root in roots:
        if root not in canonical:
            canonical[root] = len(canonical)

    final_labels = np.full(mask.shape, -1, dtype=np.int32)
    component_pixels: list[list[tuple[int, int]]] = [[] for _ in canonical]
    ys, xs = np.nonzero(foreground)
    for y, x in zip(ys.tolist(), xs.tolist(), strict=True):
        label = int(labels[y, x])
        canonical_label = canonical[union_find.find(label)]
        final_labels[y, x] = canonical_label
        component_pixels[canonical_label].append((y, x))

    arrays = [
        np.asarray(points, dtype=np.int32).reshape((-1, 2))
        for points in component_pixels
    ]
    return len(arrays), arrays, final_labels


def _count_closed_loops(mask: np.ndarray) -> int:
    background = ~np.asarray(mask, dtype=bool)
    count, components, labels = _label_components(background, connectivity=4)
    height, width = mask.shape
    enclosed = 0
    for component in components:
        if component.size == 0:
            continue
        touches_border = bool(
            np.any(component[:, 0] == 0)
            or np.any(component[:, 0] == height - 1)
            or np.any(component[:, 1] == 0)
            or np.any(component[:, 1] == width - 1)
        )
        if not touches_border:
            enclosed += 1
    return enclosed


def _nearest_pixel_pair(
    first: np.ndarray,
    second: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, float]:
    """Find nearest foreground pixel pair using bounded coarse/refine search."""
    first_xy = np.stack([first[:, 1], first[:, 0]], axis=1).astype(float)
    second_xy = np.stack([second[:, 1], second[:, 0]], axis=1).astype(float)
    if first_xy.shape[0] * second_xy.shape[0] > 4_000_000:
        stride_a = max(1, first_xy.shape[0] // 2000)
        stride_b = max(1, second_xy.shape[0] // 2000)
        coarse_a = first_xy[::stride_a]
        coarse_b = second_xy[::stride_b]
    else:
        stride_a = stride_b = 1
        coarse_a = first_xy
        coarse_b = second_xy
    distances = np.sum(
        (coarse_a[:, None, :] - coarse_b[None, :, :]) ** 2, axis=2
    )
    coarse_index = np.unravel_index(int(np.argmin(distances)), distances.shape)
    index_a = coarse_index[0] * stride_a
    index_b = coarse_index[1] * stride_b

    window = max(stride_a, stride_b, 2)
    start_a = max(0, index_a - window)
    stop_a = min(first_xy.shape[0], index_a + window + 1)
    start_b = max(0, index_b - window)
    stop_b = min(second_xy.shape[0], index_b + window + 1)
    local_a = first_xy[start_a:stop_a]
    local_b = second_xy[start_b:stop_b]
    if local_a.shape[0] * local_b.shape[0] > 4_000_000:
        local_a = local_a[:: max(1, local_a.shape[0] // 500)]
        local_b = local_b[:: max(1, local_b.shape[0] // 500)]
    local_distances = np.sum(
        (local_a[:, None, :] - local_b[None, :, :]) ** 2, axis=2
    )
    local_index = np.unravel_index(int(np.argmin(local_distances)), local_distances.shape)
    point_a = local_a[local_index[0]]
    point_b = local_b[local_index[1]]
    return point_a, point_b, float(math.sqrt(float(np.min(local_distances))))


def _pixel_gap_to_plane(
    point_a: np.ndarray,
    point_b: np.ndarray,
    plane: ProjectionPlane,
) -> float:
    plane_points = pixels_to_plane(
        np.stack([point_a, point_b]),
        plane,
    )
    return float(np.linalg.norm(plane_points[0] - plane_points[1]))


def _refine_to_stroke_center(
    component: np.ndarray,
    point_xy: np.ndarray,
    half_width_px: float,
) -> np.ndarray:
    """Move a nearest boundary pixel to the local stroke centerline.

    The closest-pixel pair between two shadow fragments lies on the stroke
    edge, which can offset the reported break by nearly one half-width.  A
    local PCA gives the tangent and normal at the fragment end; shifting along
    the inward normal recovers the centerline intersection with much better
    accuracy without assuming a particular limb orientation.
    """
    if component.size == 0:
        return point_xy
    xy = np.stack([component[:, 1], component[:, 0]], axis=1).astype(float)
    radius = max(2.0 * half_width_px, 6.0)
    distances = np.linalg.norm(xy - point_xy, axis=1)
    local = xy[distances <= radius]
    if local.shape[0] < 3:
        return point_xy
    centroid = local.mean(axis=0)
    eigenvalues, eigenvectors = np.linalg.eigh(np.cov((local - centroid).T))
    tangent = eigenvectors[:, int(np.argmax(eigenvalues))]
    normal = np.asarray([-tangent[1], tangent[0]], dtype=float)
    if float(np.dot(normal, centroid - point_xy)) < 0:
        normal = -normal
    return point_xy + normal * half_width_px


def analyze_shadow_mask(
    mask: np.ndarray,
    plane: ProjectionPlane,
    *,
    max_breaks: int = 32,
) -> dict[str, Any]:
    foreground = np.asarray(mask, dtype=bool)
    component_count, components, labels = _label_components(foreground, connectivity=8)
    loops = _count_closed_loops(foreground)
    ordered = sorted(range(len(components)), key=lambda index: components[index].size, reverse=True)
    half_width_px = (
        plane.shadow_width
        * (
            plane.resolution[0] / plane.width
            + plane.resolution[1] / plane.height
        )
        / 4.0
    )
    breaks: list[dict[str, Any]] = []
    comparisons = 0
    for left_index in range(len(ordered)):
        for right_index in range(left_index + 1, len(ordered)):
            if comparisons >= max_breaks:
                break
            left = components[ordered[left_index]]
            right = components[ordered[right_index]]
            point_a, point_b, gap_px = _nearest_pixel_pair(left, right)
            raw_midpoint = (point_a + point_b) / 2.0
            centered_a = _refine_to_stroke_center(left, point_a, half_width_px)
            centered_b = _refine_to_stroke_center(right, point_b, half_width_px)
            midpoint = (centered_a + centered_b) / 2.0
            midpoint_px = [float(midpoint[0]), float(midpoint[1])]
            midpoint_plane = pixels_to_plane(
                np.asarray([midpoint_px]), plane
            )[0]
            breaks.append(
                {
                    "pixel_a_xy": [float(point_a[0]), float(point_a[1])],
                    "pixel_b_xy": [float(point_b[0]), float(point_b[1])],
                    "nearest_pixel_midpoint_xy": [
                        float(raw_midpoint[0]),
                        float(raw_midpoint[1]),
                    ],
                    "midpoint_pixel_xy": midpoint_px,
                    "midpoint_plane_uv": [
                        float(midpoint_plane[0]),
                        float(midpoint_plane[1]),
                    ],
                    "gap_width_px": gap_px,
                    "gap_width_plane": _pixel_gap_to_plane(point_a, point_b, plane),
                    "gap_threshold_px": plane.gap_threshold_px,
                    "exceeds_threshold": gap_px > plane.gap_threshold_px,
                }
            )
            comparisons += 1
        if comparisons >= max_breaks:
            break

    return {
        "foreground_pixels": int(np.count_nonzero(foreground)),
        "foreground_components": component_count,
        "component_sizes": [int(components[index].shape[0]) for index in ordered],
        "closed_loops": loops,
        "breaks": breaks,
    }


def compare_shadow_masks(
    initial: np.ndarray,
    solved: np.ndarray,
) -> dict[str, Any]:
    initial = np.asarray(initial, dtype=bool)
    solved = np.asarray(solved, dtype=bool)
    added = solved & ~initial
    removed = initial & ~solved
    union = initial | solved
    changed = initial ^ solved
    iou = float(np.count_nonzero(initial & solved) / np.count_nonzero(union)) if np.any(union) else 1.0
    changed_y, changed_x = np.nonzero(changed)
    if changed_x.size:
        bounding_box = [
            int(changed_x.min()),
            int(changed_y.min()),
            int(changed_x.max()),
            int(changed_y.max()),
        ]
    else:
        bounding_box = None
    return {
        "initial_foreground_pixels": int(np.count_nonzero(initial)),
        "solved_foreground_pixels": int(np.count_nonzero(solved)),
        "added_pixels": int(np.count_nonzero(added)),
        "removed_pixels": int(np.count_nonzero(removed)),
        "unchanged_pixels": int(np.count_nonzero(initial & solved)),
        "iou": iou,
        "changed_pixels": int(np.count_nonzero(changed)),
        "changed_bounding_box_xyxy": bounding_box,
    }


def save_shadow_outputs(
    output_dir: str | Path,
    initial: ShadowRender,
    solved: ShadowRender,
) -> dict[str, str]:
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    solved_path = directory / "shadow_solved.png"
    initial_path = directory / "shadow_initial.png"
    diff_path = directory / "shadow_diff.png"
    solved_view_path = directory / "shadow_solved_view.png"
    initial_view_path = directory / "shadow_initial_view.png"
    solved.image.save(solved_path)
    initial.image.save(initial_path)
    for render, path in (
        (solved, solved_view_path),
        (initial, initial_view_path),
    ):
        view = np.empty((*render.mask.shape, 3), dtype=np.uint8)
        view[:] = [244, 232, 198]
        view[render.mask] = [38, 31, 26]
        Image.fromarray(view, mode="RGB").save(path)

    initial_mask = initial.mask
    solved_mask = solved.mask
    diff = np.zeros((*solved_mask.shape, 3), dtype=np.uint8)
    diff[initial_mask & solved_mask] = [80, 80, 80]
    diff[solved_mask & ~initial_mask] = [0, 255, 0]
    diff[initial_mask & ~solved_mask] = [255, 0, 0]
    Image.fromarray(diff, mode="RGB").save(diff_path)
    return {
        "solved_mask": str(solved_path),
        "initial_mask": str(initial_path),
        "solved_view": str(solved_view_path),
        "initial_view": str(initial_view_path),
        "difference": str(diff_path),
    }
