"""全局配置与验收容差。

所有阈值集中在此，巡护员可按现场相机的增益/噪声水平调整。
"""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class GeneratorConfig:
    """夜间红外样本生成器的固定配置。"""

    seed: int = 20261206
    height: int = 256
    width: int = 320
    n_frames: int = 24
    exposure: float = 1.0            # 单帧曝光时间（归一化单位）
    gain: float = 0.9                # 红外增益
    base_level: float = 14.0         # 背景基线灰度
    vignette: float = 10.0           # 暗角强度（边缘变暗）
    noise_sigma: float = 4.5         # 读出噪声标准差
    animal_intensity: float = 175.0  # 剪影热信号强度
    clutter_intensity: float = 90.0  # 孤立亮斑强度
    psf_substeps: int = 25           # 解析 PSF 的曝光子时刻数


@dataclass(frozen=True)
class Thresholds:
    """检测、关联、核验环节的阈值与容差。"""

    # 剪影分割
    foreground_sigma: float = 3.5    # 相对背景的分割倍数
    min_component_area: int = 60     # 孤立亮斑通常远小于动物
    max_clutter_area: int = 30
    static_radius: float = 1.2       # 帧间静止判定半径（像素）

    # 轨迹关联
    max_gate: float = 46.0           # 关联门限（像素/帧）
    direction_tol_deg: float = 55.0  # 方向连续性容差
    speed_ratio_lo: float = 0.10     # 变速可衔接范围（含交叉后首帧跳变）
    speed_ratio_hi: float = 2.6
    merge_iou_gate: float = 0.15

    # 真值比对容差
    centroid_tol: float = 4.0        # 像素（含拖影亮度质心偏移）
    kernel_angle_tol_deg: float = 8.0
    kernel_len_tol: float = 2.0      # 像素
    track_tol: float = 4.5

    # 清晰度分区
    block: int = 32
    sharp_block_tol: float = 480.0   # 对比度归一化 Tenengrad 达标阈值
    subject_contrast: float = 18.0  # 分块含动物热信号的对比度门限

    # 去卷积
    deconv_max_iter: int = 160
    deconv_tol: float = 1e-4
    lambda_floor: float = 0.012
    lambda_noise_k: float = 0.12

    # 诊断一致性
    diag_angle_tol_deg: float = 3.0


CONFIG = GeneratorConfig()
THRESH = Thresholds()

