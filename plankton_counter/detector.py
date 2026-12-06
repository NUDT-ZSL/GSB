"""单视野检测：记录校验 -> 灰度归一/光照校正 -> 分割 ->
凹点分水岭切分（面积先验）-> 形状+得分联合分类 -> 复核标记。"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image

from . import CLASS_KEYS
from .classify import detection_confidence, joint_classification
from .config import Config
from .cvops import (
    bit_depth_of,
    chamfer_distance,
    close_mask,
    block_edge_metrics,
    gaussian_blur_array,
    find_distance_peaks,
    gaussian_blur_float,
    label_components,
    laplacian_variance,
    median_denoise_u8,
    otsu_threshold,
    pil_to_gray,
    shape_features,
    sobel_energy,
    watershed_basins,
)
from .records import FieldRejection, FieldRecord


@dataclass
class Detection:
    det_id: str
    field_id: str
    bbox: list[float]
    centroid: list[float]
    area_px: int
    class_key: str
    det_confidence: float
    shape_prob: dict[str, float]
    shape_match: dict[str, float]
    joint_scores: dict[str, float]
    ranked_classes: list[str]
    class_margin: float
    split: bool
    split_peak_count: int
    review: bool
    review_reasons: list[str]
    features: dict
    confidence_parts: dict

    def review_candidates(self) -> list[list]:
        """复核列表中的类别候选（按联合得分排序，保留前 3）。"""
        return [
            [cls, round(float(self.joint_scores[cls]), 4), round(float(self.shape_prob[cls]), 4)]
            for cls in self.ranked_classes[:3]
        ]

    def to_dict(self) -> dict:
        return {
            "det_id": self.det_id,
            "field_id": self.field_id,
            "bbox": [round(v, 2) for v in self.bbox],
            "centroid": [round(v, 2) for v in self.centroid],
            "area_px": self.area_px,
            "class": self.class_key,
            "det_confidence": round(self.det_confidence, 4),
            "shape_prob": {k: round(v, 4) for k, v in self.shape_prob.items()},
            "joint_scores": {k: round(v, 4) for k, v in self.joint_scores.items()},
            "ranked_classes": self.ranked_classes,
            "class_margin": round(self.class_margin, 4),
            "split": self.split,
            "split_peak_count": self.split_peak_count,
            "review": self.review,
            "review_reasons": self.review_reasons,
            "class_candidates": self.review_candidates(),
            "confidence_parts": self.confidence_parts,
            "features": {
                key: (round(value, 4) if isinstance(value, float) else value)
                for key, value in self.features.items()
                if key not in ("bbox", "centroid")
            },
        }


@dataclass
class FieldDetection:
    record: FieldRecord
    width: int
    height: int
    corrected_u8: np.ndarray
    denoised_u8: np.ndarray
    illumination_metric: float
    threshold: float
    detections: list[Detection] = field(default_factory=list)
    block_quality: list[dict] = field(default_factory=list)

    @property
    def field_id(self) -> str:
        return self.record.field_id

    def detection_boxes(self) -> list[list[float]]:
        return [det.bbox for det in self.detections]

    def mean_confidence(self) -> float:
        if not self.detections:
            return 0.0
        return float(np.mean([det.det_confidence for det in self.detections]))

    def sharpness(self) -> float:
        return float(laplacian_variance(self.denoised_u8))


def load_and_preprocess(record: FieldRecord, data_dir: str | Path, config: Config):
    """读取图像并完成尺寸/位深校验、灰度归一与背景光照校正。
    返回 (FieldDetection 半成品所需数组)；不合法时抛 FieldRejection。"""
    image_path = record.image_path(data_dir)
    if not image_path.exists():
        raise FieldRejection(
            "unreadable", f"图像文件不存在: {image_path}",
            {"field_id": record.field_id, "image_file": record.image_file},
        )
    try:
        with Image.open(image_path) as opened:
            opened.load()
            image = opened.copy()
    except Exception as exc:  # noqa: BLE001 - 任何解码失败都结构化拒收
        raise FieldRejection(
            "unreadable", f"图像无法读取: {exc}",
            {"field_id": record.field_id, "image_file": record.image_file},
        ) from exc

    actual_width, actual_height = image.size
    if actual_width != record.expected_width or actual_height != record.expected_height:
        raise FieldRejection(
            "size_mismatch",
            f"图像实际尺寸 {actual_width}x{actual_height} 与记录声明 "
            f"{record.expected_width}x{record.expected_height} 不一致",
            {
                "field_id": record.field_id,
                "image_file": record.image_file,
                "actual_width": actual_width,
                "actual_height": actual_height,
                "expected_width": record.expected_width,
                "expected_height": record.expected_height,
            },
        )

    actual_bit_depth = bit_depth_of(image)
    if actual_bit_depth != record.expected_bit_depth:
        raise FieldRejection(
            "bitdepth_mismatch",
            f"图像位深 {actual_bit_depth}bit 与记录要求 "
            f"{record.expected_bit_depth}bit 不一致（模式 {image.mode}）",
            {
                "field_id": record.field_id,
                "image_file": record.image_file,
                "actual_bit_depth": actual_bit_depth,
                "expected_bit_depth": record.expected_bit_depth,
                "image_mode": image.mode,
            },
        )

    gray = pil_to_gray(image)
    background = gaussian_blur_float(gray, config.background_sigma_px)
    bg_median = float(np.median(background))
    illumination_metric = float(
        (np.percentile(background, 95) - np.percentile(background, 5))
        / max(1e-6, bg_median)
    )
    if illumination_metric > config.illum_uneven_max:
        raise FieldRejection(
            "illumination_uneven",
            f"背景光照不均指标 {illumination_metric:.3f} 超过阈值 "
            f"{config.illum_uneven_max:.2f}，校正后仍不可靠，拒收",
            {
                "field_id": record.field_id,
                "image_file": record.image_file,
                "illumination_metric": round(illumination_metric, 4),
                "threshold": config.illum_uneven_max,
            },
        )

    flattened = gray / np.maximum(background, 1e-6) * bg_median
    flattened = np.clip(flattened, 0.0, 255.0)
    low, high = np.percentile(flattened, [0.5, 99.5])
    normalized = np.clip((flattened - low) / max(1e-6, high - low) * 255.0, 0.0, 255.0)
    denoised = median_denoise_u8(normalized, config.denoise_median_size)
    corrected_u8 = np.clip(normalized, 0, 255).astype(np.uint8)
    return image, corrected_u8, denoised, illumination_metric


def _build_block_quality(denoised: np.ndarray, config: Config) -> list[dict]:
    height, width = denoised.shape
    block = config.block_size_px
    rows = (height + block - 1) // block
    cols = (width + block - 1) // block
    blocks: list[dict] = []
    for row in range(rows):
        y0 = row * block
        y1 = min(height, y0 + block)
        for col in range(cols):
            x0 = col * block
            x1 = min(width, x0 + block)
            tile = denoised[y0:y1, x0:x1]
            metrics = block_edge_metrics(tile, config.blur_metric_sigma)
            lap_var = metrics["laplacian_var"]
            grad_p90 = metrics["gradient_p90"]
            sobel = metrics["sobel_energy"]
            edge_block = (
                y0 < config.edge_band_px
                or y1 > height - config.edge_band_px
                or x0 < config.edge_band_px
                or x1 > width - config.edge_band_px
            )
            has_structure = grad_p90 >= config.blur_grad_p90_min
            blurry = has_structure and lap_var < config.blur_lapvar_max
            blocks.append({
                "row": row,
                "col": col,
                "x0": x0, "y0": y0, "x1": x1, "y1": y1,
                "laplacian_var": round(lap_var, 2),
                "gradient_p90": round(grad_p90, 2),
                "sobel_energy": round(sobel, 2),
                "edge": bool(edge_block),
                "featureless": bool(not has_structure),
                "blurry": bool(blurry),
            })
    return blocks


def process_field(
    record: FieldRecord,
    data_dir: str | Path,
    config: Config | None = None,
) -> FieldDetection:
    """对单个视野执行完整检测流程。"""
    config = config or Config()
    _, corrected_u8, denoised, illum_metric = load_and_preprocess(record, data_dir, config)
    height, width = denoised.shape

    background_level = float(np.percentile(denoised, 99))
    otsu_value = otsu_threshold(denoised)
    threshold = float(
        np.clip(
            max(otsu_value + config.otsu_bias, background_level - config.threshold_bg_delta),
            40.0,
            config.threshold_max,
        )
    )
    mask = denoised < threshold
    mask = close_mask(mask, config.morph_close_size)
    labels, component_count = label_components(mask)

    blocks = _build_block_quality(denoised, config)
    detections: list[Detection] = []
    sequence = 0

    for component_id in range(1, component_count + 1):
        component_mask_full = labels == component_id
        area = int(component_mask_full.sum())
        if area < config.min_object_area_px:
            continue

        ys, xs = np.nonzero(component_mask_full)
        comp_x0, comp_x1 = int(xs.min()), int(xs.max()) + 1
        comp_y0, comp_y1 = int(ys.min()), int(ys.max()) + 1
        pad = 2
        crop_x0 = max(0, comp_x0 - pad)
        crop_y0 = max(0, comp_y0 - pad)
        crop_x1 = min(width, comp_x1 + pad)
        crop_y1 = min(height, comp_y1 + pad)
        comp_crop = component_mask_full[crop_y0:crop_y1, crop_x0:crop_x1]
        gray_crop = denoised[crop_y0:crop_y1, crop_x0:crop_x1]

        distance_raw = chamfer_distance(comp_crop)
        distance = gaussian_blur_array(distance_raw, config.distance_smooth_sigma)
        peaks = find_distance_peaks(
            distance, config.peak_min_distance_px, config.peak_min_separation_px
        )

        candidate_masks: list[dict] = []
        peak_count = len(peaks)
        area_marker_count = max(1, int(round(area / config.typical_single_area_px)))
        area_marker_count = min(area_marker_count, 4)
        if area >= config.split_component_min_area and len(peaks) >= 2:
            # 峰已按距离强度降序并经最小间距 NMS；面积先验给出个体数 k，
            # 取最强的 k 个峰作为分水岭标记（对应各独立个体的体心）。
            selected_peaks = peaks[:area_marker_count]
            if len(selected_peaks) >= 2:
                basin_labels = watershed_basins(comp_crop, distance, selected_peaks)
                for basin_id in np.unique(basin_labels):
                    if basin_id == 0:
                        continue
                    basin_mask = basin_labels == basin_id
                    if int(basin_mask.sum()) < config.basin_drop_area_px:
                        continue
                    candidate_masks.append({
                        "mask": basin_mask,
                        "split": True,
                        "peak_index": int(basin_id) - 1,
                    })
            if not candidate_masks:
                candidate_masks.append({"mask": comp_crop, "split": False})
        else:
            candidate_masks.append({"mask": comp_crop, "split": False})

        for candidate in candidate_masks:
            candidate_mask = candidate["mask"]
            features = shape_features(candidate_mask, gray_crop, background_level)
            if not features:
                continue
            local_box = features["bbox"]
            bbox = [
                local_box[0] + crop_x0,
                local_box[1] + crop_y0,
                local_box[2] + crop_x0,
                local_box[3] + crop_y0,
            ]
            centroid = [
                features["centroid"][0] + crop_x0,
                features["centroid"][1] + crop_y0,
            ]

            det_confidence, confidence_parts = detection_confidence(features, config)
            classification = joint_classification(features, det_confidence, config)

            reasons: list[str] = []
            if det_confidence < config.conf_review_min:
                reasons.append("low_confidence")
            if classification["ambiguous_copepod_cladoceran"]:
                reasons.append("class_ambiguous")
            if candidate["split"]:
                candidate_area = int(features["area_px"])
                if (
                    candidate_area < config.split_basin_area_min
                    or candidate_area > config.candidate_area_max
                ):
                    reasons.append("abnormal_split_area")
            edge_touch = (
                bbox[0] <= config.edge_touch_margin_px
                or bbox[1] <= config.edge_touch_margin_px
                or bbox[2] >= width - config.edge_touch_margin_px
                or bbox[3] >= height - config.edge_touch_margin_px
            )
            if edge_touch:
                reasons.append("edge_truncated")

            sequence += 1
            detections.append(
                Detection(
                    det_id=f"{record.field_id}-D{sequence:02d}",
                    field_id=record.field_id,
                    bbox=[float(v) for v in bbox],
                    centroid=[float(v) for v in centroid],
                    area_px=int(features["area_px"]),
                    class_key=classification["top_class"],
                    det_confidence=det_confidence,
                    shape_prob=classification["shape_prob"],
                    shape_match=classification["shape_match"],
                    joint_scores=classification["joint_scores"],
                    ranked_classes=classification["ranked_classes"],
                    class_margin=classification["class_margin"],
                    split=bool(candidate["split"]),
                    split_peak_count=peak_count if candidate["split"] else 1,
                    review=bool(reasons),
                    review_reasons=reasons,
                    features=features,
                    confidence_parts=confidence_parts,
                )
            )

    detections.sort(key=lambda det: (round(det.centroid[1] / 40), det.centroid[0]))
    for index, det in enumerate(detections, start=1):
        det.det_id = f"{record.field_id}-D{index:02d}"

    return FieldDetection(
        record=record,
        width=width,
        height=height,
        corrected_u8=corrected_u8,
        denoised_u8=denoised,
        illumination_metric=illum_metric,
        threshold=float(threshold),
        detections=detections,
        block_quality=blocks,
    )
