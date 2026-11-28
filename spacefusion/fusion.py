"""多帧位姿配准、逐像素归一化加权融合与贡献摘要。"""

import numpy as np

from .geometry import frame_pose, luma, warp_to_pose
from .config import GenConfig
from .weights import contribution_summary


def fusion_window(cfg: GenConfig, output_frame: int) -> list[int]:
    """输出帧对应的输入帧窗口（边界截断）。"""
    lo = max(0, output_frame - cfg.window_radius)
    hi = min(cfg.n_frames - 1, output_frame + cfg.window_radius)
    return list(range(lo, hi + 1))


def fuse_window(workdir: str, cfg: GenConfig, output_frame: int,
                frame_ids: list[int], raw_weights: dict,
                assets_cache: dict) -> dict:
    """
    对单个融合窗口执行：
      1) 各输入帧按已知位姿配准到输出帧坐标系；
      2) 权重同步配准并在输出坐标系重新逐像素归一化；
      3) 曝光补偿（按曝光增益还原亮度）后加权融合。
    raw_weights: {frame_id: 未归一化权重图}
    """
    center = np.array([cfg.width / 2.0, cfg.height / 2.0])
    dst_pose = frame_pose(cfg, output_frame)

    image_stack, weight_stack, valid_stack = [], [], []
    region_stack = []
    for fid in frame_ids:
        assets = assets_cache[fid]
        src_pose = frame_pose(cfg, fid)
        warped_img = warp_to_pose(
            assets["image"].astype(np.float64),
            src_pose, dst_pose, center, fill=0.0, interp="bilinear",
        )
        warped_raw = warp_to_pose(
            raw_weights[fid], src_pose, dst_pose, center,
            fill=0.0, interp="bilinear",
        )
        warped_valid = warp_to_pose(
            np.ones((cfg.height, cfg.width), dtype=np.uint8),
            src_pose, dst_pose, center, fill=0, interp="nearest",
        ).astype(bool)
        warped_region = warp_to_pose(
            assets["region_map"].astype(np.uint8),
            src_pose, dst_pose, center, fill=0, interp="nearest",
        )
        warped_raw = np.where(warped_valid, warped_raw, 0.0)
        # 曝光补偿：按已知曝光增益还原到参考曝光亮度
        gain = assets["meta"]["exposure_gain"]
        compensated = np.clip(warped_img / gain, 0, 255)
        image_stack.append(compensated)
        weight_stack.append(warped_raw)
        valid_stack.append(warped_valid)
        region_stack.append(warped_region)

    raw_stack = np.stack(weight_stack, axis=0)
    img_stack = np.stack(image_stack, axis=0)
    valid_stack = np.stack(valid_stack, axis=0)
    region_stack = np.stack(region_stack, axis=0)
    denom = raw_stack.sum(axis=0)
    safe = np.where(denom > cfg.weight_eps, denom, 1.0)
    norm_weights = raw_stack / safe[None, ...]
    fallback = denom <= cfg.weight_eps
    if fallback.any():
        valid_count = np.maximum(valid_stack.sum(axis=0), 1)
        uniform = valid_stack / valid_count[None, ...]
        norm_weights[:, fallback] = uniform[:, fallback]

    fused = (norm_weights[..., None] * img_stack).sum(axis=0)
    fused = np.clip(np.rint(fused), 0, 255).astype(np.uint8)

    summary = contribution_summary(norm_weights, img_stack, frame_ids)
    return {
        "output_frame": output_frame,
        "input_frames": [int(f) for f in frame_ids],
        "fused": fused,
        "normalized_weights": norm_weights.astype(np.float64),
        "raw_weights_warped": raw_stack,
        "valid_stack": valid_stack,
        "warped_region_map": region_stack.astype(np.uint8),
        "contribution": summary,
        "flat_pixel_weight_sum": float(norm_weights.sum()),
        "fallback_pixels": int(fallback.sum()),
    }


def fused_luma(fused: np.ndarray) -> np.ndarray:
    return luma(fused)
