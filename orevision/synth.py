"""固定种子样本生成器。

输出目录结构（以 data/sample 为例）::

    dataset.json                         # 序列清单
    cameras.json                         # 相机暗角真值参数（事件变更的对象）
    calibration/calibration_<cam>.json   # 标定板辐照测量点：位置 + 照度真值
    frames/frame_XXXX.png                # 8-bit 灰度帧序列
    frames/frame_XXXX.json               # 随帧参数（帧号/相机/标定点点位）
    truth/contours/frame_XXXX.json       # 颗粒轮廓 + 质心 + 形态直径真值
    truth/vignette_<cam>.npz             # 径向暗角/照度/合成增益场真值

``faulty=True`` 时生成 data/faulty，注入：缺帧、尺寸不一致、帧号断号、
测量点越界、标定点数不足(E_FIT)、照度数据失配(拟合残差)、
左上角额外遮挡(触发 E_FLAT 与暗区边缘残差)。
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Dict, List, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .config import Config
from .optics import camera_fields, default_camera_specs, illuminance_at


def _write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def _polygon_area_centroid(points: np.ndarray) -> Tuple[float, Tuple[float, float]]:
    """鞋带公式求多边形面积与质心（points 为 N×2，顺序闭合与否均可）。"""
    x = points[:, 0]
    y = points[:, 1]
    x2 = np.roll(x, -1)
    y2 = np.roll(y, -1)
    cross = x * y2 - x2 * y
    area2 = float(cross.sum())
    area = abs(area2) * 0.5
    if area < 1e-9:
        return 0.0, (float(x.mean()), float(y.mean()))
    # 有向面积 A = area2/2；多边形质心公式分母为 6A = 3*area2
    cx = float(((x + x2) * cross).sum() / (3.0 * area2))
    cy = float(((y + y2) * cross).sum() / (3.0 * area2))
    return area, (cx, cy)


def region_anchor_centers(width: int, height: int, regions_cfg: Dict[str, Any],
                           rng: np.random.Generator) -> Dict[str, Tuple[float, float]]:
    """在四角 ROI 与中心 ROI 内各取一个颗粒锚点，保证分区统计有样本。"""
    cw = regions_cfg["corner_w_ratio"] * width
    ch = regions_cfg["corner_h_ratio"] * height
    hw = regions_cfg["center_half_w_ratio"] * width
    hh = regions_cfg["center_half_h_ratio"] * height
    margin = 26.0
    boxes = {
        "TL": (margin, margin, cw - margin, ch - margin),
        "TR": (width - cw + margin, margin, width - margin, ch - margin),
        "BL": (margin, height - ch + margin, cw - margin, height - margin),
        "BR": (width - cw + margin, height - ch + margin, width - margin, height - margin),
        "C": (width / 2 - hw + margin, height / 2 - hh + margin,
              width / 2 + hw - margin, height / 2 + hh - margin),
    }
    anchors: Dict[str, Tuple[float, float]] = {}
    for name, (x0, y0, x1, y1) in boxes.items():
        anchors[name] = (float(rng.uniform(x0, max(x0 + 1, x1))),
                         float(rng.uniform(y0, max(y0 + 1, y1))))
    return anchors


def make_particle(rng: np.random.Generator, pid: str, cx: float, cy: float,
                  diameter: float, gray: float) -> Dict[str, Any]:
    """生成带平滑随机轮廓的矿石颗粒真值。"""
    n_ang = 48
    angles = np.linspace(0.0, 2.0 * math.pi, n_ang, endpoint=False)
    r_nom = diameter * 0.5
    p1 = rng.uniform(0.05, 0.16)
    p2 = rng.uniform(0.03, 0.10)
    ph1 = rng.uniform(0.0, 2.0 * math.pi)
    ph2 = rng.uniform(0.0, 2.0 * math.pi)
    shape = (1.0
             + p1 * np.sin(3.0 * angles + ph1)
             + p2 * np.sin(5.0 * angles + ph2)
             + rng.normal(0.0, 0.018, n_ang))
    radii = r_nom * shape
    xs = cx + radii * np.cos(angles)
    ys = cy + radii * np.sin(angles)
    contour = np.stack([xs, ys], axis=1)
    area, centroid = _polygon_area_centroid(contour)
    d_eq = 2.0 * math.sqrt(max(area, 1e-6) / math.pi)
    diff = contour[:, None, :] - contour[None, :, :]
    feret = float(np.hypot(diff[:, :, 0], diff[:, :, 1]).max())
    return {
        "id": pid,
        "centroid": [round(centroid[0], 3), round(centroid[1], 3)],
        "placement_center": [round(cx, 3), round(cy, 3)],
        "diameter_px": round(d_eq, 3),
        "major_axis_px": round(feret, 3),
        "gray": round(float(gray), 2),
        "contour": [[round(float(x), 3), round(float(y), 3)] for x, y in contour],
    }


def plan_particles(cfg: Config, frame_rng: np.random.Generator, frame_no: int) -> List[Dict[str, Any]]:
    gen = cfg.section("generator")
    width, height = int(gen["width"]), int(gen["height"])
    anchors = region_anchor_centers(width, height, cfg.section("regions"), frame_rng)
    particles: List[Dict[str, Any]] = []
    placed: List[Tuple[float, float, float]] = []

    def try_add(cx: float, cy: float, diameter: float) -> bool:
        radius = diameter * 0.5 * 1.18
        if cx - radius < 8 or cx + radius > width - 8 or cy - radius < 8 or cy + radius > height - 8:
            return False
        for px, py, pr in placed:
            if math.hypot(cx - px, cy - py) < 0.92 * (radius + pr):
                return False
        gray = float(frame_rng.uniform(gen["belt_gray_min"], gen["belt_gray_max"])
                      + frame_rng.uniform(gen["ore_contrast_min"], gen["ore_contrast_max"]))
        pid = f"f{frame_no:04d}_p{len(particles):02d}"
        particles.append(make_particle(frame_rng, pid, cx, cy, diameter, gray))
        placed.append((cx, cy, radius))
        return True

    # 每个分区先放一颗锚点颗粒，尺寸偏大以保证暗区边缘残差可观测；
    # 锚点中心需为颗粒半径留出边距，失败时在 ROI 内重采样重试。
    cw = cfg.section("regions")["corner_w_ratio"] * width
    ch = cfg.section("regions")["corner_h_ratio"] * height
    hw = cfg.section("regions")["center_half_w_ratio"] * width
    hh = cfg.section("regions")["center_half_h_ratio"] * height
    anchor_boxes = {
        "TL": (34.0, 34.0, cw - 34.0, ch - 34.0),
        "TR": (width - cw + 34.0, 34.0, width - 34.0, ch - 34.0),
        "BL": (34.0, height - ch + 34.0, cw - 34.0, height - 34.0),
        "BR": (width - cw + 34.0, height - ch + 34.0, width - 34.0, height - 34.0),
        "C": (width / 2 - hw + 30.0, height / 2 - hh + 30.0,
              width / 2 + hw - 30.0, height / 2 + hh - 30.0),
    }
    for region_name, _old in anchors.items():
        x0, y0, x1, y1 = anchor_boxes[region_name]
        placed_anchor = False
        for attempt in range(12):
            diameter = float(frame_rng.uniform(24.0, 46.0)) * (1.0 - 0.04 * attempt)
            ax = float(frame_rng.uniform(x0, max(x0 + 1, x1)))
            ay = float(frame_rng.uniform(y0, max(y0 + 1, y1)))
            if try_add(ax, ay, diameter):
                placed_anchor = True
                break
        if not placed_anchor:
            # 兜底：小尺寸放在 ROI 中心附近
            cx0, cy0 = (x0 + x1) * 0.5, (y0 + y1) * 0.5
            try_add(cx0, cy0, 20.0)

    target = int(frame_rng.integers(gen["particles_per_frame_min"],
                                    gen["particles_per_frame_max"] + 1))
    attempts = 0
    while len(particles) < target and attempts < 400:
        attempts += 1
        diameter = float(frame_rng.uniform(gen["diameter_min_px"], gen["diameter_max_px"]))
        cx = float(frame_rng.uniform(diameter / 2 + 14, width - diameter / 2 - 14))
        cy = float(frame_rng.uniform(diameter / 2 + 14, height - diameter / 2 - 14))
        try_add(cx, cy, diameter)
    return particles


def render_frame_image(width: int, height: int, particles: List[Dict[str, Any]],
                       frame_rng: np.random.Generator, gen_cfg: Dict[str, Any],
                       combined_atten: np.ndarray, extra_atten: np.ndarray | None = None
                       ) -> np.ndarray:
    """渲染单帧：皮带背景 + 纹理矿石 + 乘性光照/暗角 + 传感器噪声，返回 uint8 图。"""
    belt_level = float(frame_rng.uniform(gen_cfg["belt_gray_min"], gen_cfg["belt_gray_max"]))
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    belt = np.full((height, width), belt_level, dtype=np.float32)
    belt += frame_rng.normal(0.0, 2.0, (height, width)).astype(np.float32)
    streak_phase = float(frame_rng.uniform(0.0, 2.0 * math.pi))
    belt += (2.2 * np.sin(xx * 0.085 + streak_phase)
             + 1.2 * np.sin(xx * 0.31 + streak_phase * 1.7)).astype(np.float32)

    ore_layer = np.zeros((height, width), dtype=np.float32)
    hard_mask = Image.new("L", (width, height), 0)
    draw_hard = ImageDraw.Draw(hard_mask)
    for particle in particles:
        contour = np.asarray(particle["contour"], dtype=np.float64)
        pts_int = [(int(round(x)), int(round(y))) for x, y in contour]
        draw_hard.polygon(pts_int, fill=255)
        x0, y0 = contour.min(axis=0)
        x1, y1 = contour.max(axis=0)
        xi0, yi0 = max(0, int(math.floor(x0))), max(0, int(math.floor(y0)))
        xi1, yi1 = min(width, int(math.ceil(x1)) + 1), min(height, int(math.ceil(y1)) + 1)
        if xi1 <= xi0 or yi1 <= yi0:
            continue
        bh, bw = yi1 - yi0, xi1 - xi0
        patch = particle["gray"] + frame_rng.normal(0.0, 5.0, (bh, bw)).astype(np.float32)
        blot_h, blot_w = max(2, bh // 7), max(2, bw // 7)
        blot = frame_rng.normal(0.0, 1.0, (blot_h, blot_w)).astype(np.float32)
        blot_img = Image.fromarray(np.clip(blot * 46.0 + 128.0, 0, 255).astype(np.uint8))
        blot_img = blot_img.resize((bw, bh), Image.Resampling.BILINEAR).filter(ImageFilter.GaussianBlur(2.0))
        patch += (np.asarray(blot_img, dtype=np.float32) - 128.0) * 0.16
        region = np.asarray(hard_mask, dtype=np.uint8)[yi0:yi1, xi0:xi1] > 127
        ore_region = ore_layer[yi0:yi1, xi0:xi1]
        ore_region[region] = patch[region]

    ss = int(gen_cfg.get("ssaa", 2))
    ss_mask = Image.new("L", (width * ss, height * ss), 0)
    draw_ss = ImageDraw.Draw(ss_mask)
    for particle in particles:
        pts = [(float(x) * ss, float(y) * ss) for x, y in particle["contour"]]
        draw_ss.polygon(pts, fill=255)
    alpha_soft = np.asarray(
        ss_mask.resize((width, height), Image.Resampling.LANCZOS), dtype=np.float32
    ) / 255.0

    scene = belt * (1.0 - alpha_soft) + ore_layer * alpha_soft
    scene_img = Image.fromarray(np.clip(scene, 0, 255).astype(np.uint8))
    scene_img = scene_img.filter(ImageFilter.GaussianBlur(float(gen_cfg["edge_soft_blur_sigma"])))
    scene = np.asarray(scene_img, dtype=np.float32)

    attenuation = combined_atten.astype(np.float32)
    if extra_atten is not None:
        attenuation = attenuation * extra_atten.astype(np.float32)
    illuminated = scene * attenuation
    noise_sigma_base = float(gen_cfg.get("sensor_noise_sigma", 4.0))
    dark_boost = float(gen_cfg.get("dark_noise_boost", 0.0))
    sigma_map = noise_sigma_base + dark_boost * (1.0 - np.clip(attenuation, 0.0, 1.0))
    noise = frame_rng.normal(0.0, sigma_map).astype(np.float32)
    shot = frame_rng.normal(0.0, 0.06 * np.sqrt(np.maximum(illuminated, 1.0)),
                            (height, width)).astype(np.float32)
    image = np.clip(illuminated + noise + shot, 0.0, 255.0).astype(np.uint8)
    return image


def make_calibration_points(width: int, height: int, cam_params: Dict[str, Any],
                            rng: np.random.Generator, n_cols: int = 6, n_rows: int = 4
                            ) -> List[Dict[str, Any]]:
    xs = np.linspace(72.0, width - 72.0, n_cols) + rng.uniform(-9.0, 9.0, n_cols)
    ys = np.linspace(56.0, height - 56.0, n_rows) + rng.uniform(-7.0, 7.0, n_rows)
    grid_x, grid_y = np.meshgrid(xs, ys)
    xy = np.stack([grid_x.ravel(), grid_y.ravel()], axis=1)
    values = illuminance_at(xy, width, height, cam_params)
    points = []
    for idx, ((x, y), value) in enumerate(zip(xy, values), start=1):
        points.append({
            "id": f"P{idx:02d}",
            "x": round(float(x), 2),
            "y": round(float(y), 2),
            "illuminance": round(float(value), 2),
        })
    return points


def tl_obstruction_field(width: int, height: int) -> np.ndarray:
    """故障帧专用：左上角局部遮挡/脏污造成的额外衰减（不在相机真值参数内）。"""
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float64)
    rho_tl = np.sqrt((xx / (0.46 * width)) ** 2 + (yy / (0.46 * height)) ** 2)
    return 1.0 - 0.85 * np.exp(-((rho_tl / 1.15) ** 2))


def _write_camera_truth(root: Path, camera_id: str, width: int, height: int,
                        params: Dict[str, Any]) -> Dict[str, Any]:
    fields = camera_fields(width, height, params)
    truth_dir = root / "truth"
    truth_dir.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        truth_dir / f"vignette_{camera_id}.npz",
        gain_radial=fields["gain_radial"],
        attenuation_radial=fields["attenuation_radial"],
        light_atten=fields["light_atten"],
        illuminance=fields["illuminance"],
        combined_attenuation=fields["combined_attenuation"],
    )
    return {
        "camera_id": camera_id,
        "width": width,
        "height": height,
        "vignette_params": params,
        "gain_peak": round(fields["gain_peak"], 6),
        "vignette_truth": f"truth/vignette_{camera_id}.npz",
        "calibration_file": f"calibration/calibration_{camera_id}.json",
    }


def generate_dataset(root: str | Path, cfg: Config, faulty: bool = False) -> Dict[str, Any]:
    """生成一个完整数据集。faulty=True 时注入各类输入/校正故障。"""
    root = Path(root)
    gen = cfg.section("generator")
    width, height = int(gen["width"]), int(gen["height"])
    seed = int(cfg.top("seed", 20261205)) + (1000 if faulty else 0)
    root.mkdir(parents=True, exist_ok=True)
    (root / "frames").mkdir(exist_ok=True)
    (root / "truth" / "contours").mkdir(parents=True, exist_ok=True)
    (root / "calibration").mkdir(exist_ok=True)

    specs = default_camera_specs()
    if faulty:
        plan: List[Tuple[str, int]] = [("cam_main", i) for i in range(10)]
        camera_ids = ["cam_main"]
    else:
        plan = ([("cam_main", i) for i in range(int(gen["cam_main_frames"]))]
                + [("cam_side", i) for i in range(int(gen["cam_side_frames"]))])
        camera_ids = ["cam_main", "cam_side"]

    camera_records: Dict[str, Any] = {}
    calibration_sets: Dict[str, List[Dict[str, Any]]] = {}
    point_rng = np.random.default_rng(seed + 777)
    for camera_id in camera_ids:
        params = specs[camera_id]
        camera_records[camera_id] = _write_camera_truth(root, camera_id, width, height, params)
        points = make_calibration_points(width, height, params, point_rng)
        calibration_sets[camera_id] = points
        _write_json(root / "calibration" / f"calibration_{camera_id}.json",
                    {"camera_id": camera_id, "board": "irr-board-grid-6x4",
                     "unit": "lux-relative", "points": points})

    _write_json(root / "cameras.json",
                {"version": 1, "seed": seed,
                 "cameras": {cid: camera_records[cid] for cid in camera_ids}})

    manifest_frames: List[Dict[str, Any]] = []
    for global_no, (camera_id, cam_frame_idx) in enumerate(plan):
        frame_id = f"frame_{global_no:04d}"
        frame_rng = np.random.default_rng(seed * 7919 + global_no * 104729 + 13)
        params = specs[camera_id]
        fields = camera_fields(width, height, params)
        particles = plan_particles(cfg, frame_rng, global_no)

        extra = None
        if faulty and global_no == 9:
            extra = tl_obstruction_field(width, height)
        image = render_frame_image(width, height, particles, frame_rng, gen,
                                    fields["combined_attenuation"], extra)

        image_rel = f"frames/{frame_id}.png"
        params_rel = f"frames/{frame_id}.json"
        truth_rel = f"truth/contours/{frame_id}.json"

        # 故障注入：frame_0003 缺图像文件（只写参数与真值）
        if not (faulty and global_no == 3):
            if faulty and global_no == 6:
                wrong = Image.fromarray(image).resize((600, 400), Image.Resampling.BILINEAR)
                wrong.save(root / image_rel)
            else:
                Image.fromarray(image, mode="L").save(root / image_rel)

        _write_json(root / truth_rel, {
            "frame_id": frame_id,
            "frame_no": global_no,
            "camera_id": camera_id,
            "width": width,
            "height": height,
            "particles": particles,
        })

        points = [dict(p) for p in calibration_sets[camera_id]]
        declared_frame_no = global_no
        if faulty:
            if global_no == 2:
                points.append({"id": "P_BAD", "x": float(width + 80), "y": 120.0,
                               "illuminance": 820.0})
            if global_no == 4:
                for point in points:
                    wave = 150.0 * math.sin(5.0 * math.pi * point["x"] / width) \
                        * math.cos(2.0 * math.pi * point["y"] / height)
                    point["illuminance"] = round(float(point["illuminance"] + wave), 2)
            if global_no == 5:
                declared_frame_no = 9  # 帧号断号注入
            if global_no == 8:
                points = points[:6]     # 标定点不足，E_FIT

        frame_params = {
            "frame_no": declared_frame_no,
            "frame_id": frame_id,
            "camera_id": camera_id,
            "width": width,
            "height": height,
            "seed": seed,
            "image": image_rel,
            "truth_contours": truth_rel,
            "vignette_truth": f"truth/vignette_{camera_id}.npz",
            "calibration_file": f"calibration/calibration_{camera_id}.json",
            "calibration_points": points,
        }
        _write_json(root / params_rel, frame_params)
        manifest_frames.append({
            "frame_no": declared_frame_no,
            "frame_id": frame_id,
            "camera_id": camera_id,
            "params": params_rel,
        })

    dataset = {
        "dataset": "faulty" if faulty else "sample",
        "seed": seed,
        "width": width,
        "height": height,
        "fault_injected": faulty,
        "cameras": camera_ids,
        "frames": manifest_frames,
    }
    _write_json(root / "dataset.json", dataset)
    return dataset


def generate_all(cfg: Config) -> Dict[str, Path]:
    """生成默认的干净样例集与故障注入集。"""
    sample_dir = cfg.resolve_path("sample_data")
    faulty_dir = cfg.resolve_path("faulty_data")
    sample_meta = generate_dataset(sample_dir, cfg, faulty=False)
    faulty_meta = generate_dataset(faulty_dir, cfg, faulty=True)
    return {"sample": sample_dir, "faulty": faulty_dir,
            "sample_meta": sample_meta, "faulty_meta": faulty_meta}
