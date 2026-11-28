"""位姿几何、多边形栅格化、卷积核与图像重采样（仅 NumPy 实现）。"""

import numpy as np

from .config import LUMA_B, LUMA_G, LUMA_R


def luma(rgb: np.ndarray) -> np.ndarray:
    """RGB(...) -> 亮度图，float64。"""
    arr = np.asarray(rgb, dtype=np.float64)
    return LUMA_R * arr[..., 0] + LUMA_G * arr[..., 1] + LUMA_B * arr[..., 2]


def frame_pose(cfg, frame_index: int) -> dict:
    """解析相机位姿序列：平移、姿态角与角速度（固定公式，逐帧确定）。"""
    t = frame_index
    n = max(cfg.n_frames - 1, 1)
    phase = 2.0 * np.pi * t / n
    tx = cfg.tx_amp * np.sin(phase)
    ty = cfg.ty_amp * np.sin(2.0 * phase + 0.7)
    angle = np.deg2rad(cfg.angle_amp_deg) * np.sin(phase + 0.35)
    # 角速度为姿态角对帧的解析导数
    dphase = 2.0 * np.pi / n
    ang_vel = (
        np.deg2rad(cfg.angle_amp_deg)
        * np.cos(phase + 0.35)
        * dphase
    )
    return {
        "frame": frame_index,
        "tx": float(tx),
        "ty": float(ty),
        "angle": float(angle),
        "angular_velocity_rad": float(ang_vel),
    }


def rot2(theta: float) -> np.ndarray:
    c, s = np.cos(theta), np.sin(theta)
    return np.array([[c, -s], [s, c]], dtype=np.float64)


def image_to_object(points: np.ndarray, pose: dict, center) -> np.ndarray:
    """图像坐标 -> 物体坐标（含绕中心旋转与平移的逆变换）。"""
    c = np.asarray(center, dtype=np.float64)
    return (rot2(-pose["angle"]) @ (np.asarray(points) - c -
            np.array([pose["tx"], pose["ty"]])).T).T


def object_to_image(points: np.ndarray, pose: dict, center) -> np.ndarray:
    c = np.asarray(center, dtype=np.float64)
    return (rot2(pose["angle"]) @ np.asarray(points).T).T + c + np.array(
        [pose["tx"], pose["ty"]]
    )


def rasterize_polygon(points, height: int, width: int) -> np.ndarray:
    """偶数规则点在多边形内判定，返回 bool 掩码（向量化实现）。"""
    pts = np.asarray(points, dtype=np.float64)
    xs = np.arange(width, dtype=np.float64)
    ys = np.arange(height, dtype=np.float64)
    gx, gy = np.meshgrid(xs, ys)
    inside = np.zeros((height, width), dtype=bool)
    n = len(pts)
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        crosses = ((y1 > gy) != (y2 > gy))
        x_intersect = (x2 - x1) * (gy - y1) / (y2 - y1 + 1e-12) + x1
        inside ^= crosses & (gx < x_intersect)
    return inside


def local_mean(arr: np.ndarray, window: int) -> np.ndarray:
    """用积分图实现的局部矩形均值（边界用有效像素数归一化）。"""
    pad = window // 2
    integral = np.zeros((arr.shape[0] + 1, arr.shape[1] + 1), dtype=np.float64)
    integral[1:, 1:] = np.cumsum(np.cumsum(arr, axis=0), axis=1)
    h, w = arr.shape
    y0 = np.clip(np.arange(h) - pad, 0, h)
    y1 = np.clip(np.arange(h) - pad + window, 1, h)
    x0 = np.clip(np.arange(w) - pad, 0, w)
    x1 = np.clip(np.arange(w) - pad + window, 1, w)
    sums = (
        integral[np.ix_(y1, x1)]
        - integral[np.ix_(y0, x1)]
        - integral[np.ix_(y1, x0)]
        + integral[np.ix_(y0, x0)]
    )
    counts = (y1 - y0)[:, None] * (x1 - x0)[None, :]
    return sums / counts


def gaussian_kernel_1d(sigma: float, radius: int | None = None) -> np.ndarray:
    if radius is None:
        radius = max(1, int(np.ceil(3.0 * sigma)))
    x = np.arange(-radius, radius + 1, dtype=np.float64)
    k = np.exp(-0.5 * (x / max(sigma, 1e-6)) ** 2)
    return k / k.sum()


def convolve2d_same(arr: np.ndarray, kernel: np.ndarray) -> np.ndarray:
    """二维相关（等价翻转卷积核后的卷积），零填充，same 尺寸。"""
    kh, kw = kernel.shape
    ph, pw = kh // 2, kw // 2
    padded = np.pad(arr, ((ph, ph), (pw, pw)), mode="edge")
    out = np.zeros_like(arr, dtype=np.float64)
    flipped = kernel[::-1, ::-1]
    for i in range(kh):
        for j in range(kw):
            out += flipped[i, j] * padded[i:i + arr.shape[0], j:j + arr.shape[1]]
    return out


def gaussian_blur(arr: np.ndarray, sigma: float) -> np.ndarray:
    """可分离高斯模糊。"""
    k = gaussian_kernel_1d(sigma)
    ky = k[:, None]
    kx = k[None, :]
    return convolve2d_same(convolve2d_same(arr, ky), kx)


def motion_blur_kernel(length_px: float, angle_rad: float) -> np.ndarray:
    """沿给定角度的线段运动模糊核，归一化；length<2 时退化为单点。"""
    length_px = max(1.0, float(length_px))
    radius = int(np.ceil(length_px / 2.0))
    size = 2 * radius + 1
    kernel = np.zeros((size, size), dtype=np.float64)
    steps = max(int(np.ceil(length_px * 4)), 5)
    dx = 0.5 * np.cos(angle_rad)
    dy = 0.5 * np.sin(angle_rad)
    for s in np.linspace(-length_px / 2.0, length_px / 2.0, steps):
        x = radius + s * np.cos(angle_rad) + dx
        y = radius + s * np.sin(angle_rad) + dy
        xi = int(round(x))
        yi = int(round(y))
        if 0 <= xi < size and 0 <= yi < size:
            kernel[yi, xi] += 1.0
    if kernel.sum() == 0:
        kernel[radius, radius] = 1.0
    return kernel / kernel.sum()


def apply_kernel_rgb(img: np.ndarray, kernel: np.ndarray) -> np.ndarray:
    out = np.empty_like(img, dtype=np.float64)
    for c in range(3):
        out[..., c] = convolve2d_same(img[..., c].astype(np.float64), kernel)
    return out


def warp_to_pose(
    src: np.ndarray,
    src_pose: dict,
    dst_pose: dict,
    center,
    fill: float = 0.0,
    interp: str = "bilinear",
) -> np.ndarray:
    """按已知位姿把 src 重采样到 dst 坐标系（逆映射，绕图像中心旋转）。"""
    h, w = src.shape[:2]
    cx, cy = center
    gx, gy = np.meshgrid(np.arange(w, dtype=np.float64),
                         np.arange(h, dtype=np.float64))
    dst_pts = np.stack([gx.ravel(), gy.ravel()], axis=1)
    obj = image_to_object(dst_pts, dst_pose, center)
    src_pts = object_to_image(obj, src_pose, center)
    sx = src_pts[:, 0].reshape(h, w)
    sy = src_pts[:, 1].reshape(h, w)
    valid = (sx >= 0) & (sx <= w - 1) & (sy >= 0) & (sy <= h - 1)

    if interp == "nearest" or np.issubdtype(src.dtype, np.integer):
        ix = np.clip(np.rint(sx).astype(int), 0, w - 1)
        iy = np.clip(np.rint(sy).astype(int), 0, h - 1)
        if src.ndim == 3:
            out = src[iy, ix].copy()
            out[~valid] = fill
        else:
            out = np.where(valid, src[iy, ix], fill).astype(src.dtype)
        return out

    x0 = np.floor(sx).astype(int)
    y0 = np.floor(sy).astype(int)
    x1 = np.clip(x0 + 1, 0, w - 1)
    y1 = np.clip(y0 + 1, 0, h - 1)
    x0c = np.clip(x0, 0, w - 1)
    y0c = np.clip(y0, 0, h - 1)
    wx = sx - x0
    wy = sy - y0
    if src.ndim == 3:
        wx3 = wx[..., None]
        wy3 = wy[..., None]
        top = src[y0c, x0c] * (1 - wx3) + src[y0c, x1] * wx3
        bot = src[y1, x0c] * (1 - wx3) + src[y1, x1] * wx3
        out = top * (1 - wy3) + bot * wy3
        out[~valid] = fill
    else:
        top = src[y0c, x0c] * (1 - wx) + src[y0c, x1] * wx
        bot = src[y1, x0c] * (1 - wx) + src[y1, x1] * wx
        out = np.where(valid, top * (1 - wy) + bot * wy, fill)
    return out
