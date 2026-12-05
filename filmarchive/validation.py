"""非法输入边界防护：所有校验在任何产物写入之前执行。"""

import numpy as np

from . import config as C
from .errors import (
    E_MISSING_GAIN_TRUTH,
    E_PARAM_OUT_OF_RANGE,
    E_SHAPE_MISMATCH,
    E_THRESHOLD_MISSING_ZONE,
    PipelineError,
)


def validate_truth_shapes(truth):
    """尺寸、掩码与真值数组必须严格匹配，且色温增益真值存在。"""
    if "gains" not in truth:
        raise PipelineError(E_MISSING_GAIN_TRUTH, "色温增益真值缺失")
    gains = np.asarray(truth["gains"], dtype=np.float64)
    if gains.shape != (3,):
        raise PipelineError(E_SHAPE_MISMATCH, "色温增益形状非法: %s" % (gains.shape,))
    if np.any(gains <= 0):
        raise PipelineError(E_SHAPE_MISMATCH, "色温增益必须为正数: %s" % gains)

    height = int(truth["image_height"])
    width = int(truth["image_width"])
    if height != C.IMAGE_HEIGHT or width != C.IMAGE_WIDTH:
        raise PipelineError(
            E_SHAPE_MISMATCH,
            "真值尺寸 %dx%d 与声明 %dx%d 不一致"
            % (height, width, C.IMAGE_HEIGHT, C.IMAGE_WIDTH),
        )
    for key in ("mask", "neutral_mask", "latent_pos", "vignette_map"):
        if key not in truth:
            raise PipelineError(E_SHAPE_MISMATCH, "真值缺少数组 %s" % key)
        if np.asarray(truth[key]).shape[:2] != (height, width):
            raise PipelineError(
                E_SHAPE_MISMATCH,
                "%s 形状与尺寸 %dx%d 不匹配" % (key, height, width),
            )
    if np.asarray(truth["latent_pos"]).shape != (height, width, 3):
        raise PipelineError(
            E_SHAPE_MISMATCH, "latent_pos 通道形状非法"
        )


def validate_image_matches(image, truth):
    height = int(truth["image_height"])
    width = int(truth["image_width"])
    if np.asarray(image).shape != (height, width, 3):
        raise PipelineError(
            E_SHAPE_MISMATCH,
            "图像形状 %s 与真值尺寸 %dx%d 不匹配"
            % (np.asarray(image).shape, height, width),
        )


def validate_candidates(candidates):
    """候选参数越界或格式非法时在编码前失败。"""
    seen = set()
    for candidate in candidates:
        if candidate.combo_id in seen:
            raise PipelineError(
                E_PARAM_OUT_OF_RANGE, "候选 ID 重复: %s" % candidate.combo_id
            )
        seen.add(candidate.combo_id)
        C.validate_candidate(candidate)


def validate_threshold_config(threshold_config):
    """阈值配置必须覆盖全部受裁定分区。"""
    if not getattr(threshold_config, "version", ""):
        raise PipelineError(E_THRESHOLD_MISSING_ZONE, "阈值配置缺少版本号")
    for purpose, purpose_cfg in threshold_config.purposes.items():
        missing = [
            C.ZONE_NAMES[zone]
            for zone in C.GRADED_ZONES
            if zone not in purpose_cfg.rules
        ]
        if missing:
            raise PipelineError(
                E_THRESHOLD_MISSING_ZONE,
                "用途 %s 阈值缺少分区: %s" % (purpose, ",".join(missing)),
            )
        for zone, rule in purpose_cfg.rules.items():
            if rule.min_block_psnr <= 0 or not (0 < rule.min_block_ssim <= 1):
                raise PipelineError(
                    E_THRESHOLD_MISSING_ZONE,
                    "用途 %s 分区 %s 阈值数值非法"
                    % (purpose, C.ZONE_NAMES.get(zone, zone)),
                )
