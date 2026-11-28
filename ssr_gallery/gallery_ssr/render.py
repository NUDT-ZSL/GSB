"""Screen-space reflection renderer with Hi-Z ray marching."""

from __future__ import annotations

import numpy as np

from .geometry import look_at_basis, normalize, reflect
from .hierarchy import HiZPyramid, build_gbuffer, march_camera_ray

VIS_BACKGROUND = 0
VIS_SURFACE = 1
VIS_OBSTACLE = 2


def _view_normal(camera, normal):
    _pos, right, up, forward = look_at_basis(
        camera["position"], camera["target"], camera["up"]
    )
    return np.array(
        [
            float(np.dot(normal, right)),
            float(np.dot(normal, up)),
            float(np.dot(normal, forward)),
        ]
    )


def _antenna_gain(antenna, to_point):
    pattern = antenna["pattern"]
    direction = np.asarray(antenna["direction"], dtype=np.float64)
    cos_angle = float(np.dot(normalize(to_point), direction))
    if pattern["kind"] == "cosine":
        return max(cos_angle, 0.0) ** float(pattern["exponent"])
    return 1.0


class Renderer:
    def __init__(self, scene):
        self.scene = scene
        self.width = scene["resolution"]["width"]
        self.height = scene["resolution"]["height"]
        self.camera = scene["camera"]
        self.gbuffer = build_gbuffer(scene)
        self.pyramid = HiZPyramid(self.gbuffer["depth"])
        render_cfg = scene["render"]
        self.max_bounces = int(render_cfg["max_bounces"])
        self.max_distance = float(render_cfg["max_distance"])
        self.thickness = float(render_cfg["thickness"])
        self.max_steps = int(render_cfg["max_steps"])
        self.background = np.asarray(render_cfg["background_color"], dtype=np.float64)
        self.antenna = scene["antenna"]
        fov = float(self.camera["fov_y_deg"]) * np.pi / 180.0
        half_h = np.tan(fov * 0.5)
        half_w = half_h * (float(self.width) / float(self.height))
        self.fx = self.width / (2.0 * half_w)
        self.fy = self.height / (2.0 * half_h)
        self.cam_pos, self.basis_right, self.basis_up, self.basis_forward = (
            look_at_basis(
                self.camera["position"], self.camera["target"], self.camera["up"]
            )
        )

    def _surface_point_cam(self, sx, sy, surface_depth):
        """Camera-space (right, up, forward) coordinates of a pixel's
        surface point."""
        cx, cy = self.width * 0.5, self.height * 0.5
        return np.array(
            [
                (sx - cx) / self.fx * surface_depth,
                (cy - sy) / self.fy * surface_depth,
                surface_depth,
            ]
        )

    def _cam_to_world(self, point_cam):
        return (
            self.cam_pos
            + point_cam[0] * self.basis_right
            + point_cam[1] * self.basis_up
            + point_cam[2] * self.basis_forward
        )

    def _alloc_outputs(self):
        width, height = self.width, self.height
        return {
            "color": np.zeros((height, width, 3), dtype=np.float64),
            "intensity": np.zeros((height, width), dtype=np.float64),
            "visibility": np.zeros((height, width), dtype=np.uint8),
            "path_length": np.zeros((height, width), dtype=np.float64),
            "first_path_length": np.zeros((height, width), dtype=np.float64),
            "first_hit": np.full((height, width, 2), -1, dtype=np.int32),
            "first_hit_point": np.full((height, width, 3), np.nan, dtype=np.float64),
            "hop_pixels": np.full((height, width, self.max_bounces, 2), -1,
                                  dtype=np.int32),
        }

    def _trace_pixel(self, px, py, out, other_min_levels=None, changed0=None):
        width, height = self.width, self.height
        depth = self.gbuffer["depth"]
        normal = self.gbuffer["normal"]
        albedo = self.gbuffer["albedo"]
        refl = self.gbuffer["reflect"]
        obj_id = self.gbuffer["obj_id"]

        if not self.gbuffer["hit_mask"][py, px]:
            out["color"][py, px] = self.background
            out["visibility"][py, px] = VIS_BACKGROUND
            return

        out["visibility"][py, px] = (
            VIS_OBSTACLE if obj_id[py, px] >= 100 else VIS_SURFACE
        )

        origin = self._surface_point_cam(px + 0.5, py + 0.5, depth[py, px])
        view_n = _view_normal(self.camera, normal[py, px])
        direction = normalize(reflect(normalize(origin), view_n))
        ignore_obj = int(obj_id[py, px])

        world_points = [self.cam_pos, self._cam_to_world(origin)]
        throughput = refl[py, px]
        color = np.zeros(3, dtype=np.float64)
        total_len = float(depth[py, px])

        for bounce in range(self.max_bounces):
            probe = {"touched": False}
            hit, hit_data = march_camera_ray(
                self.pyramid,
                obj_id,
                origin,
                direction,
                self.fx,
                self.fy,
                self.width * 0.5,
                self.height * 0.5,
                self.max_distance,
                self.max_steps,
                self.thickness,
                ignore_obj,
                other_min_levels=other_min_levels,
                changed0=changed0,
                probe=probe,
            )
            if probe["touched"] and "touched" in out:
                out["touched"][py, px] = True
            if not hit:
                color += throughput * self.background
                break
            t_hit, hit_sx, hit_sy, hx, hy = hit_data
            hx = min(max(int(hx), 0), width - 1)
            hy = min(max(int(hy), 0), height - 1)
            out["hop_pixels"][py, px, bounce] = (hx, hy)
            if bounce == 0:
                out["first_hit"][py, px] = (hx, hy)
                out["first_path_length"][py, px] = (
                    float(depth[py, px]) + float(t_hit)
                )
                out["first_hit_point"][py, px] = self._cam_to_world(
                    origin + t_hit * direction
                )
            color += throughput * albedo[hy, hx]
            origin = self._surface_point_cam(hx + 0.5, hy + 0.5, depth[hy, hx])
            world_points.append(self._cam_to_world(origin))
            total_len += float(t_hit)
            throughput *= refl[hy, hx]
            if throughput <= 1e-6:
                break
            view_n = _view_normal(self.camera, normal[hy, hx])
            direction = normalize(reflect(direction, view_n))
            ignore_obj = int(obj_id[hy, hx])

        out["color"][py, px] = color
        out["path_length"][py, px] = total_len

        antenna_pos = np.asarray(self.antenna["position"], dtype=np.float64)
        first_point = world_points[1]
        gain = _antenna_gain(self.antenna, first_point - antenna_pos)
        power = 10.0 ** (float(self.antenna["power_dbm"]) / 10.0) * 1e-3
        freq = float(self.antenna["frequency_ghz"])
        wavelength = 0.3 / freq
        radio_path = total_len + float(np.linalg.norm(first_point - antenna_pos))
        fspl = (4.0 * np.pi * max(radio_path, 1e-3) / wavelength) ** 2
        attenuation = throughput if throughput > 0 else 1.0
        out["intensity"][py, px] = power * gain * attenuation / fspl

    def render(self, mask=None, other_min_levels=None, changed0=None):
        """Render all pixels, or only masked pixels when mask is given.

        Pixels outside the mask keep their initial values so callers can
        merge the outputs with previously stored results. When
        other_min_levels/changed0 are given, the outputs include a
        "touched" mask marking pixels whose ray march is sensitive to
        the scene edit.
        """
        out = self._alloc_outputs()
        if other_min_levels is not None or changed0 is not None:
            out["touched"] = np.zeros((self.height, self.width), dtype=bool)
        for py in range(self.height):
            for px in range(self.width):
                if mask is not None and not mask[py, px]:
                    continue
                self._trace_pixel(
                    px, py, out,
                    other_min_levels=other_min_levels,
                    changed0=changed0,
                )
        return out


def compute_occlusion_boundaries(gbuffer):
    """Boundary pixels sit on depth-buffer discontinuities."""
    depth = gbuffer["depth"]
    hit_mask = gbuffer["hit_mask"]
    height, width = depth.shape
    boundary = np.zeros((height, width), dtype=bool)
    for py in range(height):
        for px in range(width):
            for ny, nx in ((py, px + 1), (py + 1, px), (py, px - 1), (py - 1, px)):
                if not (0 <= nx < width and 0 <= ny < height):
                    continue
                if hit_mask[py, px] != hit_mask[ny, nx]:
                    boundary[py, px] = True
                    break
                if not hit_mask[py, px]:
                    continue
                scale = max(depth[py, px], depth[ny, nx])
                if abs(depth[py, px] - depth[ny, nx]) > 0.05 * scale:
                    boundary[py, px] = True
                    break
    return boundary
