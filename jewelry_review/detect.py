"""从合成图像提取缺陷候选。

流程严格对应任务要求：
1. 用相对局部底色的颜色偏移（color offset）与局部纹理对比度（local std）
   计算缺陷显著性；
2. 多组检测参数剖面分别阈值化得到缺陷候选像素簇；
3. 8-连通把相邻像素簇连通为候选区域，给出外包框；
4. 依据长宽比、暗核比例、纹理能量等确定性特征判定类别并计算置信度。

候选编号在全部剖面结果按固定顺序排序后分配，保证固定种子下编号稳定。
"""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

import numpy as np

from .geometry import binary_erode, binary_open, box_blur, connected_components


def compute_cue_maps(rgb: np.ndarray, det_cfg: Dict[str, Any]) -> Dict[str, np.ndarray]:
    image = rgb.astype(np.float64)
    denoise_radius = int(det_cfg.get("denoise_radius", 0))
    if denoise_radius > 0:
        image = box_blur(image, denoise_radius)
    color_base_radius = int(det_cfg.get("color_base_radius", det_cfg.get("local_blur_radius", 6)))
    local_base = box_blur(image, color_base_radius)
    color_offset = np.sqrt(((image - local_base) ** 2).sum(axis=2))
    global_base = box_blur(image, int(det_cfg.get("local_blur_radius", 26)))
    color_offset_global = np.sqrt(((image - global_base) ** 2).sum(axis=2))
    gray = image.mean(axis=2)
    tex_radius = int(det_cfg["texture_radius"])
    local_mean = box_blur(gray, tex_radius)
    local_sq = box_blur(gray * gray, tex_radius)
    local_std = np.sqrt(np.maximum(local_sq - local_mean * local_mean, 0.0))
    gx = np.zeros_like(gray)
    gy = np.zeros_like(gray)
    gx[:, 1:-1] = gray[:, 2:] - gray[:, :-2]
    gy[1:-1, :] = gray[2:, :] - gray[:-2, :]
    gradient = np.hypot(gx, gy)
    local_color_cue = np.clip(color_offset / float(det_cfg["color_scale"]), 0.0, 1.0)
    global_color_cue = np.clip(color_offset_global / float(det_cfg.get("color_global_scale", 34.0)), 0.0, 1.0)
    color_cue = np.clip(
        float(det_cfg.get("color_local_mix", 0.5)) * local_color_cue
        + (1.0 - float(det_cfg.get("color_local_mix", 0.5))) * global_color_cue,
        0.0,
        1.0,
    )
    texture_cue = np.clip(local_std / float(det_cfg["texture_scale"]), 0.0, 1.0)
    grad_cue = np.clip(gradient / float(det_cfg.get("gradient_scale", 26.0)), 0.0, 1.0)
    grad_weight = float(det_cfg.get("gradient_weight_in_texture", 0.45))
    texture_cue_combined = np.clip((1.0 - grad_weight) * texture_cue + grad_weight * grad_cue, 0.0, 1.0)
    return {
        "color_offset": color_offset,
        "color_offset_global": color_offset_global,
        "texture_contrast": local_std,
        "gradient": gradient,
        "color_cue": color_cue,
        "texture_cue": texture_cue_combined,
        "texture_std_cue": texture_cue,
        "gradient_cue": grad_cue,
        "gray": gray,
        "local_gray": box_blur(gray, int(det_cfg.get("local_blur_radius", 26))),
    }


def _classify_category(features: Dict[str, float], profile: Dict[str, Any], cat_rules: Dict[str, Any]) -> str:
    aspect = features["aspect_ratio"]
    fill = features["fill_ratio"]
    dark_ratio = features["dark_ratio"]
    texture_mean = features["mean_texture_contrast"]
    area = features["area"]
    scratch_ar_min = float(profile["scratch_aspect_min"])
    thin_diagonal_line = fill <= 0.22 and features["long_side"] >= 30 and area >= 30
    if (aspect >= scratch_ar_min and fill <= 0.62 and features["long_side"] >= 24) or thin_diagonal_line:
        return "scratch"
    if (
        aspect <= float(cat_rules["compact_aspect_max"])
        and area >= int(cat_rules.get("chip_min_area", 8))
        and dark_ratio >= float(profile["chip_dark_ratio_min"])
        and texture_mean >= float(profile["chip_texture_min"])
    ):
        return "chip"
    return "surface_flaw"


def _confidence(features: Dict[str, float], conf_cfg: Dict[str, Any], profile_name: str) -> float:
    support = float(np.clip(features["area"] / 60.0, 0.55, 1.0))
    evidence = (
        float(conf_cfg["saliency_weight"]) * features["saliency_norm"]
        + float(conf_cfg["color_weight"]) * features["color_norm"]
        + float(conf_cfg["texture_weight"]) * features["texture_norm"]
    )
    bonus = float(conf_cfg["feature_bonus"])
    if features["category_hint"] == "scratch" and features["aspect_ratio"] >= 3.0:
        bonus += 0.02
    if features["category_hint"] == "chip" and features["dark_ratio"] >= 0.4:
        bonus += 0.02
    value = float(conf_cfg["base"]) + support * evidence + bonus
    return round(float(np.clip(value, 0.15, float(conf_cfg["max_confidence"]))), 4)


def _component_long_side(comp: Dict[str, Any]) -> int:
    x1, y1, x2, y2 = comp["bbox"]
    return max(x2 - x1, y2 - y1)


def extract_candidates(rgb: np.ndarray, image_id: str, cfg: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    det_cfg = cfg["detection"]
    size = int(cfg["sample"]["image_size"])
    cues = compute_cue_maps(rgb, det_cfg)
    color_offset = cues["color_offset"]
    texture = cues["texture_contrast"]
    color_cue = cues["color_cue"]
    texture_cue = cues["texture_cue"]
    gray = cues["gray"]
    local_gray = cues["local_gray"]
    min_pixels = int(det_cfg["min_cluster_pixels"])

    raw_candidates: List[Dict[str, Any]] = []
    profile_diagnostics: List[Dict[str, Any]] = []

    for profile in det_cfg["profiles"]:
        saliency = (
            float(profile["color_weight"]) * color_cue
            + float(profile["texture_weight"]) * texture_cue
        )
        mask = saliency >= float(profile["saliency_threshold"])
        kept = 0
        erode_radius = int(profile.get("erode_radius", det_cfg.get("erode_radius", 0)))
        open_radius = int(profile.get("morph_open_radius", det_cfg.get("morph_open_radius", 0)))
        if erode_radius > 0:
            region_mask = binary_erode(mask, erode_radius)
        elif open_radius > 0:
            region_mask = binary_open(mask, open_radius)
        else:
            region_mask = mask
        components = connected_components(region_mask, connectivity=8)
        max_region_side = int(det_cfg.get("max_region_side_px", 180))
        min_mean_saliency = float(det_cfg.get("min_component_mean_saliency", 0.0))
        structural_skipped = 0
        for comp in components:
            area = comp["area"]
            if area < min_pixels:
                continue
            if _component_long_side(comp) > max_region_side:
                structural_skipped += 1
                continue
            py = comp["pixels_y"]
            px = comp["pixels_x"]
            mean_saliency = float(saliency[py, px].mean())
            if mean_saliency < min_mean_saliency:
                continue
            kept += 1
            x1, y1, x2, y2 = comp["bbox"]
            pad = int(profile["box_pad"])
            box = [
                max(0, x1 - pad),
                max(0, y1 - pad),
                min(size, x2 + pad),
                min(size, y2 + pad),
            ]
            width = max(1, box[2] - box[0])
            height = max(1, box[3] - box[1])
            long_side = max(width, height)
            short_side = max(1, min(width, height))
            aspect = long_side / short_side
            fill = area / float(width * height)
            mean_color = float(color_offset[py, px].mean())
            mean_texture = float(texture[py, px].mean())
            dark_ratio = float(np.mean(gray[py, px] < local_gray[py, px] - 18.0))
            features = {
                "area": area,
                "aspect_ratio": round(aspect, 3),
                "fill_ratio": round(fill, 3),
                "long_side": long_side,
                "mean_color_offset": round(mean_color, 2),
                "mean_texture_contrast": round(mean_texture, 2),
                "mean_saliency": round(mean_saliency, 3),
                "dark_ratio": round(dark_ratio, 3),
                "color_norm": float(np.clip(mean_color / float(det_cfg["color_scale"]), 0, 1)),
                "texture_norm": float(np.clip(mean_texture / float(det_cfg["texture_scale"]), 0, 1)),
                "saliency_norm": float(np.clip(mean_saliency / 1.2, 0, 1)),
                "category_hint": "",
            }
            category = _classify_category(features, profile, det_cfg["category_rules"])
            features["category_hint"] = category
            confidence = _confidence(features, det_cfg["confidence_model"], profile["name"])
            raw_candidates.append({
                "image_id": image_id,
                "source_profile": profile["name"],
                "detector_stage": "color_offset+local_texture_contrast_cluster_to_region",
                "category": category,
                "bbox_xyxy": [int(v) for v in box],
                "confidence": confidence,
                "cluster_evidence": {
                    "component_area_pixels": area,
                    "cluster_bbox_before_pad": [int(v) for v in comp["bbox"]],
                    "box_pad_px": pad,
                    "mean_color_offset": features["mean_color_offset"],
                    "mean_texture_contrast": features["mean_texture_contrast"],
                    "mean_saliency": features["mean_saliency"],
                    "dark_pixel_ratio": features["dark_ratio"],
                    "aspect_ratio": features["aspect_ratio"],
                    "fill_ratio": features["fill_ratio"],
                },
            })
        profile_diagnostics.append({
            "profile": profile["name"],
            "saliency_threshold": float(profile["saliency_threshold"]),
            "region_connected_components": len(components),
            "kept_clusters": kept,
            "erode_radius": erode_radius,
            "morph_open_radius": open_radius,
            "structural_giant_skipped": structural_skipped,
        })

    raw_candidates.sort(key=lambda c: (c["bbox_xyxy"][1], c["bbox_xyxy"][0], c["source_profile"], c["category"]))
    candidates: List[Dict[str, Any]] = []
    for seq, candidate in enumerate(raw_candidates, start=1):
        candidate["candidate_id"] = f"{image_id}-C{seq:03d}"
        candidate["group_id"] = None
        candidates.append(candidate)
    diagnostics = {
        "image_id": image_id,
        "image_size": size,
        "cue_scales": {"color_scale": det_cfg["color_scale"], "texture_scale": det_cfg["texture_scale"]},
        "profiles": profile_diagnostics,
        "total_candidates": len(candidates),
    }
    return candidates, diagnostics


def extract_all_candidates(inputs: List[Dict[str, Any]], cfg: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    all_candidates: List[Dict[str, Any]] = []
    all_diagnostics: List[Dict[str, Any]] = []
    for item in inputs:
        candidates, diagnostics = extract_candidates(item["rgb"], item["image_id"], cfg)
        all_candidates.extend(candidates)
        all_diagnostics.append(diagnostics)
    return all_candidates, all_diagnostics
