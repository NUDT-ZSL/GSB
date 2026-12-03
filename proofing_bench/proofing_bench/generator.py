"""固定种子的成对视图样本生成器。

按批次生成逐分钟的可见光纹理视图（uint8 灰度）与同位置红外测温视图
（float32 温度场），并在元数据中内嵌：

* 已知醒发阶段 ``true_stage`` 与表面状态 ``true_surface``；
* 两路视图真实可靠度 ``true_texture_reliability`` /
  ``true_thermal_reliability``；
* 矛盾、缺损、时间戳错位等构造标记。

所有随机性来自 :func:`rng_util.build_rng` 派生的独立随机流，
同一 seed 与参数下数组内容、容器文件与元数据均逐字节一致。
"""

import os

import numpy as np

from . import config as cfg
from .io_utils import ensure_dir, write_bundle
from .rng_util import build_rng


def _smooth_field(rng, height, width, coarse=7):
    """低通平滑随机场：先生成粗网格再最近邻放大，保证结构稳定。"""
    grid = rng.normal(0.0, 1.0, size=(coarse, coarse))
    repeat_h = int(np.ceil(height / coarse))
    repeat_w = int(np.ceil(width / coarse))
    upscaled = np.repeat(np.repeat(grid, repeat_h, axis=0), repeat_w, axis=1)
    return upscaled[:height, :width]


def _gaussian_blob(height, width, center_y, center_x, sigma):
    yy, xx = np.mgrid[0:height, 0:width]
    return np.exp(-((yy - center_y) ** 2 + (xx - center_x) ** 2) / (2.0 * sigma ** 2))


def _synthesize_texture(rng, stage_idx, progress, surface, reliability,
                        height, width, minute, shared_background,
                        shared_detail):
    """合成单帧可见光纹理视图并量化为 0-255 灰度。"""
    # 结构性纹理的气泡位置由确定性网格给出，跨批次一致，
    # 避免批次随机位置造成的阶段间重叠；仅幅度随醒发阶段增强。
    field = shared_background * 0.04

    bubble_amplitude = cfg.STAGE_TEXTURE_BUBBLE[stage_idx] * progress
    if surface == "collapsed":
        bubble_amplitude *= 0.4
    elif surface == "bubbly":
        bubble_amplitude *= 1.6

    # 固定网格气泡：相邻阶段网格密度显著不同，对比度随阶段增强
    # 阶段网格密度取等间距整数，相邻阶段气泡统计差异明显且互不重叠
    grid_side = 3 + stage_idx * 2
    step_y = height / (grid_side + 1)
    step_x = width / (grid_side + 1)
    for grid_y in range(1, grid_side + 1):
        for grid_x in range(1, grid_side + 1):
            center_y = int(grid_y * step_y)
            center_x = int(grid_x * step_x)
            sigma = 3.4 - 0.4 * stage_idx
            sign = 1.0
            # 高可靠视图气泡轮廓锐利；低可靠视图被噪声与抖动抹平
            jitter = rng.integers(-1, 2, size=2) * 0.25 * (1.0 - reliability)
            center_y = int(np.clip(center_y + jitter[0], 1, height - 2))
            center_x = int(np.clip(center_x + jitter[1], 1, width - 2))
            # 可靠度主要通过气泡轮廓锐度体现（直接抬高 GLCM 对比度），
            # 而不是通过加性噪声，避免在特征空间产生大幅批次位移。
            sharpness = 0.7 + 1.1 * reliability
        field += sign * bubble_amplitude * _gaussian_blob(
                height, width, center_y, center_x, sigma / sharpness
            )

    if surface == "collapsed":
        for _ in range(2):
            center_y = rng.integers(0, height)
            center_x = rng.integers(0, width)
            field -= 0.9 * _gaussian_blob(
                height, width, center_y, center_x, rng.uniform(4.0, 6.0)
            )

    # 高可靠视图保留更清晰的细微组织；低可靠视图细节丢失。
    # 细节场同样跨帧共享，仅幅度随分钟缓慢演化。
    field += shared_detail * (0.20 + 0.55 * reliability)
    if surface == "sticky":
        field += rng.normal(0.0, 0.30, size=(height, width))

    field *= 0.96 + 0.01 * minute
    field += rng.normal(
        0.0, 0.02 + (1.0 - reliability) * 0.18,
        size=(height, width),
    )

    clipped = np.clip(field, -3.5, 3.5)
    normalized = (clipped + 3.5) / 7.0
    return np.round(normalized * 255.0).astype(np.uint8)


def _synthesize_thermal(rng, stage_idx, reliability, height, width, minute):
    """合成单帧红外测温视图（摄氏度 float32）。"""
    base = cfg.STAGE_TEMPERATURE_BASE[stage_idx]
    slope = cfg.STAGE_TEMPERATURE_SLOPE[stage_idx]

    # 高可靠红外视图空间热梯度清晰；低可靠传感器梯度信号被噪声淹没
    gradient_x = rng.choice([-1.0, 1.0]) * (0.04 + 0.34 * reliability)
    gradient_y = rng.choice([-1.0, 1.0]) * (0.04 + 0.34 * reliability)
    xx, yy = np.meshgrid(
        np.linspace(0.0, 1.0, width), np.linspace(0.0, 1.0, height)
    )
    frame = (
        base
        + slope * minute
        + gradient_x * xx
        + gradient_y * yy
    )

    hotspot_count = 2
    for _ in range(hotspot_count):
        center_y = rng.integers(0, height)
        center_x = rng.integers(0, width)
        sigma = rng.uniform(1.5, 3.5)
        amplitude = rng.uniform(0.35, 0.75) * (0.3 + 1.5 * reliability)
        frame += amplitude * _gaussian_blob(
            height, width, center_y, center_x, sigma
        )

    frame += rng.normal(
        0.0, 0.03 + (1.0 - reliability) * 0.16,
        size=(height, width),
    )
    return frame.astype(np.float32)


def _make_batch(rng, batch_id, texture_stage, thermal_stage, surface,
                height, width, minutes, flags):
    """生成单个批次的成对视图、时间戳与内嵌真值。"""
    progress = float(np.clip(texture_stage / 3.0 + rng.uniform(-0.08, 0.08), 0.05, 1.0))
    texture_reliability = float(rng.uniform(0.55, 0.97))
    thermal_reliability = float(rng.uniform(0.55, 0.97))

    if flags.get("low_texture_reliability"):
        texture_reliability = float(rng.uniform(0.15, 0.35))
    if flags.get("low_thermal_reliability"):
        thermal_reliability = float(rng.uniform(0.15, 0.35))

    texture_present = not flags.get("missing_texture", False)
    thermal_present = not flags.get("missing_thermal", False)

    base_minutes = np.arange(minutes, dtype=np.float64)
    jitter_texture = rng.uniform(-0.08, 0.08, size=minutes)
    jitter_thermal = rng.uniform(-0.08, 0.08, size=minutes)
    ts_texture = base_minutes + jitter_texture
    ts_thermal = base_minutes + jitter_thermal
    if flags.get("misaligned", False):
        ts_thermal = ts_thermal + float(rng.uniform(1.0, 1.6))

    if texture_present:
        # 批次共享的背景组织场：跨帧恒定，避免逐帧随机背景污染阶段信号，
        # 帧间变化仅来自醒发推进带来的气泡结构演化。
        shared_background = _smooth_field(rng, height, width)
        shared_detail = _smooth_field(
            rng, height, width, coarse=max(height // 2, 4)
        )
        texture_frames = np.stack([
            _synthesize_texture(
                rng, texture_stage, progress, surface,
                texture_reliability, height, width, minute,
                shared_background, shared_detail,
            )
            for minute in range(minutes)
        ])
    else:
        texture_frames = np.empty((0, height, width), dtype=np.uint8)

    if thermal_present:
        thermal_frames = np.stack([
            _synthesize_thermal(
                rng, thermal_stage, thermal_reliability,
                height, width, minute
            )
            for minute in range(minutes)
        ])
    else:
        thermal_frames = np.empty((0, height, width), dtype=np.float32)

    arrays = {
        "texture_frames": texture_frames,
        "thermal_frames": thermal_frames,
        "ts_texture": ts_texture.astype(np.float64),
        "ts_thermal": ts_thermal.astype(np.float64),
    }
    meta = {
        "batch_id": batch_id,
        "true_stage": cfg.STAGES[texture_stage],
        "true_thermal_stage": cfg.STAGES[thermal_stage],
        "true_surface": surface,
        "true_texture_reliability": texture_reliability,
        "true_thermal_reliability": thermal_reliability,
        "texture_present": texture_present,
        "thermal_present": thermal_present,
        "misaligned": bool(flags.get("misaligned", False)),
        "contradiction": bool(flags.get("contradiction", False)),
        "expected_conflict_view": flags.get("expected_conflict_view"),
        "progress": progress,
        "minutes": minutes,
        "height": height,
        "width": width,
    }
    return arrays, meta


def _plan_batches(seed, n_per_stage, n_contradiction, n_missing,
                  n_misaligned):
    """确定性地规划批次清单（阶段、表面状态、构造标记）。"""
    plan_rng = build_rng(seed, 9001)
    plans = []
    serial = 0

    for stage_idx in range(len(cfg.STAGES)):
        for _ in range(n_per_stage):
            surface = str(
                plan_rng.choice(
                    cfg.SURFACE_STATES, p=[0.70, 0.10, 0.10, 0.10]
                )
            )
            plans.append((
                f"B{serial:04d}", stage_idx, stage_idx, surface, {}
            ))
            serial += 1

    for idx in range(n_contradiction):
        texture_stage = int(plan_rng.integers(0, 2))  # 纹理仍处早期
        surface = str(plan_rng.choice(cfg.SURFACE_STATES, p=[0.6, 0.2, 0.1, 0.1]))
        plans.append((
            f"B{serial:04d}",
            texture_stage,
            len(cfg.STAGES) - 1,  # 温度已到过度醒发
            surface,
            {"contradiction": True, "expected_conflict_view": "thermal"},
        ))
        serial += 1

    for idx in range(n_missing):
        stage_idx = int(plan_rng.integers(0, len(cfg.STAGES)))
        flags = {"missing_texture": True} if idx % 2 == 0 else {"missing_thermal": True}
        plans.append((
            f"B{serial:04d}", stage_idx, stage_idx, "normal", flags
        ))
        serial += 1

    for _ in range(n_misaligned):
        stage_idx = int(plan_rng.integers(0, len(cfg.STAGES)))
        plans.append((
            f"B{serial:04d}", stage_idx, stage_idx, "normal", {"misaligned": True}
        ))
        serial += 1

    return plans


def generate_dataset(seed=cfg.DEFAULT_SEED, n_per_stage=6,
                     n_contradiction=4, n_missing=2, n_misaligned=2,
                     image_size=cfg.DEFAULT_IMAGE_SIZE,
                     minutes=cfg.DEFAULT_MINUTES, out_dir=None):
    """生成整套确定性成对视图样本。

    返回 ``(batches, manifest)``：``batches`` 为含数组与元数据的批次字典列表，
    ``manifest`` 为不含图像数组的批次元数据列表。若提供 ``out_dir``，
    每批次写入确定性 ``.npk`` / ``.json`` 文件。
    """
    plans = _plan_batches(
        seed, n_per_stage, n_contradiction, n_missing, n_misaligned
    )
    batches = []
    manifest = []
    for index, (batch_id, tex_stage, therm_stage, surface, flags) in enumerate(plans):
        batch_rng = build_rng(seed, index, 17)
        arrays, meta = _make_batch(
            batch_rng, batch_id, tex_stage, therm_stage, surface,
            image_size, image_size, minutes, flags
        )
        batch = {"arrays": arrays, "meta": meta}
        batches.append(batch)
        manifest.append(meta)
        if out_dir is not None:
            batch_dir = ensure_dir(os.path.join(out_dir, "dataset"))
            write_bundle(
                os.path.join(batch_dir, f"{batch_id}.npk"), arrays, meta
            )

    if out_dir is not None:
        from .io_utils import write_json
        write_json(os.path.join(out_dir, "dataset", "manifest.json"), manifest)
    return batches, manifest
