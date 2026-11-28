"""全局配置、区域标签、曝光状态标签与核验阈值。"""

from dataclasses import dataclass, field, asdict


# 区域标签（逐像素 region_map 的取值）
REGION_BACKGROUND = 0
REGION_HALO = 1
REGION_FOREGROUND = 2
REGION_EDGE = 3
REGION_NAMES = {
    REGION_BACKGROUND: "starfield_background",
    REGION_HALO: "solar_halo",
    REGION_FOREGROUND: "spacecraft_body",
    REGION_EDGE: "spacecraft_edge",
}

# 曝光状态标签（逐像素 exposure_flag 与区域状态）
EXPOSURE_OK = 0
EXPOSURE_UNDER = 1
EXPOSURE_OVER = 2
EXPOSURE_NAMES = {
    EXPOSURE_OK: "exposure_ok",
    EXPOSURE_UNDER: "underexposed",
    EXPOSURE_OVER: "overexposed",
}


@dataclass(frozen=True)
class GenConfig:
    """确定性样本生成配置（同时作为参数指纹的内容来源）。"""

    seed: int = 20261129
    width: int = 160
    height: int = 120
    n_frames: int = 14
    window_radius: int = 2  # 融合窗口半径，窗口大小 2r+1

    # 相机位姿轨迹（像素单位的平移振幅、姿态角振幅）
    tx_amp: float = 7.0
    ty_amp: float = 4.5
    angle_amp_deg: float = 12.0
    # 角速度（度/帧）-> 运动模糊长度
    ang_vel_amp_deg: float = 9.0
    blur_px_per_deg: float = 0.22
    max_blur_len: int = 5
    # 逐帧曝光增益范围（决定欠曝/过曝）
    gain_min: float = 0.42
    gain_max: float = 1.65
    # 离焦 sigma 范围（对焦质量差异）
    focus_sigma_min: float = 0.3
    focus_sigma_max: float = 1.1
    noise_sigma: float = 3.0

    # 曝光适宜阈值（亮度以 0..255 计）
    luma_under: float = 45.0
    luma_over: float = 232.0
    # 区域级判定：超过该面积比例的像素越界即标记区域欠/过曝
    region_bad_ratio: float = 0.18

    # 清晰度与权重
    sharpness_window: int = 7
    sharpness_power: float = 1.7  # 权重对清晰度的幂，强化清晰帧选择
    weight_eps: float = 1e-3  # 归一化分母绝对下限
    # 曝光不适宜区域的权重衰减因子
    penalty_under: float = 0.25
    penalty_over: float = 0.15

    # 权重独立核对容差（归一化后权重的最大绝对偏差）
    weight_tol: float = 1e-6
    # 与全量重算的逐像素一致性容差
    consistency_tol: float = 0.0

    # 核验阈值（针对融合帧与解析真值）
    max_background_contrast_loss: float = 0.30
    max_foreground_contrast_loss: float = 0.30
    min_edge_sharpness_ratio: float = 0.62
    max_halo_mean_abs_error: float = 12.0
    max_halo_bad_area_ratio: float = 0.02
    max_fused_ref_mae: float = 8.0

    def to_dict(self) -> dict:
        return asdict(self)


DEFAULT_CONFIG = GenConfig()

# 亮度转换系数（ITU-R BT.601）
LUMA_R = 0.299
LUMA_G = 0.587
LUMA_B = 0.114
