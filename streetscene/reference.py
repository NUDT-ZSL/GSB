"""Independent reference block generator and depth verifier.

This module deliberately does not call the primary builder's layout or ray-cast
implementation. It re-derives point values and block placement from the element
table with a separate implementation, then renders reference depths for the
same camera records.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np

from .builder import DEFAULT_CONFIG, SceneBuildResult
from .consistency import (
    MultiViewConsistency,
    check_adjacent_views,
    compare_multiview_masks,
)
from .determinism import stable_fraction
from .models import Interval
from .palette import material_id
from .parser import ParseResult
from .renderer import RenderOutput


@dataclass
class ReferenceResult:
    blocks: list[dict[str, Any]]
    ground_bounds_xz: dict[str, float]
    street_width_m: float
    street_axis: str
    config: dict[str, float]


@dataclass
class ReferenceVerification:
    report: dict[str, Any]
    reference: ReferenceResult
    reference_outputs: dict[str, RenderOutput]
    direct_mismatch_masks: dict[str, np.ndarray]


def build_reference(
    parse_result: ParseResult,
    *,
    seed: int,
    config: dict[str, float] | None = None,
) -> ReferenceResult:
    cfg = {**DEFAULT_CONFIG, **(config or {})}
    axis = str(parse_result.street.effective.get("axis", "EW"))
    street_interval = parse_result.street.interval("width_m") or Interval(4.0, 6.0)
    street_width = _sample(street_interval, seed, parse_result.street.street_id, "street_width")
    road_half = max(1.0, street_width / 2.0)
    margin = float(cfg["ground_margin_m"])

    plans = []
    for element in parse_result.elements:
        if element.kind != "building":
            continue
        floor_interval = element.interval("floors") or Interval(2.0, 2.0, "count")
        floors = _sample_count(floor_interval, seed, element.element_id, "floors")
        depth = _sample(
            element.interval("depth_m") or Interval(cfg["default_depth_m"], cfg["default_depth_m"]),
            seed,
            element.element_id,
            "depth_m",
        )
        width = _sample(
            element.interval("width_m") or Interval(cfg["default_width_m"], cfg["default_width_m"]),
            seed,
            element.element_id,
            "width_m",
        )
        setback = _sample(
            element.interval("setback_m") or Interval(cfg["default_setback_m"], cfg["default_setback_m"]),
            seed,
            element.element_id,
            "setback_m",
        )
        spacing = _sample(
            element.interval("spacing_m") or Interval(cfg["default_spacing_m"], cfg["default_spacing_m"]),
            seed,
            element.element_id,
            "spacing_m",
        )
        t_sign = _ref_t_sign(axis, element.side, seed, element.element_id)
        group = f"{axis}:{t_sign:+d}"
        plans.append(
            {
                "element": element,
                "group": group,
                "width": max(0.5, width),
                "depth": max(0.5, depth),
                "setback": max(0.0, setback),
                "spacing": max(0.0, spacing),
                "floors": max(1, floors),
                "t_sign": t_sign,
                "t_center": t_sign * (road_half + max(0.0, setback) + max(0.5, depth) / 2.0),
            }
        )

    grouped: dict[str, list[dict[str, Any]]] = {}
    for plan in plans:
        grouped.setdefault(plan["group"], []).append(plan)
    positioned = []
    for key in sorted(grouped):
        group = grouped[key]
        total = sum(plan["width"] for plan in group) + sum(plan["spacing"] for plan in group[:-1])
        cursor = -total / 2.0
        for index, plan in enumerate(group):
            along = cursor + plan["width"] / 2.0
            positioned.append((along, plan["t_center"], plan))
            cursor += plan["width"]
            if index < len(group) - 1:
                cursor += plan["spacing"]

    blocks = []
    for along, t_center, plan in positioned:
        element = plan["element"]
        height = plan["floors"] * float(cfg["floor_height_m"])
        if axis == "EW":
            center = [along, height / 2.0, t_center]
            size = [plan["width"], height, plan["depth"]]
            orientation = 0
        else:
            center = [t_center, height / 2.0, along]
            size = [plan["depth"], height, plan["width"]]
            orientation = 90
        material = element.effective.get("material", "unknown")
        if not isinstance(material, str):
            material = "unknown"
        blocks.append(
            {
                "block_id": f"BLK-{element.element_id}",
                "element_id": element.element_id,
                "center": {"x": round(center[0], 6), "y": round(center[1], 6), "z": round(center[2], 6)},
                "size": {"x": round(size[0], 6), "y": round(size[1], 6), "z": round(size[2], 6)},
                "orientation_deg": orientation,
                "floors": int(plan["floors"]),
                "height_m": round(height, 6),
                "width_m": round(plan["width"], 6),
                "depth_m": round(plan["depth"], 6),
                "setback_m": round(plan["setback"], 6),
                "spacing_m": round(plan["spacing"], 6),
                "material": material,
                "material_id": material_id(material),
                "_along": along,
                "_t": t_center,
            }
        )
    blocks.sort(key=lambda item: item["element_id"])

    open_locals: list[dict[str, float]] = []
    along_min, along_max = _reference_along_bounds(blocks, axis)
    for element in parse_result.elements:
        if element.kind != "open_space":
            continue
        width = _sample(
            element.interval("width_m") or Interval(6.0, 6.0),
            seed,
            element.element_id,
            "width_m",
        )
        depth = _sample(
            element.interval("depth_m") or Interval(5.0, 5.0),
            seed,
            element.element_id,
            "depth_m",
        )
        placement, along_sign, t_sign = _ref_open_binding(axis, element.side, seed, element.element_id)
        if placement == "along_end":
            if along_sign < 0:
                oa_max = along_min - 1.0
                oa_min = oa_max - max(0.5, width)
            else:
                oa_min = along_max + 1.0
                oa_max = oa_min + max(0.5, width)
            ot_min = -max(0.5, depth) / 2.0
            ot_max = max(0.5, depth) / 2.0
        else:
            tc = t_sign * (road_half + max(0.5, depth) / 2.0)
            oa_min = along_max + 1.0
            oa_max = oa_min + max(0.5, width)
            ot_min = tc - max(0.5, depth) / 2.0
            ot_max = tc + max(0.5, depth) / 2.0
        open_locals.append({"along_min": oa_min, "along_max": oa_max, "t_min": ot_min, "t_max": ot_max})
        along_min = min(along_min, oa_min)
        along_max = max(along_max, oa_max)

    t_min = -margin
    t_max = margin
    for block in blocks:
        center = block["center"]
        size = block["size"]
        if axis == "EW":
            t_min = min(t_min, center["z"] - size["z"] / 2.0)
            t_max = max(t_max, center["z"] + size["z"] / 2.0)
            along_min = min(along_min, center["x"] - size["x"] / 2.0)
            along_max = max(along_max, center["x"] + size["x"] / 2.0)
        else:
            t_min = min(t_min, center["x"] - size["x"] / 2.0)
            t_max = max(t_max, center["x"] + size["x"] / 2.0)
            along_min = min(along_min, center["z"] - size["z"] / 2.0)
            along_max = max(along_max, center["z"] + size["z"] / 2.0)
    for local in open_locals:
        along_min = min(along_min, local["along_min"])
        along_max = max(along_max, local["along_max"])
        t_min = min(t_min, local["t_min"])
        t_max = max(t_max, local["t_max"])
    along_min -= margin / 2.0 + margin
    along_max += margin / 2.0 + margin
    t_min = min(t_min, -margin) - margin
    t_max = max(t_max, margin) + margin
    ground_bounds = _world_bounds(axis, along_min, along_max, t_min, t_max)
    for block in blocks:
        block.pop("_along", None)
        block.pop("_t", None)
    return ReferenceResult(
        blocks=blocks,
        ground_bounds_xz=ground_bounds,
        street_width_m=round(street_width, 6),
        street_axis=axis,
        config={key: float(value) for key, value in cfg.items()},
    )


def render_reference_view(
    reference: ReferenceResult,
    camera: dict[str, Any],
    *,
    base_object_index: int,
    main_object_indices: dict[str, int],
    chunk_rows: int = 64,
) -> RenderOutput:
    width = int(camera["resolution"]["width"])
    height = int(camera["resolution"]["height"])
    fx = float(camera["intrinsics"]["fx"])
    fy = float(camera["intrinsics"]["fy"])
    cx = float(camera["intrinsics"]["cx"])
    cy = float(camera["intrinsics"]["cy"])
    near = float(camera["clip"]["near_m"])
    far = float(camera["clip"]["far_m"])
    eye = _vec(camera["eye_world"])
    right = _vec(camera["basis_world"]["right"])
    down = _vec(camera["basis_world"]["down"])
    forward = _vec(camera["basis_world"]["forward"])
    bounds = reference.ground_bounds_xz

    color = np.zeros((height, width, 3), dtype=np.uint8)
    depth = np.full((height, width), far, dtype=np.float32)
    valid = np.zeros((height, width), dtype=bool)
    objects = np.full((height, width), -1, dtype=np.int32)
    materials = np.zeros((height, width), dtype=np.int16)
    hit_count = 0
    for row_start in range(0, height, max(1, chunk_rows)):
        row_end = min(height, row_start + max(1, chunk_rows))
        rows = np.arange(row_start, row_end, dtype=np.float64) + 0.5
        cols = np.arange(width, dtype=np.float64) + 0.5
        uu, vv = np.meshgrid(cols, rows)
        dirs = (
            forward[None, None, :]
            + ((uu - cx) / fx)[:, :, None] * right[None, None, :]
            + ((vv - cy) / fy)[:, :, None] * down[None, None, :]
        )
        dirs = dirs / np.maximum(np.linalg.norm(dirs, axis=2, keepdims=True), 1e-12)
        best_t = np.full(uu.shape, np.inf, dtype=np.float64)
        best_obj = np.full(uu.shape, -1, dtype=np.int32)
        best_mat = np.zeros(uu.shape, dtype=np.int16)
        for block in reference.blocks:
            t = _ref_box_intersect(eye, dirs, _ref_bounds(block))
            use = np.isfinite(t) & (t >= near) & (t <= far) & (t < best_t)
            if np.any(use):
                best_t[use] = t[use]
                best_obj[use] = int(main_object_indices.get(block["element_id"], -1))
                best_mat[use] = int(block["material_id"])
        dy = dirs[:, :, 1]
        parallel = np.abs(dy) < 1e-12
        t_ground = np.where(parallel, np.inf, -eye[1] / np.where(parallel, 1.0, dy))
        ground_ok = (~parallel) & np.isfinite(t_ground) & (t_ground >= near) & (t_ground <= far)
        points = eye[None, None, :] + t_ground[:, :, None] * dirs
        gx = points[:, :, 0]
        gz = points[:, :, 2]
        in_base = (
            (gx >= bounds["min_x"])
            & (gx <= bounds["max_x"])
            & (gz >= bounds["min_z"])
            & (gz <= bounds["max_z"])
        )
        ground_ok &= in_base
        use_ground = ground_ok & (t_ground < best_t)
        if np.any(use_ground):
            best_t[use_ground] = t_ground[use_ground]
            best_obj[use_ground] = int(base_object_index)
            best_mat[use_ground] = 11
        finite = np.isfinite(best_t) & (best_t >= near) & (best_t <= far)
        z_depth = best_t * np.sum(dirs * forward[None, None, :], axis=2)
        depth[row_start:row_end] = np.where(finite, z_depth, far).astype(np.float32)
        valid[row_start:row_end] = finite
        objects[row_start:row_end] = np.where(finite, best_obj, -1)
        materials[row_start:row_end] = np.where(finite, best_mat, 0)
        color[row_start:row_end] = np.where(
            finite[:, :, None],
            np.asarray([96, 100, 108], dtype=np.uint8),
            np.asarray([24, 26, 30], dtype=np.uint8),
        )
        hit_count += int(np.count_nonzero(finite))
    return RenderOutput(
        color_rgb=color,
        depth_m=depth,
        valid_mask=valid,
        object_id=objects,
        material_id=materials,
        hit_count=hit_count,
    )


def verify_reference(
    parse_result: ParseResult,
    main_build: SceneBuildResult,
    main_consistency: MultiViewConsistency,
    main_outputs: dict[str, RenderOutput],
    cameras: dict[str, dict[str, Any]],
    view_order: list[str],
    *,
    seed: int,
    config: dict[str, float] | None = None,
    absolute_tolerance_m: float = 1e-5,
    threshold_m: float = 0.25,
    min_region_pixels: int = 12,
) -> ReferenceVerification:
    reference = build_reference(parse_result, seed=seed, config=config)
    main_scene = main_build.scene
    catalog_by_object = {
        int(item["object_index"]): item for item in main_scene["objects"]
    }
    element_to_index = {
        item["element_id"]: int(item["object_index"])
        for item in main_scene["objects"]
        if item.get("element_id") and item.get("category") == "building"
    }
    base_index = next(
        (
            int(item["object_index"])
            for item in main_scene["objects"]
            if item["object_id"] == "GND-BASE"
        ),
        -1,
    )
    reference_outputs = {
        view: render_reference_view(
            reference,
            cameras[view],
            base_object_index=base_index,
            main_object_indices=element_to_index,
        )
        for view in view_order
    }
    reference_consistency = check_adjacent_views(
        reference_outputs,
        cameras,
        view_order,
        scene=main_scene,
        threshold_m=threshold_m,
        min_region_pixels=min_region_pixels,
    )
    per_view = []
    direct_masks: dict[str, np.ndarray] = {}
    all_views_match = True
    global_max = 0.0
    for view in view_order:
        main = main_outputs[view]
        ref = reference_outputs[view]
        both_valid = main.valid_mask & ref.valid_mask
        main_only = main.valid_mask & ~ref.valid_mask
        ref_only = ref.valid_mask & ~main.valid_mask
        diff = np.abs(main.depth_m.astype(np.float64) - ref.depth_m.astype(np.float64))
        valid_diff = diff[both_valid]
        mismatch = both_valid & (diff > absolute_tolerance_m)
        mismatch_mask = mismatch | main_only | ref_only
        direct_masks[view] = mismatch_mask
        if valid_diff.size:
            stats = {
                "sample_count": int(valid_diff.size),
                "mean_abs_m": round(float(valid_diff.mean()), 9),
                "median_abs_m": round(float(np.median(valid_diff)), 9),
                "p95_abs_m": round(float(np.percentile(valid_diff, 95)), 9),
                "max_abs_m": round(float(valid_diff.max()), 9),
                "distribution_m": {
                    f"p{percentile:02d}": round(float(np.percentile(valid_diff, percentile)), 9)
                    for percentile in (5, 25, 50, 75, 95, 99)
                },
            }
            global_max = max(global_max, float(valid_diff.max()))
        else:
            stats = {
                "sample_count": 0,
                "mean_abs_m": None,
                "median_abs_m": None,
                "p95_abs_m": None,
                "max_abs_m": None,
                "distribution_m": {},
            }
        matches = (
            int(np.count_nonzero(mismatch)) == 0
            and int(np.count_nonzero(main_only)) == 0
            and int(np.count_nonzero(ref_only)) == 0
        )
        all_views_match &= matches
        per_view.append(
            {
                "view_name": view,
                "camera_id": cameras[view]["camera_id"],
                "main_valid_pixels": int(np.count_nonzero(main.valid_mask)),
                "reference_valid_pixels": int(np.count_nonzero(ref.valid_mask)),
                "both_valid_pixels": int(np.count_nonzero(both_valid)),
                "main_only_valid_pixels": int(np.count_nonzero(main_only)),
                "reference_only_valid_pixels": int(np.count_nonzero(ref_only)),
                "depth_abs_error_m": stats,
                "edge_mismatch_pixels": int(np.count_nonzero(mismatch_mask)),
                "tolerance_m": absolute_tolerance_m,
                "main_and_reference_depth_match": matches,
            }
        )
    block_comparison = _compare_blocks(main_build.blocks, reference.blocks)
    region_agreement = compare_multiview_masks(
        main_consistency.direction_masks(),
        reference_consistency.direction_masks(),
    )
    report = {
        "schema_version": "1.0",
        "reference_generator": {
            "module": "streetscene.reference",
            "independence": (
                "参考生成器不调用主 builder；独立重采样、分组排布并另写光线-盒体/地面求交。"
                "相机记录复用同一目标视角与画幅，以比较同视锥深度。"
            ),
            "seed": seed,
            "street_axis": reference.street_axis,
            "street_width_m": reference.street_width_m,
            "config": reference.config,
        },
        "absolute_tolerance_m": absolute_tolerance_m,
        "per_view": per_view,
        "all_views_depth_match": bool(all_views_match),
        "max_abs_depth_difference_m": round(float(global_max), 9),
        "block_comparison": block_comparison,
        "multiview_conflict_region_agreement": region_agreement,
        "main_self_consistency_summary": main_consistency.report["summary"],
        "reference_self_consistency_summary": reference_consistency.report["summary"],
        "reference_consistency_report": reference_consistency.report,
        "passed": bool(
            all_views_match
            and block_comparison["all_cores_match"]
            and region_agreement["consistent"]
        ),
    }
    return ReferenceVerification(
        report=report,
        reference=reference,
        reference_outputs=reference_outputs,
        direct_mismatch_masks=direct_masks,
    )


def reference_blocks_document(reference: ReferenceResult, seed: int) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "generator": "streetscene.reference",
        "seed": seed,
        "blocks": reference.blocks,
        "ground_bounds_xz": reference.ground_bounds_xz,
        "street_width_m": reference.street_width_m,
        "street_axis": reference.street_axis,
    }


def _sample(interval: Interval, seed: int, key: str, salt: str) -> float:
    if interval.is_point:
        return float(interval.min)
    fraction = stable_fraction(seed, key, salt, "realize", "sample", interval.min, interval.max)
    return interval.min + fraction * interval.width


def _sample_count(interval: Interval, seed: int, key: str, salt: str) -> int:
    low = int(math.ceil(interval.min - 1e-12))
    high = int(math.floor(interval.max + 1e-12))
    if low > high:
        low = high = int(round((interval.min + interval.max) / 2.0))
    if low == high:
        return low
    fraction = stable_fraction(seed, key, salt, "count", low, high)
    return low + int(math.floor(fraction * (high - low + 1)))


def _ref_t_sign(axis: str, side: str, seed: int, element_id: str) -> int:
    side = (side or "unspecified").lower()
    if axis == "EW":
        if "north" in side:
            return 1
        if "south" in side:
            return -1
    else:
        if "east" in side:
            return 1
        if "west" in side:
            return -1
    return 1 if stable_fraction(seed, element_id, "fallback_side") < 0.5 else -1


def _ref_open_binding(axis: str, side: str, seed: int, element_id: str) -> tuple[str, int, int]:
    side = (side or "tail_end").lower()
    if axis == "EW":
        if side in ("west_end", "tail_end", "end", "west"):
            return "along_end", -1, 0
        if side in ("east_end",):
            return "along_end", 1, 0
        if side in ("north_end", "northeast", "northwest", "north"):
            return "side", 1, 1
        if side in ("south_end", "southeast", "southwest", "south"):
            return "side", 1, -1
    else:
        if side in ("south_end", "tail_end", "end", "south"):
            return "along_end", -1, 0
        if side in ("north_end",):
            return "along_end", 1, 0
        if side in ("east_end", "northeast", "southeast", "east"):
            return "side", 1, 1
        if side in ("west_end", "northwest", "southwest", "west"):
            return "side", 1, -1
    return "along_end", -1, 0


def _reference_along_bounds(blocks: list[dict[str, Any]], axis: str) -> tuple[float, float]:
    if not blocks:
        return -8.0, 8.0
    if axis == "EW":
        return (
            min(item["center"]["x"] - item["size"]["x"] / 2.0 for item in blocks),
            max(item["center"]["x"] + item["size"]["x"] / 2.0 for item in blocks),
        )
    return (
        min(item["center"]["z"] - item["size"]["z"] / 2.0 for item in blocks),
        max(item["center"]["z"] + item["size"]["z"] / 2.0 for item in blocks),
    )


def _world_bounds(
    axis: str,
    along_min: float,
    along_max: float,
    t_min: float,
    t_max: float,
) -> dict[str, float]:
    if axis == "EW":
        return {
            "min_x": round(along_min, 6),
            "max_x": round(along_max, 6),
            "min_z": round(t_min, 6),
            "max_z": round(t_max, 6),
        }
    return {
        "min_x": round(t_min, 6),
        "max_x": round(t_max, 6),
        "min_z": round(along_min, 6),
        "max_z": round(along_max, 6),
    }


def _ref_bounds(block: dict[str, Any]) -> tuple[np.ndarray, np.ndarray]:
    center = block["center"]
    size = block["size"]
    return (
        np.asarray(
            [
                center["x"] - size["x"] / 2.0,
                0.0,
                center["z"] - size["z"] / 2.0,
            ],
            dtype=np.float64,
        ),
        np.asarray(
            [
                center["x"] + size["x"] / 2.0,
                float(size["y"]),
                center["z"] + size["z"] / 2.0,
            ],
            dtype=np.float64,
        ),
    )


def _ref_box_intersect(
    origin: np.ndarray,
    dirs: np.ndarray,
    bounds: tuple[np.ndarray, np.ndarray],
) -> np.ndarray:
    lo, hi = bounds
    near = np.full(dirs.shape[:2], -math.inf, dtype=np.float64)
    far = np.full(dirs.shape[:2], math.inf, dtype=np.float64)
    alive = np.ones(dirs.shape[:2], dtype=bool)
    for index in range(3):
        component = dirs[:, :, index]
        almost_zero = np.abs(component) < 1e-12
        denom = np.where(almost_zero, 1.0, component)
        x0 = (lo[index] - origin[index]) / denom
        x1 = (hi[index] - origin[index]) / denom
        lower = np.where(x0 <= x1, x0, x1)
        upper = np.where(x0 <= x1, x1, x0)
        parallel_inside = (origin[index] >= lo[index]) & (origin[index] <= hi[index])
        keep = np.where(almost_zero, parallel_inside, True)
        alive = alive & keep
        near = np.where(keep, np.maximum(near, lower), math.inf)
        far = np.where(keep, np.minimum(far, upper), -math.inf)
    hit = alive & (near <= far) & (far > 0)
    return np.where(hit, near, np.inf)


def _compare_blocks(
    main_blocks: list[dict[str, Any]],
    reference_blocks: list[dict[str, Any]],
) -> dict[str, Any]:
    main_by_id = {item["element_id"]: item for item in main_blocks}
    ref_by_id = {item["element_id"]: item for item in reference_blocks}
    ids = sorted(set(main_by_id) | set(ref_by_id))
    mismatches = []
    for element_id in ids:
        main_block = main_by_id.get(element_id)
        ref_block = ref_by_id.get(element_id)
        if main_block is None or ref_block is None:
            mismatches.append({"element_id": element_id, "reason": "missing_block"})
            continue
        fields = {}
        for field in ("center", "size", "orientation_deg", "floors", "material"):
            if main_block.get(field) != ref_block.get(field):
                fields[field] = {"main": main_block.get(field), "reference": ref_block.get(field)}
        if fields:
            mismatches.append({"element_id": element_id, "field_mismatches": fields})
    return {
        "main_block_count": len(main_blocks),
        "reference_block_count": len(reference_blocks),
        "element_ids": ids,
        "mismatches": mismatches,
        "all_cores_match": len(mismatches) == 0,
    }


def _vec(value: dict[str, float]) -> np.ndarray:
    return np.asarray([value["x"], value["y"], value["z"]], dtype=np.float64)

