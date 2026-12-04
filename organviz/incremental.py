"""增量重算：层级或切面调整后推导受影响集合与像素块，仅重算这些部分."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .contour import organ_contour
from .model import Sample, descendants
from .render import Camera, composite, render_organ


def affected_by_plane(sample: Sample, old_offset: float, new_offset: float) -> set:
    """切面从 old 移到 new：包围盒与两平面间过渡带相交的器官受影响."""
    lo, hi = min(old_offset, new_offset), max(old_offset, new_offset)
    n = sample.plane_normal
    affected = set()
    for oid, organ in sample.organs.items():
        corners = np.array([[x, y, z]
                            for x in (organ.bbox_min[0], organ.bbox_max[0])
                            for y in (organ.bbox_min[1], organ.bbox_max[1])
                            for z in (organ.bbox_min[2], organ.bbox_max[2])])
        d = corners @ n
        if d.max() <= lo or d.min() > hi:
            continue  # 整体在弃侧或保留侧，裁剪结果不变
        affected.add(oid)
    return affected


def affected_by_hierarchy(sample: Sample, oid: int) -> set:
    """父引用调整：该器官及其全部后代受影响."""
    return {oid} | set(descendants(sample.organs, oid))


def organ_screen_rect(sample: Sample, oid: int, camera: Camera, margin: int = 2):
    organ = sample.organs[oid]
    corners = np.array([[x, y, z]
                        for x in (organ.bbox_min[0], organ.bbox_max[0])
                        for y in (organ.bbox_min[1], organ.bbox_max[1])
                        for z in (organ.bbox_min[2], organ.bbox_max[2])])
    px, py, _ = camera.project(corners)
    res = camera.resolution
    x0 = max(int(np.floor(px.min())) - margin, 0)
    y0 = max(int(np.floor(py.min())) - margin, 0)
    x1 = min(int(np.ceil(px.max())) + margin + 1, res)
    y1 = min(int(np.ceil(py.max())) + margin + 1, res)
    return (x0, y0, x1, y1)


def blocks_for(sample: Sample, affected: set, camera: Camera) -> list:
    return [organ_screen_rect(sample, oid, camera) for oid in sorted(affected)]


def block_mask(blocks: list, resolution: int) -> np.ndarray:
    mask = np.zeros((resolution, resolution), dtype=bool)
    for x0, y0, x1, y1 in blocks:
        mask[y0:y1, x0:x1] = True
    return mask


@dataclass
class LocalUpdate:
    affected: set
    blocks: list
    renders: dict
    organ_id: np.ndarray
    depth: np.ndarray
    image: np.ndarray
    contours: dict


def composite_region(renders: dict, resolution: int, region: np.ndarray):
    depth = np.full((resolution, resolution), np.inf)
    oid_map = np.full((resolution, resolution), -1, dtype=np.int64)
    image = np.zeros((resolution, resolution, 3))
    for oid, r in sorted(renders.items()):
        upd = region & (r.depth < depth)
        depth[upd] = r.depth[upd]
        oid_map[upd] = oid
        image[upd] = r.color[upd]
    return oid_map, depth, image


def local_update(sample: Sample, candidates: set, affected: set,
                 old_renders: dict, old_composite, old_contours: dict,
                 camera: Camera, plane_offset: float) -> LocalUpdate:
    """仅重算受影响器官的着色/轮廓/遮挡记录，其余复用."""
    blocks = blocks_for(sample, affected, camera)
    region = block_mask(blocks, camera.resolution)
    renders = dict(old_renders)
    for oid in sorted(affected):
        if oid in candidates:
            renders[oid] = render_organ(sample.organs[oid], camera, sample.light_dir,
                                        sample.plane_normal, plane_offset)
        else:
            renders.pop(oid, None)
    res = camera.resolution
    oid_map = old_composite.organ_id.copy()
    depth = old_composite.depth.copy()
    image = old_composite.image.copy()
    reg_oid, reg_depth, reg_image = composite_region(renders, res, region)
    oid_map[region] = reg_oid[region]
    depth[region] = reg_depth[region]
    image[region] = reg_image[region]
    contours = dict(old_contours)
    for oid in sorted(affected):
        contours[oid] = organ_contour(sample.organs[oid], sample.plane_normal,
                                      plane_offset)
    return LocalUpdate(affected, blocks, renders, oid_map, depth, image, contours)


@dataclass
class CompareResult:
    identical: bool
    n_mismatch: int
    first_mismatch: tuple | None
    first_mismatch_organ: int | None
    missed: list = field(default_factory=list)


def compare_with_full(local: LocalUpdate, full_composite, old_composite,
                      resolution: int) -> CompareResult:
    fin_l = np.isfinite(local.depth)
    fin_f = np.isfinite(full_composite.depth)
    depth_diff = (fin_l != fin_f) | (fin_l & fin_f & (local.depth != full_composite.depth))
    img_diff = np.abs(local.image - full_composite.image).sum(axis=2) > 1e-9
    changed = (local.organ_id != full_composite.organ_id) | depth_diff | img_diff
    n_mismatch = int(changed.sum())
    first = None
    first_organ = None
    if n_mismatch:
        ys, xs = np.nonzero(changed)
        first = (int(ys[0]), int(xs[0]))
        first_organ = int(full_composite.organ_id[ys[0], xs[0]])
    # 遗漏清单：全量结果相对旧结果发生变化、但未被受影响块覆盖的像素
    region = block_mask(local.blocks, resolution)
    fin_o = np.isfinite(old_composite.depth)
    full_changed = (full_composite.organ_id != old_composite.organ_id) \
        | (fin_f != fin_o) \
        | (fin_f & fin_o & (full_composite.depth != old_composite.depth))
    missed_mask = full_changed & ~region
    ys, xs = np.nonzero(missed_mask)
    missed = [(int(y), int(x)) for y, x in zip(ys, xs)]
    return CompareResult(n_mismatch == 0, n_mismatch, first, first_organ, missed)
