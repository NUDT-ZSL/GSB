"""组件全部可调参数：采集规格、检测/切分/分类阈值、去重与栅格参数。"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Config:
    # ---- 确定性样本生成的固定采集参数 ----
    seed: int = 20260518
    image_width: int = 640
    image_height: int = 480
    bit_depth: int = 8
    pixel_size_mm: float = 0.01  # 每像素对应 0.01 mm（10 µm）
    chamber_depth_mm: float = 1.0  # 计数池深度
    concentration_factor: float = 10.0  # 沉降浓缩倍数（原水样体积/浓缩液体积）

    # ---- 预处理 / 拒收 ----
    background_sigma_px: float = 31.0
    illum_uneven_max: float = 0.30  # (p95-p5)/median 背景亮度，超过即结构化拒收
    denoise_median_size: int = 3

    # ---- 分割与连通域 ----
    min_object_area_px: int = 70  # 小于该面积视为碎屑/噪声
    morph_close_size: int = 3
    otsu_bias: float = 0.0  # Otsu 阈值附加偏移（正值更严格）
    threshold_bg_delta: float = 58.0  # 全局阈值不低于 背景高分位 - 该值，以保留低对比个体
    threshold_max: float = 205.0

    # ---- 分水岭切分与面积先验 ----
    typical_single_area_px: int = 1100  # 单个个体典型面积先验，用于估计切分 marker 数
    single_area_prior_max: int = 1500  # 单连通域面积先验上限：不超过则按单个个体处理
    split_component_min_area: int = 1500  # 连通域超过该面积才允许触发切分
    distance_smooth_sigma: float = 2.0  # 距离图高斯平滑，抑制叶状/附肢伪峰
    peak_min_distance_px: float = 5.0  # 距离变换峰最小高度
    peak_min_separation_px: float = 18.0  # 峰间最小间距（NMS）
    basin_drop_area_px: int = 25  #  watershed 伪盆小于该面积直接丢弃
    candidate_area_min: int = 80
    candidate_area_max: int = 1600
    split_basin_area_min: int = 150  # 拆分后单盆面积低于此值判异常

    # ---- 置信度与复核 ----
    conf_review_min: float = 0.80
    joint_review_min: float = 0.60
    class_margin_min: float = 0.12  # 前两名类别联合得分差小于该值 -> 归类存疑
    edge_touch_margin_px: int = 2

    # ---- 去重 ----
    dedup_time_window_s: float = 300.0
    dedup_content_sim_min: float = 0.90
    dedup_det_overlap_min: float = 0.60
    dedup_iou_match_min: float = 0.30
    keeper_sharpness_ref: float = 5000.0  # 保留视野质量评分中索贝尔能量的归一化参考
    sim_downscale_width: int = 160

    # ---- 置信度空间栅格 ----
    block_size_px: int = 64
    edge_band_px: int = 24
    block_conf_low: float = 0.80
    blur_metric_sigma: float = 1.2  # 模糊度量前的轻度高斯去噪，抑制传感器噪声
    blur_lapvar_max: float = 35.0  # 去噪后拉普拉斯方差低于此值且有强边缘 -> 模糊块
    blur_grad_p90_min: float = 55.0  # 梯度幅值 P90 下限，高于才认为块内有真实结构

    # ---- 评估匹配 ----
    match_iou_min: float = 0.30
    match_center_ratio: float = 0.75

    # ---- 密度误差区间（正态近似） ----
    poisson_z: float = 1.96

    extra: dict = field(default_factory=dict)

    @property
    def field_area_mm2(self) -> float:
        return self.image_width * self.image_height * self.pixel_size_mm**2

    @property
    def count_volume_ml(self) -> float:
        """单视野计数体积（浓缩液）= 视野面积 × 计数池深度（mm^3 -> mL）。"""
        return self.field_area_mm2 * self.chamber_depth_mm / 1000.0

    @property
    def equiv_original_volume_ml(self) -> float:
        """该视野计数体积折算回原水样的等效体积。"""
        return self.count_volume_ml * self.concentration_factor
