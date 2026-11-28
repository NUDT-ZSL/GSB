"""Depth/normal buffers and hierarchical depth (Hi-Z) ray marching."""

from __future__ import annotations

import numpy as np

from .geometry import build_surfaces, pixel_ray, ray_scene_intersect

FAR_DEPTH = 1.0e9


def build_gbuffer(scene):
    """Render the camera depth buffer, normal buffer and albedo buffer."""
    width = scene["resolution"]["width"]
    height = scene["resolution"]["height"]
    camera = scene["camera"]
    surfaces = build_surfaces(scene)
    depth = np.full((height, width), FAR_DEPTH, dtype=np.float64)
    normal = np.zeros((height, width, 3), dtype=np.float64)
    albedo = np.zeros((height, width, 3), dtype=np.float64)
    reflect_buf = np.zeros((height, width), dtype=np.float64)
    obj_id = np.full((height, width), -1, dtype=np.int32)
    hit_mask = np.zeros((height, width), dtype=bool)
    surface_ids = {id(surface): idx for idx, surface in enumerate(surfaces)}
    for py in range(height):
        for px in range(width):
            origin, direction = pixel_ray(camera, px, py, width, height)
            hit = ray_scene_intersect(origin, direction, surfaces)
            if hit is None:
                continue
            t, surface, surf_normal = hit
            depth[py, px] = t
            normal[py, px] = surf_normal
            albedo[py, px] = surface.color
            reflect_buf[py, px] = surface.reflectivity
            sid = surface_ids[id(surface)]
            obj_id[py, px] = sid if sid < 6 else 100 + sid - 6
            hit_mask[py, px] = True
    return {
        "depth": depth,
        "normal": normal,
        "albedo": albedo,
        "reflect": reflect_buf,
        "obj_id": obj_id,
        "hit_mask": hit_mask,
    }


class HiZPyramid:
    """Min/max depth pyramid built by 2x2 downsampling."""

    def __init__(self, depth):
        depth = np.asarray(depth, dtype=np.float64)
        self.min_levels = [depth.copy()]
        self.max_levels = [depth.copy()]
        cur_min = depth
        cur_max = depth
        while cur_min.shape[0] > 1 or cur_min.shape[1] > 1:
            cur_min = self._reduce(cur_min, np.min)
            cur_max = self._reduce(cur_max, np.max)
            self.min_levels.append(cur_min)
            self.max_levels.append(cur_max)

    @staticmethod
    def _reduce(level, op):
        rows, cols = level.shape
        pad_rows = rows % 2
        pad_cols = cols % 2
        if pad_rows or pad_cols:
            padded = np.empty((rows + pad_rows, cols + pad_cols))
            padded[:rows, :cols] = level
            if pad_rows:
                padded[rows, :cols] = level[rows - 1, :]
            if pad_cols:
                padded[:rows, cols] = level[:, cols - 1]
            if pad_rows and pad_cols:
                padded[rows, cols] = level[rows - 1, cols - 1]
            level = padded
        out = level.reshape(level.shape[0] // 2, 2, level.shape[1] // 2, 2)
        return op(out, axis=(1, 3))

    @property
    def level_count(self):
        return len(self.min_levels)

    def cell_depth_range(self, level, x, y):
        """(min, max) depth of the pyramid cell covering point (x, y)."""
        min_level = self.min_levels[level]
        max_level = self.max_levels[level]
        cx, cy = self.cell_indices(level, x, y)
        return float(min_level[cy, cx]), float(max_level[cy, cx])

    def cell_indices(self, level, x, y):
        """Integer (col, row) of the pyramid cell covering point (x, y)."""
        min_level = self.min_levels[level]
        scale = 1 << level
        cx = min(int(x / scale), min_level.shape[1] - 1)
        cy = min(int(y / scale), min_level.shape[0] - 1)
        return cx, cy


def _cell_exit_t(origin, direction, t_now, sx, sy, level, fx, fy, cx, cy):
    """Smallest t > t_now where the projected ray exits the current cell.

    The projection of a camera-space 3D line crosses a vertical or
    horizontal screen boundary in closed form (linear equation in t).
    """
    scale = float(1 << level)
    col = np.floor(sx / scale) * scale
    row = np.floor(sy / scale) * scale
    candidates = []
    for boundary in (col, col + scale):
        k = (boundary - cx) / fx
        denom = direction[0] - k * direction[2]
        if abs(denom) > 1e-12:
            t_b = (k * origin[2] - origin[0]) / denom
            if t_b > t_now + 1e-9:
                candidates.append(t_b)
    for boundary in (row, row + scale):
        k = (cy - boundary) / fy
        denom = direction[1] - k * direction[2]
        if abs(denom) > 1e-12:
            t_b = (k * origin[2] - origin[1]) / denom
            if t_b > t_now + 1e-9:
                candidates.append(t_b)
    if not candidates:
        return t_now + 1.0
    return min(candidates)


def _project(origin, direction, t, fx, fy, cx, cy):
    z = origin[2] + t * direction[2]
    if z <= 1e-9:
        return None
    sx = (origin[0] + t * direction[0]) / z * fx + cx
    sy = cy - (origin[1] + t * direction[1]) / z * fy
    return sx, sy, z


def march_camera_ray(pyramid, obj_id, origin_cam, dir_cam, fx, fy, cx, cy,
                     max_t, max_steps, thickness, ignore_obj,
                     other_min_levels=None, changed0=None, probe=None):
    """March a camera-space 3D ray through the Hi-Z pyramid.

    The ray follows the exact 3D path; the pyramid is queried at the
    projected screen position. Hits on pixels belonging to ignore_obj
    are skipped (a reflected ray cannot re-hit its convex origin
    surface).

    When other_min_levels (the min-depth levels of another scene
    version's pyramid) and a probe dict are given, probe["touched"] is
    set to True whenever a threshold decision would differ between the
    two pyramids, or (at level 0) whenever the queried or skipped pixel
    is flagged in changed0. Returns (hit, data) where data is
    (t, sx, sy, cell_x, cell_y): t the world-space travel distance,
    (sx, sy) the projected hit position and (cell_x, cell_y) the
    level-0 cell whose depth produced the hit.
    """
    depth0 = pyramid.min_levels[0]
    height, width = depth0.shape
    top = pyramid.level_count - 1
    origin = np.asarray(origin_cam, dtype=np.float64)
    direction = np.asarray(dir_cam, dtype=np.float64)
    t = 1e-4
    level = top
    steps = 0
    while steps < max_steps:
        steps += 1
        proj = _project(origin, direction, t, fx, fy, cx, cy)
        if proj is None:
            return False, None
        sx, sy, z = proj
        if sx < 0.0 or sx >= width or sy < 0.0 or sy >= height:
            return False, None
        if level == 0:
            pix_x = min(int(sx), width - 1)
            pix_y = min(int(sy), height - 1)
            if changed0 is not None and changed0[pix_y, pix_x]:
                if probe is not None:
                    probe["touched"] = True
            if obj_id[pix_y, pix_x] == ignore_obj:
                t = _cell_exit_t(origin, direction, t, sx, sy, 0,
                                 fx, fy, cx, cy) + 1e-6
                continue
        cell_x, cell_y = pyramid.cell_indices(level, sx, sy)
        cell_min, cell_max = pyramid.cell_depth_range(level, sx, sy)
        if other_min_levels is not None and probe is not None:
            other_min = float(other_min_levels[level][cell_y, cell_x])
            if other_min != cell_min:
                d1_cur = z >= cell_min - thickness
                d1_oth = z >= other_min - thickness
                if d1_cur != d1_oth:
                    probe["touched"] = True
                if not probe["touched"] and not d1_cur and direction[2] > 1e-12:
                    t_exit = _cell_exit_t(origin, direction, t, sx, sy,
                                          level, fx, fy, cx, cy)
                    z_exit = origin[2] + t_exit * direction[2]
                    d2_cur = z_exit >= cell_min - thickness
                    d2_oth = z_exit >= other_min - thickness
                    if d2_cur != d2_oth:
                        probe["touched"] = True
        if z >= cell_min - thickness:
            if level == 0:
                if direction[2] > 1e-12:
                    t = max(t - (z - cell_min) / direction[2], 0.0)
                    proj = _project(origin, direction, t, fx, fy, cx, cy)
                    if proj is not None:
                        sx, sy, z = proj
                return True, (t, sx, sy, cell_x, cell_y)
            level -= 1
            continue
        t_exit = _cell_exit_t(origin, direction, t, sx, sy, level,
                              fx, fy, cx, cy)
        z_exit = origin[2] + t_exit * direction[2]
        if direction[2] > 1e-12 and z_exit >= cell_min - thickness:
            if level == 0:
                t_cross = t + (cell_min - z) / direction[2]
                proj = _project(origin, direction, t_cross, fx, fy, cx, cy)
                if proj is None:
                    return False, None
                return True, (t_cross, proj[0], proj[1], cell_x, cell_y)
            level -= 1
            continue
        t = t_exit + 1e-6
        if t > max_t:
            return False, None
        if level < top:
            level += 1
    return False, None
