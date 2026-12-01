"""仅依赖 NumPy/Pillow 的确定性软件渲染器。

- 逐三角形 z-buffer 光栅化，输出 RGB 照片、类别标签图与深度缓冲；
- 金属 Blinn-Phong 着色 + 确定性颗粒/拉丝细节，为 Harris 特征提供纹理；
- 天空渐变、混凝土地面、接缝与柔和投影；
- 行人/树木作为带类别标签的 3D 物体参与同一深度缓冲，遮挡关系正确；
- ``rasterize_part_labels`` 供分割模块用估计位姿投影部件覆盖。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image

from .geometry import Mesh, normalize

LABEL_BACKGROUND = 0
LABEL_TREE = 90
LABEL_PEDESTRIAN = 91

KEY_LIGHT = normalize(np.array([-0.45, 0.82, 0.38]))
FILL_LIGHT = normalize(np.array([0.62, 0.30, -0.42]))


@dataclass
class RenderObject:
    mesh: Mesh
    label: int
    albedo: tuple[float, float, float] = (0.6, 0.6, 0.6)
    unlit: bool = False
    metalness: float = 0.85
    shininess: int = 60
    smooth: bool = True
    kind: str = "metal"
    grain: float = 0.035
    shadow_blobs: list[dict] = field(default_factory=list)


@dataclass
class RasterResult:
    rgb: np.ndarray          # uint8 (H,W,3)
    labels: np.ndarray       # int32 (H,W)
    depth: np.ndarray        # float32 (H,W) 相机 z（米），inf 为背景


def ground_mesh(size: float = 90.0) -> Mesh:
    h = size / 2.0
    verts = np.array([[-h, 0.0, -h], [h, 0.0, -h], [h, 0.0, h], [-h, 0.0, h]])
    faces = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int64)
    normals = np.tile(np.array([0.0, 1.0, 0.0]), (4, 1))
    return Mesh(verts, faces, normals, "ground")


def sky_gradient(width: int, height: int) -> np.ndarray:
    t = np.linspace(0.0, 1.0, height)[:, None, None]
    top = np.array([0.34, 0.50, 0.70], dtype=np.float32)
    horizon = np.array([0.83, 0.87, 0.91], dtype=np.float32)
    rgb = horizon[None, None, :] * (1 - t) + top[None, None, :] * t
    return np.broadcast_to(rgb, (height, width, 3)).copy().astype(np.float32)


def _hash_noise(p: np.ndarray) -> np.ndarray:
    x = np.sin(p[..., 0] * 127.1 + p[..., 1] * 311.7 + p[..., 2] * 74.7) * 43758.5453
    return x - np.floor(x)


def _shade_pixels(
    obj: RenderObject,
    Pw: np.ndarray,
    Nw: np.ndarray,
    C: np.ndarray,
    win: np.ndarray,
) -> np.ndarray:
    """对获胜像素计算着色，返回 float32 (n_win,3)，取值 0..1。"""
    p = Pw[win]
    n = Nw[win]
    n = n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-9)
    base = np.asarray(obj.albedo, dtype=np.float32)[None, :]

    if obj.unlit:
        return np.broadcast_to(base, (p.shape[0], 3)).copy()

    if obj.kind == "ground":
        noise = _hash_noise(p * 7.0)
        col = base * (0.92 + 0.16 * noise[:, None])
        # 混凝土接缝（1.2m 网格）
        fx = np.abs(np.mod(p[:, 0] / 1.2 + 0.5, 1.0) - 0.5) * 1.2
        fz = np.abs(np.mod(p[:, 2] / 1.2 + 0.5, 1.0) - 0.5) * 1.2
        joint = (fx < 0.018) | (fz < 0.018)
        col[joint] *= 0.72
        # 柔和投影斑
        shadow = np.zeros(p.shape[0], dtype=np.float32)
        for blob in obj.shadow_blobs:
            dx = p[:, 0] - blob["cx"]
            dz = p[:, 2] - blob["cz"]
            ang = blob.get("angle", 0.0)
            ca, sa = np.cos(ang), np.sin(ang)
            rx = dx * ca + dz * sa
            rz = -dx * sa + dz * ca
            q = (rx / blob["rx"]) ** 2 + (rz / blob["rz"]) ** 2
            shadow += blob.get("strength", 0.35) * np.exp(-q * 1.15)
        col *= (1.0 - np.clip(shadow, 0.0, 0.65)[:, None])
        return np.clip(col, 0.0, 1.0)

    ndl = np.clip(n @ KEY_LIGHT, 0.0, 1.0)
    ndl2 = np.clip(n @ FILL_LIGHT, 0.0, 1.0)
    ambient = 0.40 + 0.10 * np.clip(n[:, 1], 0.0, 1.0)
    diffuse = ambient + 0.80 * ndl + 0.14 * ndl2
    col = base * diffuse[:, None]

    view_dir = C[None, :] - p
    view_dir = view_dir / np.maximum(np.linalg.norm(view_dir, axis=1, keepdims=True), 1e-9)
    half = KEY_LIGHT[None, :] + view_dir
    half = half / np.maximum(np.linalg.norm(half, axis=1, keepdims=True), 1e-9)
    spec = np.power(np.clip(np.sum(n * half, axis=1), 0.0, 1.0), obj.shininess)
    spec_strength = obj.metalness * 0.85
    spec_tint = 0.35 + 0.65 * base
    col += spec[:, None] * spec_strength * spec_tint

    grain = _hash_noise(p * 90.0) - 0.5
    col *= 1.0 + obj.grain * grain[:, None]
    return np.clip(col, 0.0, 1.0)


def rasterize(
    objects: list[RenderObject],
    R_wc: np.ndarray,
    C: np.ndarray,
    K: np.ndarray,
    width: int,
    height: int,
    shade: bool = True,
) -> RasterResult:
    """光栅化一组物体。``shade=False`` 时只写标签与深度（供分割用）。"""
    W, H = int(width), int(height)
    C = np.asarray(C, dtype=np.float64)
    if shade:
        color = sky_gradient(W, H)
    else:
        color = None
    labels = np.zeros((H, W), dtype=np.int32)
    depth_buf = np.full((H, W), np.inf, dtype=np.float32)

    fx, fy, cx, cy = K[0, 0], K[1, 1], K[0, 2], K[1, 2]

    for obj in objects:
        mesh = obj.mesh
        verts = mesh.vertices
        Vc = (R_wc @ (verts - C).T).T  # (V,3) 相机坐标
        zc = Vc[:, 2]
        with np.errstate(divide="ignore", invalid="ignore"):
            uv = np.stack([fx * Vc[:, 0] / zc + cx, fy * Vc[:, 1] / zc + cy], axis=1)

        if obj.smooth:
            vnorm = mesh.vertex_normals
        else:
            vnorm = None

        for fi in range(len(mesh.faces)):
            ia, ib, ic = mesh.faces[fi]
            z0, z1, z2 = zc[ia], zc[ib], zc[ic]
            if z0 <= 0.05 or z1 <= 0.05 or z2 <= 0.05:
                continue
            u0, v0 = uv[ia]
            u1, v1 = uv[ib]
            u2, v2 = uv[ic]
            xmin = max(0, int(np.floor(min(u0, u1, u2))))
            xmax = min(W - 1, int(np.ceil(max(u0, u1, u2))))
            ymin = max(0, int(np.floor(min(v0, v1, v2))))
            ymax = min(H - 1, int(np.ceil(max(v0, v1, v2))))
            if xmax < xmin or ymax < ymin:
                continue

            px = np.arange(xmin, xmax + 1, dtype=np.float64) + 0.5
            py = np.arange(ymin, ymax + 1, dtype=np.float64) + 0.5
            gx, gy = np.meshgrid(px, py)
            denom = (v1 - v2) * (u0 - u2) + (u2 - u1) * (v0 - v2)
            if abs(denom) < 1e-9:
                continue
            w0 = ((v1 - v2) * (gx - u2) + (u2 - u1) * (gy - v2)) / denom
            w1 = ((v2 - v0) * (gx - u2) + (u0 - u2) * (gy - v2)) / denom
            w2 = 1.0 - w0 - w1
            inside = (w0 >= -1e-4) & (w1 >= -1e-4) & (w2 >= -1e-4)
            if not np.any(inside):
                continue

            inv_z = w0 / z0 + w1 / z1 + w2 / z2
            z_tri = 1.0 / np.maximum(inv_z, 1e-12)
            z_slice = depth_buf[ymin : ymax + 1, xmin : xmax + 1]
            win = inside & (z_tri < z_slice)
            if not np.any(win):
                continue

            z_slice[win] = z_tri[win].astype(np.float32)
            labels[ymin : ymax + 1, xmin : xmax + 1][win] = int(obj.label)

            if shade and color is not None:
                if vnorm is not None:
                    n0, n1, n2 = vnorm[ia], vnorm[ib], vnorm[ic]
                    Nw = (
                        (w0[..., None] * n0 / z0
                         + w1[..., None] * n1 / z1
                         + w2[..., None] * n2 / z2)
                        / inv_z[..., None]
                    )
                    Pw = (
                        (w0[..., None] * verts[ia] / z0
                         + w1[..., None] * verts[ib] / z1
                         + w2[..., None] * verts[ic] / z2)
                        / inv_z[..., None]
                    )
                else:
                    fn = normalize(np.cross(verts[ib] - verts[ia], verts[ic] - verts[ia]))
                    Nw = np.broadcast_to(fn, gx.shape + (3,)).copy()
                    Pw = (
                        (w0[..., None] * verts[ia]
                         + w1[..., None] * verts[ib]
                         + w2[..., None] * verts[ic])
                    )
                shaded = _shade_pixels(obj, Pw, Nw, C, win)
                c_slice = color[ymin : ymax + 1, xmin : xmax + 1]
                c_slice[win] = shaded

    rgb = np.clip(color * 255.0, 0, 255).astype(np.uint8) if shade else np.zeros((H, W, 3), np.uint8)
    return RasterResult(rgb=rgb, labels=labels, depth=depth_buf)


def rasterize_part_labels(
    model,
    R_wc: np.ndarray,
    C: np.ndarray,
    K: np.ndarray,
    width: int,
    height: int,
) -> RasterResult:
    """用模型全部部件做深度标签光栅化，标签值 = 部件序号 + 1。"""
    objects = [
        RenderObject(mesh=p.mesh, label=i + 1, smooth=True, kind="metal")
        for i, p in enumerate(model.parts)
    ]
    return rasterize(objects, R_wc, C, K, width, height, shade=False)


def save_png(array: np.ndarray, path: str | Path, mode: str | None = None) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if array.dtype != np.uint8:
        arr = np.clip(array, 0, 255).astype(np.uint8)
    else:
        arr = array
    img = Image.fromarray(arr, mode=mode) if mode else Image.fromarray(arr)
    img.save(path, format="PNG", optimize=False, compress_level=6)
    return path


def save_label_png(labels: np.ndarray, path: str | Path) -> Path:
    """把类别标签保存为 P 模式 PNG（确定性调色板）。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    pal = np.zeros((256, 3), dtype=np.uint8)
    pal[0] = (24, 24, 28)
    part_colors = [
        (230, 57, 70), (29, 127, 214), (255, 176, 0), (0, 168, 112),
        (138, 84, 255), (255, 110, 199), (0, 199, 190),
    ]
    for i, c in enumerate(part_colors, start=1):
        pal[i] = c
    pal[LABEL_TREE] = (34, 139, 34)
    pal[LABEL_PEDESTRIAN] = (255, 255, 255)
    img = Image.fromarray(labels.astype(np.uint8), mode="P")
    img.putpalette(pal.reshape(-1).tolist())
    img.save(path, format="PNG", optimize=False, compress_level=6)
    return path
