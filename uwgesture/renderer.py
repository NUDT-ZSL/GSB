"""潜变量时间推进与确定性视频帧解码。

同一固定种子下，潜变量序列与逐帧像素完全一致（业务要求 3）。
帧内容为：水体背景（颜色衰减 + 后向散射）+ 低频波光纹理 + 关节/骨骼前景。
"""

from __future__ import annotations

import struct
import zlib

import numpy as np

from .config import BONES, JOINTS

_LATENT_INERTIA = 0.92
_JOINT_ALBEDO = np.array([1.00, 0.75, 0.35])  # 关节标记反照率（亮橙）
_BONE_ALBEDO = np.array([0.55, 0.35, 0.25])  # 骨骼更暗，避免干扰关节定位


def evolve_latents(seed: int, frames: int, latent_dim: int) -> np.ndarray:
    """沿时间步推进手势运动潜变量：z_{t+1} = rho * z_t + sqrt(1-rho^2) * eps。"""
    rng = np.random.default_rng(seed)
    latents = np.empty((frames, latent_dim))
    latents[0] = rng.standard_normal(latent_dim)
    for f in range(1, frames):
        eps = rng.standard_normal(latent_dim)
        latents[f] = _LATENT_INERTIA * latents[f - 1] + np.sqrt(
            1.0 - _LATENT_INERTIA**2
        ) * eps
    return latents


def _caustic_field(z: np.ndarray, width: int, height: int) -> np.ndarray:
    """由潜变量决定的低频波光纹理（幅度小，不破坏关节定位）。"""
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float64)
    field = np.zeros((height, width))
    for k in range(4):
        u = 2.0 + 6.0 * (0.5 + 0.5 * np.tanh(z[k]))
        v = 2.0 + 6.0 * (0.5 + 0.5 * np.tanh(z[k + 4]))
        phase = 2 * np.pi * (0.5 + 0.5 * np.tanh(z[k + 8]))
        amp = 2.5 * (0.5 + 0.5 * np.tanh(z[k + 12]))
        field += amp * np.sin(2 * np.pi * (u * xx / width + v * yy / height) + phase)
    return field


def _draw_segment(mask_acc: np.ndarray, p0: np.ndarray, p1: np.ndarray, radius: float):
    """在累积掩膜上画线段胶囊区域（骨骼）。"""
    height, width = mask_acc.shape
    x0, y0 = p0
    x1, y1 = p1
    min_x = max(0, int(min(x0, x1) - radius - 1))
    max_x = min(width - 1, int(max(x0, x1) + radius + 1))
    min_y = max(0, int(min(y0, y1) - radius - 1))
    max_y = min(height - 1, int(max(y0, y1) + radius + 1))
    if min_x > max_x or min_y > max_y:
        return
    yy, xx = np.mgrid[min_y : max_y + 1, min_x : max_x + 1].astype(np.float64)
    seg = p1 - p0
    seg_len2 = float(seg @ seg)
    if seg_len2 < 1e-9:
        dist = np.hypot(xx - x0, yy - y0)
    else:
        t = np.clip(
            ((xx - x0) * seg[0] + (yy - y0) * seg[1]) / seg_len2, 0.0, 1.0
        )
        dist = np.hypot(xx - (x0 + t * seg[0]), yy - (y0 + t * seg[1]))
    mask_acc[min_y : max_y + 1, min_x : max_x + 1] = np.maximum(
        mask_acc[min_y : max_y + 1, min_x : max_x + 1],
        np.clip(1.0 - dist / radius, 0.0, 1.0),
    )


def render_frame(
    z: np.ndarray,
    optics_row: dict,
    joints_screen: np.ndarray,
    in_frame: np.ndarray,
    width: int,
    height: int,
    seed: int,
    frame_index: int,
) -> np.ndarray:
    """解码单帧：返回 (height, width, 3) 的 uint8 像素数组。"""
    attenuation = optics_row["attenuation"]  # (3,)
    backscatter = optics_row["backscatter"]  # (3,)
    light = float(optics_row["light"])
    distance = float(optics_row["distance"])

    # 水体背景 = 衰减后的环境光 + 后向散射
    water_albedo = np.array([0.10, 0.30, 0.40])
    background = light * water_albedo * attenuation + backscatter
    frame = np.ones((height, width, 1)) * (background * 255.0)
    frame += _caustic_field(z, width, height)[..., None]

    # 关节标记与骨骼的观测颜色：同样经受颜色衰减与后向散射
    joint_color = (light * _JOINT_ALBEDO * attenuation + backscatter) * 255.0
    bone_color = (light * _BONE_ALBEDO * attenuation + backscatter) * 255.0

    pos = {name: joints_screen[i] for i, name in enumerate(JOINTS)}
    onscreen = {name: in_frame[i] for i, name in enumerate(JOINTS)}

    bone_mask = np.zeros((height, width))
    radius = max(1.5, 3.0 / max(distance, 0.5))
    for a, b in BONES:
        if onscreen[a] and onscreen[b]:
            _draw_segment(bone_mask, pos[a], pos[b], radius)
    frame = frame * (1.0 - bone_mask[..., None]) + bone_color * bone_mask[..., None]

    # 关节高斯斑
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float64)
    sigma = max(1.2, 2.5 / max(distance, 0.5))
    for i, name in enumerate(JOINTS):
        if not onscreen[name]:
            continue
        cx, cy = pos[name]
        blob = np.exp(-((xx - cx) ** 2 + (yy - cy) ** 2) / (2 * sigma * sigma))
        frame = frame * (1.0 - blob[..., None]) + joint_color * blob[..., None]

    # 确定性像素噪声（仅依赖种子与帧号）
    noise_rng = np.random.default_rng((seed * 1_000_003 + frame_index) % (2**63))
    frame += noise_rng.normal(0.0, 1.2, size=frame.shape)
    return np.clip(frame, 0.0, 255.0).astype(np.uint8)


def write_png(path: str, pixels: np.ndarray) -> None:
    """用标准库 zlib 写最小 PNG（RGB8），保证离线可用且字节确定。"""
    height, width, channels = pixels.shape
    assert channels == 3

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    raw = b"".join(
        b"\x00" + pixels[row].tobytes() for row in range(height)
    )
    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 6))
        + chunk(b"IEND", b"")
    )
    with open(path, "wb") as fh:
        fh.write(png)
