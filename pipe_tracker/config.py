"""配置加载与默认值。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .errors import BusinessError, E_CONFIG_INVALID

#: 与任务要求对应的默认配置；命令行 ``--config`` 只需覆盖需要调整的键。
DEFAULT_CONFIG: dict[str, Any] = {
    # 外观余弦距离阈值（1 - cosine），小于该值才允许关联/重连
    "appearance_threshold": 0.30,
    # 预测位置中心欧氏偏差阈值（像素），小于该值才允许关联/重连
    "position_threshold_px": 70.0,
    # 重连/关联代价中外观距离与位置偏差的权重（内部会归一化）
    "appearance_weight": 0.55,
    "position_weight": 0.45,
    # “漏检或遮挡物无候选”类中断允许的最大连续空帧数
    "max_tolerated_missing_frames": 5,
    # “被其他目标遮挡”类中断允许的最大连续空帧数
    "max_tolerated_missing_frames_occluded_by_other": 12,
    # 置信度复核阈值：低于该值的轨迹输出“需人工复核”
    "review_confidence_threshold": 0.80,
    # 遮挡原因判定：预测框与其他候选框 IoU 高于该值视为被其他目标遮挡
    "overlap_iou_threshold": 0.30,
    # 重连参考使用的最近有效帧数量
    "recent_feature_frames": 5,
    # 置信度合成权重（四项因子）
    "confidence_appearance_weight": 0.35,
    "confidence_position_weight": 0.25,
    "confidence_occlusion_weight": 0.25,
    "confidence_competition_weight": 0.15,
    # 发生竞争时竞争因子得分
    "competition_score": 0.85,
}


_REQUIRED_KEYS = (
    "appearance_threshold",
    "position_threshold_px",
    "appearance_weight",
    "position_weight",
    "max_tolerated_missing_frames",
    "review_confidence_threshold",
)


def load_config(path: str | Path | None) -> dict[str, Any]:
    """读取 JSON 配置并与默认值合并；校验关键参数合法性。"""
    config = dict(DEFAULT_CONFIG)
    if path is not None:
        config_path = Path(path)
        if not config_path.is_file():
            raise BusinessError(E_CONFIG_INVALID, f"配置文件不存在: {config_path}")
        try:
            user_config = json.loads(config_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            raise BusinessError(E_CONFIG_INVALID, f"配置文件无法解析: {exc}") from exc
        if not isinstance(user_config, dict):
            raise BusinessError(E_CONFIG_INVALID, "配置文件顶层必须是 JSON 对象")
        config.update(user_config)

    for key in _REQUIRED_KEYS:
        if key not in config:
            raise BusinessError(E_CONFIG_INVALID, f"配置缺少必要键: {key}")

    if not (0.0 < float(config["appearance_threshold"]) <= 2.0):
        raise BusinessError(E_CONFIG_INVALID, "appearance_threshold 应在 (0, 2] 范围内")
    if float(config["position_threshold_px"]) <= 0:
        raise BusinessError(E_CONFIG_INVALID, "position_threshold_px 必须为正数")
    if float(config["appearance_weight"]) < 0 or float(config["position_weight"]) < 0:
        raise BusinessError(E_CONFIG_INVALID, "权重不能为负")
    if float(config["appearance_weight"]) + float(config["position_weight"]) <= 0:
        raise BusinessError(E_CONFIG_INVALID, "appearance_weight 与 position_weight 之和必须大于 0")
    if int(config["max_tolerated_missing_frames"]) < 0:
        raise BusinessError(E_CONFIG_INVALID, "max_tolerated_missing_frames 不能为负")
    if int(config["max_tolerated_missing_frames_occluded_by_other"]) < 0:
        raise BusinessError(E_CONFIG_INVALID, "max_tolerated_missing_frames_occluded_by_other 不能为负")
    if not (0.0 <= float(config["review_confidence_threshold"]) <= 1.0):
        raise BusinessError(E_CONFIG_INVALID, "review_confidence_threshold 应在 [0, 1] 范围内")
    return config
