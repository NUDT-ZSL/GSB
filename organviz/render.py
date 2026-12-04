"""渲染：正交相机下逐面片漫反射着色与光栅化，逐像素记录器官编号与深度."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .model import Organ, Sample


@dataclass
class Camera:
    right: np.ndarray
    up: np.ndarray
    forward: np.ndarray  # 指向场景
    eye: np.ndarray
    half_height: float
    resolution: int
    name: str = ""

    @classmethod
    def from_config(cls, cfg: dict, resolution: int) -> "Camera":
        eye = np.array(cfg["eye"], dtype=np.float64)
        center = np.array(cfg["center"], dtype=np.float64)
        up = np.array(cfg["up"], dtype=np.float64)
        forward = center - eye
        forward /= np.linalg.norm(forward)
        right = np.cross(forward, up)
        right /= np.linalg.norm(right)
        true_up = np.cross(right, forward)
        return cls(right, true_up, forward, eye, float(cfg["half_height"]), resolution,
                   cfg.get("name", ""))

    def project(self, points: np.ndarray):
        """世界坐标 -> (px, py, depth)；px/py 为浮点像素坐标，depth 沿视线增大."""
        rel = points - self.eye
        x = rel @ self.right
        y = rel @ self.up
        depth = rel @ self.forward
        scale = self.resolution / (2.0 * self.half_height)
        aspect = 1.0  # 正方形画布
        px = (x / (self.half_height * aspect) * 0.5 + 0.5) * self.resolution
        py = (0.5 - y / self.half_height * 0.5) * self.resolution
        _ = scale
        return px, py, depth


@dataclass
class OrganRender:
    oid: int
    depth: np.ndarray  # (R,R) inf 表示无像素
    color: np.ndarray  # (R,R,3)
    front_faces: int
    back_faces: int
    plane_clipped: int  # 被切面裁掉的片元归属三角形数

    @property
    def mask(self) -> np.ndarray:
        return np.isfinite(self.depth)

    @property
    def pixel_count(self) -> int:
        return int(self.mask.sum())

    @property
    def front_ratio(self) -> float:
        total = self.front_faces + self.back_faces
        return self.front_faces / total if total else 0.0


def render_organ(organ: Organ, camera: Camera, light_dir: np.ndarray,
                 plane_normal: np.ndarray, plane_offset: float) -> OrganRender:
    res = camera.resolution
    verts = organ.vertices
    faces = organ.faces
    fn = organ.face_normals

    light = light_dir / np.linalg.norm(light_dir)
    # 正面判定：法线朝向相机（与视线反方向同向）
    facing = fn @ (-camera.forward)
    front = facing > 0.0
    front_faces = int(front.sum())
    back_faces = int((~front).sum())

    # 逐面片漫反射
    lam = np.clip(fn @ light, 0.0, 1.0)
    base = np.array(organ.color, dtype=np.float64)
    tri_colors = (0.15 + 0.85 * lam)[:, None] * base[None, :]

    px, py, pz = camera.project(verts)
    # 顶点到切面距离（>offset 侧被裁掉）
    plane_d = verts @ plane_normal

    depth_map = np.full((res, res), np.inf)
    color_map = np.zeros((res, res, 3))
    clipped_tris = 0

    tri_px = px[faces]
    tri_py = py[faces]
    tri_pz = pz[faces]
    tri_pd = plane_d[faces]

    for t in range(len(faces)):
        if not front[t]:
            continue  # 背面剔除
        xs = tri_px[t]
        ys = tri_py[t]
        x0 = max(int(np.floor(xs.min())), 0)
        x1 = min(int(np.ceil(xs.max())) + 1, res)
        y0 = max(int(np.floor(ys.min())), 0)
        y1 = min(int(np.ceil(ys.max())) + 1, res)
        if x0 >= x1 or y0 >= y1:
            continue
        d = np.array([xs[1] * ys[2] - xs[2] * ys[1],
                      xs[2] * ys[0] - xs[0] * ys[2],
                      xs[0] * ys[1] - xs[1] * ys[0]])
        denom = d.sum()
        if abs(denom) < 1e-12:
            continue
        gx, gy = np.meshgrid(np.arange(x0, x1) + 0.5, np.arange(y0, y1) + 0.5)
        w0 = ((xs[1] - gx) * (ys[2] - gy) - (xs[2] - gx) * (ys[1] - gy)) / denom
        w1 = ((xs[2] - gx) * (ys[0] - gy) - (xs[0] - gx) * (ys[2] - gy)) / denom
        w2 = 1.0 - w0 - w1
        inside = (w0 >= -1e-9) & (w1 >= -1e-9) & (w2 >= -1e-9)
        if not inside.any():
            continue
        z = w0 * tri_pz[t, 0] + w1 * tri_pz[t, 1] + w2 * tri_pz[t, 2]
        pd = w0 * tri_pd[t, 0] + w1 * tri_pd[t, 1] + w2 * tri_pd[t, 2]
        keep = inside & (pd <= plane_offset + 1e-9)
        if not keep.any():
            clipped_tris += 1
            continue
        sub_depth = depth_map[y0:y1, x0:x1]
        upd = keep & (z < sub_depth)
        if upd.any():
            sub_depth[upd] = z[upd]
            color_map[y0:y1, x0:x1][upd] = tri_colors[t]

    return OrganRender(organ.oid, depth_map, color_map,
                       front_faces, back_faces, clipped_tris)


@dataclass
class Composite:
    organ_id: np.ndarray  # (R,R) int，-1 背景
    depth: np.ndarray
    image: np.ndarray  # (R,R,3)


def composite(renders: dict[int, OrganRender], resolution: int) -> Composite:
    depth = np.full((resolution, resolution), np.inf)
    oid_map = np.full((resolution, resolution), -1, dtype=np.int64)
    image = np.zeros((resolution, resolution, 3))
    for oid, r in sorted(renders.items()):
        upd = r.depth < depth
        depth[upd] = r.depth[upd]
        oid_map[upd] = oid
        image[upd] = r.color[upd]
    return Composite(oid_map, depth, image)


def render_scene(sample: Sample, visible: set[int], camera: Camera,
                 plane_offset: float) -> tuple[dict[int, OrganRender], Composite]:
    renders: dict[int, OrganRender] = {}
    for oid in sorted(visible):
        organ = sample.organs[oid]
        renders[oid] = render_organ(organ, camera, sample.light_dir,
                                    sample.plane_normal, plane_offset)
    return renders, composite(renders, camera.resolution)
