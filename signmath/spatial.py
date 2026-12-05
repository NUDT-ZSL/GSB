"""头部朝向旋转 + 矢量基幅值平移（VBAP）+ 球面距离衰减的四声道增益。

坐标与角度约定见 :mod:`signmath.samples` 模块文档。本模块的向量化实现与
:func:`signmath.verify.analytical_rotate_angles_scalar` 的标量解析公式互为独立
核对路径。
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .config import Config
from .extraction import weight_matrix
from .samples import SampleBundle


def focal_pixels(cfg: Config) -> float:
    return (cfg.width / 2.0) / math.tan(math.radians(cfg.hfov_deg / 2.0))


def pixel_center_to_world(cx: float, cy: float, cfg: Config) -> tuple[np.ndarray, float]:
    """把画面像素中心映射为屏幕平面上的世界单位方向与距离（米）。

    屏幕位于 ``Z=-D``，像素焦距 ``f_px`` 由水平视场角标定；像素到米的比例为
    ``D / f_px``。返回单位方向向量 ``d_w`` 与观看者到该点的球面距离 ``r``。
    """
    f_px = focal_pixels(cfg)
    dx_px = cx - cfg.width / 2.0
    dy_up_px = cfg.height / 2.0 - cy
    meters_per_pixel = cfg.screen_distance_m / f_px
    dx_m = dx_px * meters_per_pixel
    dy_m = dy_up_px * meters_per_pixel
    dz_m = -cfg.screen_distance_m
    distance = math.sqrt(dx_m * dx_m + dy_m * dy_m + dz_m * dz_m)
    direction = np.array([dx_m, dy_m, dz_m], dtype=np.float64) / distance
    return direction, distance


def angles_from_vector(direction: np.ndarray) -> tuple[float, float]:
    """单位向量 -> (方位角 deg, 仰角 deg)。"""
    x, y, z = (float(v) for v in direction)
    az = math.degrees(math.atan2(x, -z))
    el = math.degrees(math.atan2(y, math.hypot(x, z)))
    return az, el


def spherical_vector(az_deg: float, el_deg: float) -> np.ndarray:
    """角度 -> 本项目约定的单位向量。"""
    az = math.radians(az_deg)
    el = math.radians(el_deg)
    return np.array([
        math.cos(el) * math.sin(az),
        math.sin(el),
        -math.cos(el) * math.cos(az),
    ], dtype=np.float64)


def rotate_world_to_head(d_world: np.ndarray, yaw_deg: float, pitch_deg: float) -> np.ndarray:
    """把世界坐标系方向旋转到头部坐标系。

    头部姿态 ``R_hw = R_y(ψ) R_x(φ)``（ψ 偏航、φ 俯仰），故
    ``d_head = R_x(-φ) R_y(-ψ) d_world``。
    正偏航使视线转向画面左侧，正俯仰使视线向上。
    """
    psi = math.radians(yaw_deg)
    phi = math.radians(pitch_deg)
    cpsi, spsi = math.cos(psi), math.sin(psi)
    cphi, sphi = math.cos(phi), math.sin(phi)

    ry_neg = np.array([
        [cpsi, 0.0, -spsi],
        [0.0, 1.0, 0.0],
        [spsi, 0.0, cpsi],
    ], dtype=np.float64)
    rx_neg = np.array([
        [1.0, 0.0, 0.0],
        [0.0, cphi, sphi],
        [0.0, -sphi, cphi],
    ], dtype=np.float64)
    return rx_neg @ ry_neg @ d_world


def speaker_vectors(cfg: Config) -> np.ndarray:
    """四声道基向量（头部坐标系，水平布局 FL/FR/RL/RR）。"""
    return np.stack([spherical_vector(az, 0.0) for az in cfg.speaker_az_deg], axis=0)


def vbap_gains(d_head: np.ndarray, speakers: np.ndarray) -> np.ndarray:
    """矢量基幅值平移：取声源方向与各声道基向量的正投影并归一化到平方和为 1。

    对本布局中相邻 90° 的扬声器对，该投影系数与标准 VBAP 配对基系数完全一致
    （``cos(Δθ) = sin(相邻夹角)``），且天然保持恒功率。
    """
    raw = np.maximum(speakers @ d_head, 0.0)
    norm = float(np.sqrt(np.sum(raw * raw)))
    if norm <= 1e-12:
        raise ValueError("声源方向不在任何声道基的支撑范围内")
    return raw / norm


def distance_attenuation(distance_m: float, cfg: Config) -> float:
    """球面波幅度衰减 ``r_ref / r``，并设最小距离防止近场发散。"""
    return cfg.r_ref_m / max(distance_m, cfg.r_min_m)


def circular_mean_azimuth(azimuths: np.ndarray, weights: np.ndarray) -> float:
    """按能量权重求圆周平均方位角（度）。"""
    radians = np.radians(azimuths)
    sin_sum = float(np.sum(weights * np.sin(radians)))
    cos_sum = float(np.sum(weights * np.cos(radians)))
    if abs(sin_sum) + abs(cos_sum) <= 1e-15:
        return float("nan")
    return math.degrees(math.atan2(sin_sum, cos_sum))


def compute_spatial(sample: SampleBundle, objects: list[dict[str, Any]],
                    boxes: np.ndarray, cfg: Config,
                    frame_indices: np.ndarray | None = None) -> dict[str, Any]:
    """逐帧计算全部声源的方位、平移增益与四声道增益。

    传入 ``frame_indices`` 时只计算这些帧（供局部重算复用），返回数组第一维
    与 ``frame_indices`` 等长；默认计算全部 ``T`` 帧。
    """
    total_frames = cfg.n_frames
    if frame_indices is None:
        frame_indices = np.arange(total_frames, dtype=np.int64)
    frame_indices = np.asarray(frame_indices, dtype=np.int64)
    frame_count = frame_indices.shape[0]
    object_count = len(objects)

    times = frame_indices / cfg.fps
    weights_full = weight_matrix(objects, np.arange(total_frames) / cfg.fps)
    weights = weights_full[frame_indices]

    speakers = speaker_vectors(cfg)
    world_az = np.full((frame_count, object_count), np.nan, dtype=np.float64)
    world_el = np.full((frame_count, object_count), np.nan, dtype=np.float64)
    head_az = np.full((frame_count, object_count), np.nan, dtype=np.float64)
    head_el = np.full((frame_count, object_count), np.nan, dtype=np.float64)
    distances = np.zeros((frame_count, object_count), dtype=np.float64)
    attenuations = np.zeros((frame_count, object_count), dtype=np.float64)
    pan = np.zeros((frame_count, object_count, cfg.n_channels), dtype=np.float64)
    gains = np.zeros((frame_count, object_count, cfg.n_channels), dtype=np.float64)

    for row, frame_index in enumerate(frame_indices):
        yaw = float(sample.head[int(frame_index), 0])
        pitch = float(sample.head[int(frame_index), 1])
        for obj_index in range(object_count):
            box = boxes[obj_index, int(frame_index)]
            if int(box[0]) < 0:
                continue
            cx = float(box[0] + box[2] / 2.0)
            cy = float(box[1] + box[3] / 2.0)
            d_world, distance = pixel_center_to_world(cx, cy, cfg)
            az_w, el_w = angles_from_vector(d_world)
            d_head = rotate_world_to_head(d_world, yaw, pitch)
            az_h, el_h = angles_from_vector(d_head)
            pan_gain = vbap_gains(d_head, speakers)
            attenuation = distance_attenuation(distance, cfg)
            weight = float(weights[row, obj_index])

            world_az[row, obj_index] = az_w
            world_el[row, obj_index] = el_w
            head_az[row, obj_index] = az_h
            head_el[row, obj_index] = el_h
            distances[row, obj_index] = distance
            attenuations[row, obj_index] = attenuation
            pan[row, obj_index] = pan_gain
            gains[row, obj_index] = weight * attenuation * pan_gain

    energy = (weights * attenuations) ** 2
    total_energy = energy.sum(axis=1)
    focus_index = np.full(frame_count, -1, dtype=np.int64)
    main_az = np.full(frame_count, np.nan, dtype=np.float64)
    main_share = np.zeros(frame_count, dtype=np.float64)
    centroid_az = np.full(frame_count, np.nan, dtype=np.float64)
    for row in range(frame_count):
        if total_energy[row] <= 1e-15:
            continue
        focus = int(np.argmax(energy[row]))
        focus_index[row] = focus
        main_az[row] = head_az[row, focus]
        main_share[row] = float(energy[row, focus] / total_energy[row])
        centroid_az[row] = circular_mean_azimuth(head_az[row], energy[row])

    channel_curve = gains.sum(axis=1)
    return {
        "frame_indices": frame_indices,
        "times_s": times,
        "weights": weights,
        "world_az": world_az,
        "world_el": world_el,
        "head_az": head_az,
        "head_el": head_el,
        "distance_m": distances,
        "attenuation": attenuations,
        "pan": pan,
        "gains": gains,
        "energy": energy,
        "total_energy": total_energy,
        "focus_index": focus_index,
        "main_az": main_az,
        "main_share": main_share,
        "centroid_az": centroid_az,
        "channel_curve": channel_curve,
        "speaker_az_deg": list(cfg.speaker_az_deg),
        "channel_names": list(cfg.channel_names),
    }
