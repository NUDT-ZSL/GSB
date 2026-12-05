"""固定种子的夜间红外拖影样本生成器。

产出：
  - 含匀速与变速运动动物剪影、交错穿行两只个体的帧序列；
  - 孤立亮斑、暗角亮斑、背景暗角与读出噪声；
  - 内嵌解析质心、解析点扩散函数(PSF)、清晰参考帧与轨迹真值。

同一配置重复生成时，所有随机量由固定种子的 ``numpy.random.Generator``
按确定顺序产生，帧数据与真值逐字节一致；全程不访问网络/外部设备。
"""

from dataclasses import dataclass

import numpy as np

from .config import CONFIG, GeneratorConfig


@dataclass
class TrackTruth:
    """一条动物轨迹的解析真值。"""

    track_id: int
    name: str
    positions: np.ndarray          # (n_frames, 2) 质心 (x, y)
    velocities: np.ndarray         # (n_frames, 2)
    psf_angles: np.ndarray         # (n_frames,) 弧度
    psf_lengths: np.ndarray        # (n_frames,) 像素
    psf_kernels: list              # 每帧归一化线性核（小图像）


@dataclass
class Sample:
    """一次样本生成的全部数据与真值。"""

    observed: np.ndarray           # (T, H, W) float32 含噪拖影观测
    sharp: np.ndarray              # (T, H, W) float32 清晰参考帧
    background: np.ndarray        # (H, W)
    tracks: list                   # list[TrackTruth]
    centroids: list                # 每帧 {track_id: (x, y)}
    merged_frames: list            # 两剪影叠压无法分割的帧号
    clutter: list                  # 孤立/暗角亮斑坐标 [(x, y, area), ...]
    noise_sigma: float
    config: GeneratorConfig


def _make_background(cfg: GeneratorConfig) -> np.ndarray:
    """基线灰度 + 光学暗角（中心亮、四周暗）。"""
    h, w = cfg.height, cfg.width
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float64)
    cx, cy = (w - 1) / 2.0, (h - 1) / 2.0
    radius = np.sqrt(((xx - cx) / cx) ** 2 + ((yy - cy) / cy) ** 2)
    bg = cfg.base_level - cfg.vignette * np.clip(radius - 0.55, 0.0, None)
    return bg.astype(np.float64)


def _analytic_trajectories(cfg: GeneratorConfig):
    """返回两条轨迹的逐帧位置与速度（两条在中段交错穿行）。"""
    n = cfg.n_frames
    t = np.arange(n, dtype=np.float64)
    # 轨迹 A：匀速，左下 -> 右上，帧 12 经过画面中心 (160, 140)
    start_a = np.array([28.0, 178.0])
    end_a = np.array([292.0, 102.0])
    u_a = t / (n - 1)
    pos_a = start_a + (end_a - start_a) * u_a[:, None]
    vel_a = np.repeat((end_a - start_a)[None, :] / (n - 1), n, axis=0)

    # 轨迹 B：变速（正弦调制的单调参数），右上 -> 左下，同样经过中心
    start_b = np.array([292.0, 196.0])
    end_b = np.array([28.0, 84.0])
    phase = 2.0 * np.pi * t / (n - 1)
    u_b = t / (n - 1) + 0.08 * np.sin(phase)
    u_b = np.clip(u_b, 0.0, 1.0)
    pos_b = start_b + (end_b - start_b) * u_b[:, None]
    du = np.gradient(u_b)
    vel_b = (end_b - start_b)[None, :] * du[:, None]
    return (pos_a, vel_a), (pos_b, vel_b)


def _silhouette_local(heading: np.ndarray) -> np.ndarray:
    """构造以自身质心为原点的动物剪影局部坐标（身体椭圆 + 头部圆）。

    返回相对质心的像素偏移数组 (K, 2)，列方向为 (dx, dy)。
    """
    angle = np.arctan2(heading[1], heading[0])
    cos_a, sin_a = np.cos(angle), np.sin(angle)
    body_a, body_b = 14.0, 8.0
    head_r, head_dx = 5.0, 12.0
    range_xy = np.arange(-20, 21, dtype=np.float64)
    gx, gy = np.meshgrid(range_xy, range_xy)
    body = (gx / body_a) ** 2 + (gy / body_b) ** 2 <= 1.0
    head = (gx - head_dx) ** 2 + gy ** 2 <= head_r ** 2
    mask = body | head
    lx, ly = gx[mask], gy[mask]
    # 局部坐标旋转到世界方向
    wx = cos_a * lx - sin_a * ly
    wy = sin_a * lx + cos_a * ly
    local = np.stack([wx, wy], axis=1)
    # 把剪影自身质心平移到原点，保证放置后质心即解析质心
    local -= local.mean(axis=0, keepdims=True)
    return local


def _rasterize(canvas: np.ndarray, center: np.ndarray, heading: np.ndarray,
               intensity: float) -> None:
    """把剪影按最近邻栅格化叠加到 canvas（原地）。"""
    h, w = canvas.shape
    local = _silhouette_local(heading)
    pts = np.rint(local + center[None, :]).astype(np.int64)
    valid = (pts[:, 0] >= 0) & (pts[:, 0] < w) & \
            (pts[:, 1] >= 0) & (pts[:, 1] < h)
    xs, ys = pts[valid, 0], pts[valid, 1]
    np.add.at(canvas, (ys, xs), intensity)


def _line_kernel(p0: np.ndarray, p1: np.ndarray) -> np.ndarray:
    """由曝光区间起止位置生成归一化线性 PSF（小图像，和为 1）。"""
    delta = p1 - p0
    length = float(np.hypot(delta[0], delta[1]))
    steps = max(int(np.ceil(length)) + 1, 2)
    pts = p0[None, :] + delta[None, :] * np.linspace(0, 1, steps)[:, None]
    rint = np.rint(pts).astype(np.int64)
    min_xy = rint.min(axis=0)
    max_xy = rint.max(axis=0)
    kernel = np.zeros((max_xy[1] - min_xy[1] + 1,
                       max_xy[0] - min_xy[0] + 1), dtype=np.float64)
    for x, y in rint:
        kernel[y - min_xy[1], x - min_xy[0]] += 1.0
    kernel /= kernel.sum()
    return kernel


def _exposure_positions(positions: np.ndarray, frame: int,
                        exposure: float, substeps: int):
    """曝光区间 [t-exposure/2, t+exposure/2] 内各子时刻的位置（线性插值）。"""
    n = positions.shape[0]
    ts = frame + np.linspace(-0.5, 0.5, substeps) * exposure
    ts_clip = np.clip(ts, 0, n - 1)
    lo = np.floor(ts_clip).astype(np.int64)
    hi = np.clip(lo + 1, 0, n - 1)
    frac = (ts_clip - lo)[:, None]
    return positions[lo] * (1 - frac) + positions[hi] * frac


def generate_sample(cfg: GeneratorConfig = CONFIG) -> Sample:
    """按固定配置生成一套夜间红外拖影样本。"""
    rng = np.random.default_rng(cfg.seed)
    h, w, n = cfg.height, cfg.width, cfg.n_frames
    background = _make_background(cfg)
    (pos_a, vel_a), (pos_b, vel_b) = _analytic_trajectories(cfg)

    # 固定的孤立亮斑与暗角亮斑（逐帧静止）
    clutter = [(40.0, h - 22.0, 9), (w - 16.0, 20.0, 7)]

    observed = np.zeros((n, h, w), dtype=np.float64)
    sharp = np.zeros((n, h, w), dtype=np.float64)
    centroids = []
    merged_frames = []
    track_truths = []

    for track_id, (name, positions, velocities) in [
            (0, ("A_const", pos_a, vel_a)),
            (1, ("B_variable", pos_b, vel_b))]:
        angles, lengths, kernels = [], [], []
        for f in range(n):
            sub = _exposure_positions(positions, f, cfg.exposure,
                                      cfg.psf_substeps)
            delta = sub[-1] - sub[0]
            length = float(np.hypot(delta[0], delta[1]))
            angle = float(np.arctan2(delta[1], delta[0]))
            angles.append(angle)
            lengths.append(length)
            kernels.append(_line_kernel(sub[0], sub[-1]))
        track_truths.append(TrackTruth(
            track_id=track_id, name=name, positions=positions.copy(),
            velocities=velocities.copy(),
            psf_angles=np.array(angles), psf_lengths=np.array(lengths),
            psf_kernels=kernels))

    for f in range(n):
        obs_canvas = np.zeros((h, w), dtype=np.float64)
        sharp_canvas = np.zeros((h, w), dtype=np.float64)
        frame_centroid = {}

        for truth, positions, velocities in [
                (track_truths[0], pos_a, vel_a),
                (track_truths[1], pos_b, vel_b)]:
            center = positions[f]
            heading = velocities[f]
            frame_centroid[truth.track_id] = (float(center[0]),
                                              float(center[1]))
            # 清晰参考：当前位置的锐利剪影
            _rasterize(sharp_canvas, center, heading, cfg.animal_intensity)
            # 拖影观测：曝光区间各子时刻剪影累加
            sub = _exposure_positions(positions, f, cfg.exposure,
                                      cfg.psf_substeps)
            per_step = cfg.animal_intensity / len(sub)
            for p in sub:
                _rasterize(obs_canvas, p, heading, per_step)

        # 静止亮斑（孤立亮斑 + 暗角亮斑），清晰/观测中一致出现
        for cx, cy, area in clutter:
            r = max(1, int(np.sqrt(area / np.pi)))
            yy, xx = np.ogrid[:h, :w]
            spot = (xx - cx) ** 2 + (yy - cy) ** 2 <= r ** 2
            obs_canvas[spot] += cfg.clutter_intensity
            sharp_canvas[spot] += cfg.clutter_intensity

        if np.hypot(*(pos_a[f] - pos_b[f])) < 24.0:
            merged_frames.append(f)
        centroids.append(frame_centroid)

        noise = rng.normal(0.0, cfg.noise_sigma, size=(h, w))
        obs_frame = background + cfg.gain * obs_canvas + noise
        sharp_frame = background + cfg.gain * sharp_canvas
        observed[f] = np.clip(obs_frame, 0, 255)
        sharp[f] = np.clip(sharp_frame, 0, 255)

    observed = observed.astype(np.float32)
    sharp = sharp.astype(np.float32)
    return Sample(observed=observed, sharp=sharp, background=background,
                  tracks=track_truths, centroids=centroids,
                  merged_frames=merged_frames, clutter=clutter,
                  noise_sigma=cfg.noise_sigma, config=CONFIG)

