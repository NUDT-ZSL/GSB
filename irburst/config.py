"""处理台的全部可调参数，集中在一个冻结数据类里。

默认值经过 scratch 探针标定：相位相关误差 <= 1/upsample 像素，
暗角平场残余显著低于 ``flat_residual_threshold``。
"""

from __future__ import annotations

from dataclasses import dataclass, asdict, field


@dataclass(frozen=True)
class GeneratorConfig:
    seed: int = 20261203
    height: int = 120
    width: int = 160
    frames_per_event: int = 8
    # (相机编号, 触发起始 tick, 兽类起点 x, 兽类起点 y, 每帧位移 dx, 每帧位移 dy)
    events: tuple = (
        ("C01", 1000, 40, 62, 4, 1),
        ("C02", 2000, 110, 58, -4, 1),
        ("C01", 3500, 44, 70, 3, -1),
    )
    tick_step: int = 7
    base_level: float = 0.38
    thermal_sigma: float = 0.022
    pattern_sigma: float = 0.025
    gain_level: float = 1.0
    # 偏心径向暗角参数（真值）
    vignette_center_x: float = 0.12
    vignette_center_y: float = -0.08
    vignette_strength: float = 0.35
    # 相机微抖：有界整数像素平移（背景绝对静止，兽类独立移动）。
    # 相位相关的位移真值即该微抖，累计幅度始终小于 max_search_range。
    jitter: tuple = ((0, 0), (1, 0), (0, 1), (-1, 0),
                     (0, -1), (1, 1), (-1, 1), (0, 0))
    # 逐帧离焦程度（越大越糊），用于让"最清晰单帧"有明确选择
    defocus: tuple = (1.4, 1.1, 0.9, 0.7, 1.0, 1.3, 1.6, 1.2)
    animal_gray: float = 0.74


@dataclass(frozen=True)
class FlatFieldConfig:
    blur_sigma: float = 16.0
    fit_grid_step: int = 2
    interior_margin: int = 12
    gain_floor: float = 0.10
    gain_cap_ratio: float = 1.20          # 不得超过真值峰值的 1.2 倍
    residual_threshold: float = 0.05     # 归一化照明残余阈值
    residual_blur_sigma: float = 40.0


@dataclass(frozen=True)
class RegistrationConfig:
    window: str = "hann"                  # hann | hamming | rect
    upsample_factor: int = 8
    max_search_range: float = 12.0
    subpixel_tolerance: float = 0.5


@dataclass(frozen=True)
class CompositeConfig:
    residual_sigma: float = 3.0           # 残差高斯平滑
    residual_threshold: float = 0.30      # 归一化残差阈值
    mask_dilate_radius: int = 2
    mask_min_area: int = 40
    iou_threshold: float = 0.60
    sharpen_amount: float = 0.6
    feather_radius: int = 2


@dataclass(frozen=True)
class SequenceConfig:
    max_gap_ticks: int = 200


@dataclass(frozen=True)
class PipelineConfig:
    generator: GeneratorConfig = field(default_factory=GeneratorConfig)
    flat: FlatFieldConfig = field(default_factory=FlatFieldConfig)
    registration: RegistrationConfig = field(default_factory=RegistrationConfig)
    composite: CompositeConfig = field(default_factory=CompositeConfig)
    sequence: SequenceConfig = field(default_factory=SequenceConfig)
    pipeline_version: str = "1.0.0"

    def to_dict(self) -> dict:
        return asdict(self)
