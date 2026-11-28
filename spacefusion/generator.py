"""
确定性样本生成器。

固定种子 -> 确定性整数像素 RGB 帧 + 解析真值（清晰参考帧、
光晕真实亮度、航天器轮廓、区域图、位姿、曝光、模糊核）。
不读取任何外部影像。
"""

import json
import os

import numpy as np

from .config import GenConfig
from .geometry import (
    frame_pose,
    gaussian_blur,
    luma,
    motion_blur_kernel,
    object_to_image,
    rasterize_polygon,
)


def _rng(cfg: GenConfig, *parts) -> np.random.Generator:
    seed = cfg.seed
    for p in parts:
        seed = np.random.SeedSequence([seed, int(p)])
        seed = int(seed.generate_state(1)[0])
    return np.random.default_rng(np.random.SeedSequence([cfg.seed, *parts]))


def _fill_polygon(canvas, points, color):
    mask = rasterize_polygon(points, canvas.shape[0], canvas.shape[1])
    canvas[mask] = color
    return mask


def _spacecraft_local_polygons(cfg: GenConfig):
    """物体坐标系下的航天器本体与太阳能板多边形（中心即原点）。"""
    body = np.array(
        [[-16, -12], [14, -10], [18, 0], [12, 12], [-14, 11], [-18, 0]],
        dtype=np.float64,
    )
    left_panel = np.array(
        [[-44, -7], [-21, -7], [-21, 7], [-44, 7]], dtype=np.float64
    )
    right_panel = np.array(
        [[22, -7], [45, -7], [45, 7], [22, 7]], dtype=np.float64
    )
    return body, left_panel, right_panel


def _halo_local_center() -> np.ndarray:
    # 光晕挂在航天器上方，随机体位姿一起运动
    return np.array([2.0, -20.0], dtype=np.float64)


def build_latent_scene(cfg: GenConfig) -> dict:
    """构建与帧无关的潜在场景（星空 + 航天器 + 光晕在物体坐标系定义）。"""
    h, w = cfg.height, cfg.width
    rng = _rng(cfg, 1)

    # ---- 星空背景：确定性位置/亮度的恒星 ----
    n_stars = int(w * h / 260)
    star_x = rng.integers(2, w - 2, size=n_stars)
    star_y = rng.integers(2, h - 2, size=n_stars)
    star_b = rng.integers(120, 255, size=n_stars)
    star_tint = rng.random((n_stars, 3))
    starfield = np.full((h, w, 3), 6, dtype=np.float64)  # 深空底色
    for i in range(n_stars):
        b = float(star_b[i])
        tint = 0.55 + 0.45 * star_tint[i]
        color = np.clip(b * tint, 0, 255)
        starfield[star_y[i], star_x[i]] = color
        if i % 6 == 0:  # 少量 2x2 亮星，提供可测的局部对比度
            yy = min(star_y[i] + 1, h - 1)
            xx = min(star_x[i] + 1, w - 1)
            starfield[yy, xx] = color * 0.8

    body_poly, left_poly, right_poly = _spacecraft_local_polygons(cfg)
    center = np.array([w / 2.0, h / 2.0])
    return {
        "starfield": starfield,
        "body_poly": body_poly,
        "left_panel_poly": left_poly,
        "right_panel_poly": right_poly,
        "halo_center_local": _halo_local_center(),
        "image_center": center,
        "halo_radius": 17.0,
        "body_color": np.array([168.0, 178.0, 196.0]),
        "panel_color": np.array([42.0, 78.0, 150.0]),
        "halo_color": np.array([255.0, 206.0, 120.0]),
        "halo_peak": 238.0,
    }


def render_reference(cfg: GenConfig, scene: dict, pose: dict) -> dict:
    """按位姿渲染清晰参考帧（未做曝光/模糊/噪声），并给出解析区域图。"""
    h, w = cfg.height, cfg.width
    center = scene["image_center"]
    canvas = scene["starfield"].copy()

    body_img = object_to_image(scene["body_poly"], pose, center)
    left_img = object_to_image(scene["left_panel_poly"], pose, center)
    right_img = object_to_image(scene["right_panel_poly"], pose, center)
    panel_mask = np.zeros((h, w), dtype=bool)
    panel_mask |= _fill_polygon(canvas, left_img, scene["panel_color"])
    panel_mask |= _fill_polygon(canvas, right_img, scene["panel_color"])
    body_mask = _fill_polygon(canvas, body_img, scene["body_color"])
    foreground_mask = body_mask | panel_mask

    # 太阳光晕：加性径向渐变，随位姿运动
    halo_c = object_to_image(scene["halo_center_local"][None, :], pose, center)[0]
    yy, xx = np.mgrid[0:h, 0:w]
    dist = np.sqrt((xx - halo_c[0]) ** 2 + (yy - halo_c[1]) ** 2)
    halo_falloff = np.clip(1.0 - dist / scene["halo_radius"], 0.0, 1.0) ** 2
    halo_mask = halo_falloff > 0.02
    # 光晕真实亮度分布：加性光晕项本身的亮度（与渲染严格一致）
    halo_luma_truth = (
        halo_falloff
        * (scene["halo_color"][0] * 0.299
           + scene["halo_color"][1] * 0.587
           + scene["halo_color"][2] * 0.114)
    )
    additive = halo_falloff[..., None] * scene["halo_color"][None, None, :]
    canvas = np.clip(canvas + additive, 0, 255)

    # 解析区域图：边缘带 > 前景 > 光晕 > 背景
    region_map = np.zeros((h, w), dtype=np.uint8)
    region_map[halo_mask] = 1
    region_map[foreground_mask] = 2
    edge_band = _edge_band(foreground_mask)
    region_map[edge_band] = 3

    return {
        "reference": np.clip(np.rint(canvas), 0, 255).astype(np.uint8),
        "latent": canvas,
        "foreground_mask": foreground_mask,
        "body_mask": body_mask,
        "halo_mask": halo_mask,
        "halo_luma_truth": halo_luma_truth,
        "halo_center": halo_c,
        "region_map": region_map,
    }


def _edge_band(mask: np.ndarray, width: int = 1) -> np.ndarray:
    """轮廓边缘带：前景像素的邻域中存在背景像素。"""
    padded = np.pad(mask, 1, mode="constant", constant_values=False)
    neighbor_bg = np.zeros_like(mask, dtype=bool)
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dy == 0 and dx == 0:
                continue
            shifted = padded[1 + dy:1 + dy + mask.shape[0],
                             1 + dx:1 + dx + mask.shape[1]]
            neighbor_bg |= mask & (~shifted)
    return neighbor_bg


def frame_exposure_gain(cfg: GenConfig, frame_index: int) -> float:
    """确定性曝光参数序列（正弦 + 固定抖动），覆盖欠曝到过曝。"""
    rng = _rng(cfg, 2, frame_index)
    t = frame_index / max(cfg.n_frames - 1, 1)
    base = 0.5 * (cfg.gain_min + cfg.gain_max)
    amp = 0.5 * (cfg.gain_max - cfg.gain_min)
    gain = base + amp * np.sin(2.0 * np.pi * t + 0.4)
    gain += float(rng.uniform(-0.06, 0.06))
    return float(np.clip(gain, cfg.gain_min, cfg.gain_max))


def frame_focus_sigma(cfg: GenConfig, frame_index: int) -> float:
    rng = _rng(cfg, 3, frame_index)
    return float(
        cfg.focus_sigma_min
        + (cfg.focus_sigma_max - cfg.focus_sigma_min) * rng.random()
    )


def frame_motion_kernel(cfg: GenConfig, pose: dict) -> np.ndarray:
    speed = abs(pose["angular_velocity_rad"])
    length = min(cfg.max_blur_len,
                 np.rad2deg(speed) * cfg.blur_px_per_deg)
    return motion_blur_kernel(length, pose["angle"] + np.pi / 2.0)


def capture_frame(cfg: GenConfig, latent: np.ndarray, gain: float,
                  focus_sigma: float, motion_kernel: np.ndarray,
                  frame_index: int) -> np.ndarray:
    """曝光 -> 离焦 -> 运动模糊 -> 噪声 -> 整数化，输出 uint8 RGB。"""
    rng = _rng(cfg, 4, frame_index)
    exposed = latent * gain
    defocused = np.empty_like(exposed)
    for c in range(3):
        defocused[..., c] = gaussian_blur(exposed[..., c], focus_sigma)
    blurred = np.empty_like(defocused)
    for c in range(3):
        from .geometry import convolve2d_same
        blurred[..., c] = convolve2d_same(defocused[..., c], motion_kernel)
    noise = rng.normal(0.0, cfg.noise_sigma, size=blurred.shape)
    return np.clip(np.rint(blurred + noise), 0, 255).astype(np.uint8)


def generate_dataset(workdir: str, cfg: GenConfig,
                     gain_overrides: dict | None = None) -> dict:
    """生成完整样本集并持久化到 workdir/frames/。"""
    frames_dir = os.path.join(workdir, "frames")
    os.makedirs(frames_dir, exist_ok=True)
    scene = build_latent_scene(cfg)
    gain_overrides = gain_overrides or {}

    records = []
    for i in range(cfg.n_frames):
        pose = frame_pose(cfg, i)
        rendered = render_reference(cfg, scene, pose)
        gain = float(gain_overrides.get(i, frame_exposure_gain(cfg, i)))
        focus_sigma = frame_focus_sigma(cfg, i)
        kernel = frame_motion_kernel(cfg, pose)
        image = capture_frame(
            cfg, rendered["latent"], gain, focus_sigma, kernel, i
        )
        hist, _ = np.histogram(luma(image), bins=32, range=(0, 255))
        halo_hist, _ = np.histogram(
            luma(image)[rendered["halo_mask"]], bins=32, range=(0, 255)
        )
        frame_dir = os.path.join(frames_dir, f"frame_{i:04d}")
        os.makedirs(frame_dir, exist_ok=True)
        np.save(os.path.join(frame_dir, "image.npy"), image)
        np.save(os.path.join(frame_dir, "reference.npy"),
                rendered["reference"])
        np.save(os.path.join(frame_dir, "region_map.npy"),
                rendered["region_map"])
        np.save(os.path.join(frame_dir, "foreground_mask.npy"),
                rendered["foreground_mask"])
        np.save(os.path.join(frame_dir, "body_mask.npy"),
                rendered["body_mask"])
        np.save(os.path.join(frame_dir, "halo_mask.npy"),
                rendered["halo_mask"])
        np.save(os.path.join(frame_dir, "halo_luma_truth.npy"),
                rendered["halo_luma_truth"])
        np.save(os.path.join(frame_dir, "motion_kernel.npy"), kernel)
        np.save(os.path.join(frame_dir, "luma_hist.npy"), hist.astype(np.int64))
        np.save(os.path.join(frame_dir, "halo_luma_hist.npy"),
                halo_hist.astype(np.int64))
        meta = {
            "frame": i,
            "pose": pose,
            "exposure_gain": gain,
            "focus_sigma": focus_sigma,
            "motion_kernel_size": int(kernel.shape[0]),
            "halo_center": [float(rendered["halo_center"][0]),
                            float(rendered["halo_center"][1])],
            "region_basis": (
                "analytic_polygon_rasterization:edge>foreground>halo>"
                "background; halo from radial falloff around attached center"
            ),
        }
        with open(os.path.join(frame_dir, "meta.json"), "w",
                  encoding="utf-8") as fh:
            json.dump(meta, fh, ensure_ascii=False, indent=2)
        records.append(meta)

    with open(os.path.join(frames_dir, "manifest.json"), "w",
              encoding="utf-8") as fh:
        json.dump(
            {"config": cfg.to_dict(), "frames": records},
            fh, ensure_ascii=False, indent=2,
        )
    return {"frames_dir": frames_dir, "manifest": records, "scene": scene}
