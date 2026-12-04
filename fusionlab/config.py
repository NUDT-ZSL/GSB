"""融合参数配置与参数版本标识。

``param_version`` 由全部影响融合结果的参数（含生成器版本、种子、金字塔
级数、核与边界约定、权重/平滑/核验阈值）做规范化哈希得到。快照加载时
用它判断旧快照中的层级结果是否仍可参与当前重构。
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Dict

from . import GENERATOR_VERSION, SCHEMA_VERSION

DEFAULT_SEED = 20261205
DEFAULT_SIZE = 256
DEFAULT_PYRAMID_LEVELS = 4


@dataclass
class FusionConfig:
    # ---- 生成器 / 输入 ----
    seed: int = DEFAULT_SEED
    size: int = DEFAULT_SIZE
    generator_version: str = GENERATOR_VERSION

    # ---- 拉普拉斯金字塔 ----
    pyramid_levels: int = DEFAULT_PYRAMID_LEVELS
    kernel: str = "burt5"  # [1,4,6,4,1]/16，reduce 与 expand 共用同一核约定
    boundary: str = "edge"  # 一致的边缘复制填充

    # ---- 逐像素融合权重 ----
    weight_window_radius: int = 3          # 第 0 级窗口半径（像素）
    weight_window_min_radius: int = 1     # 粗级窗口半径下限
    salience_percentile: float = 92.0      # 显著性归一化分位
    acoustic_gamma: float = 0.55           # 声学显著性幂次（抬升中等异常响应）
    visible_gamma: float = 1.0
    visible_bias: float = 0.85             # 可见光显著性系数（结构边缘偏向可见光）
    flat_default_acoustic: float = 0.12    # 两证据均弱的平坦区默认声学权重（偏向可见光底图）
    weight_confidence_tau: float = 0.28    # 证据置信度门控尺度（越小越容易进入证据驱动）

    # ---- 异常区域真值信号 / 保留率度量 ----
    anomaly_bump_scale: float = 0.62       # 异常高斯轮廓相对真值椭圆的紧凑尺度

    # ---- 结构张量各向异性平滑 ----
    aniso_tensor_sigma: float = 1.4        # 结构张量梯度场高斯积分尺度
    aniso_radius: int = 4                  # 方向高斯核半径（第 0 级）
    aniso_sigma_parallel: float = 3.0      # 沿结构主方向（边缘切向）拉伸
    aniso_sigma_perp: float = 0.70         # 垂直主方向（跨边缘）压制
    aniso_fallback_sigma: float = 0.9       # 结构相干性不足时的各向同性尺度
    aniso_coherence_floor: float = 0.18    # 相干度低于该值退化为各向同性

    # ---- 边缘偏移 / 偏差核验 ----
    edge_search_half: int = 6               # 沿法向搜索边缘峰的半宽（像素）
    edge_response_sigma: float = 0.8        # 边缘响应前的轻度高斯平滑
    edge_tol_px: float = 2.0               # 像素容差（验收线）
    edge_mean_tol_px: float = 1.3           # 可信内部采样点平均绝对偏移上限
    edge_p95_tol_px: float = 2.0            # 可信内部采样点 95 分位偏移上限
    edge_end_margin: int = 2                # 段端点若干采样不计入稳健统计（拐角歧义）
    unresolved_ratio_max: float = 0.06       # 搜索边界锁峰等不可定位采样占比上限
    deviation_report_min_px: float = 0.5    # 进入偏差清单的最小幅度
    mask_match_tol_px: float = 2.0          # 融合边缘与标注掩码的核对容差
    mask_band_radius: int = 7               # 仅核对标注边缘邻域内的融合边缘
    mask_far_edge_max: int = 20             # 掩码核对中超容差融合边缘像素上限
    deviation_anchor_match_tol: float = 1.5  # 偏差清单锚点到标注掩码的吻合容差

    # ---- 异常保留 ----
    anomaly_min_retention: float = 0.65    # 每个异常区域保留率验收下限（严格多尺度对比口径）
    anomaly_suppressed_report: float = 0.90  # 低于该值列入“被权重削减”清单
    anomaly_ring_dilate: int = 6            # 局部背景环外扩半径（避开异常信号尾）

    # ---- 输出 ----
    snapshots_root: str = "snapshots"

    # ------------------------------------------------------------------
    def version_payload(self) -> Dict[str, Any]:
        """参与参数版本哈希的规范化内容（不含输出路径）。"""
        return {
            "schema_version": SCHEMA_VERSION,
            "generator_version": self.generator_version,
            "seed": int(self.seed),
            "size": int(self.size),
            "pyramid_levels": int(self.pyramid_levels),
            "kernel": self.kernel,
            "boundary": self.boundary,
            "weight": {
                "window_radius": self.weight_window_radius,
                "window_min_radius": self.weight_window_min_radius,
                "percentile": self.salience_percentile,
                "acoustic_gamma": self.acoustic_gamma,
                "visible_gamma": self.visible_gamma,
                "visible_bias": self.visible_bias,
                "flat_default_acoustic": self.flat_default_acoustic,
                "weight_confidence_tau": self.weight_confidence_tau,
                "anomaly_bump_scale": self.anomaly_bump_scale,
            },
            "aniso": {
                "tensor_sigma": self.aniso_tensor_sigma,
                "radius": self.aniso_radius,
                "sigma_parallel": self.aniso_sigma_parallel,
                "sigma_perp": self.aniso_sigma_perp,
                "fallback_sigma": self.aniso_fallback_sigma,
                "coherence_floor": self.aniso_coherence_floor,
            },
            "checks": {
                "edge_search_half": self.edge_search_half,
                "edge_response_sigma": self.edge_response_sigma,
                "edge_end_margin": self.edge_end_margin,
                "unresolved_ratio_max": self.unresolved_ratio_max,
                "edge_tol_px": self.edge_tol_px,
                "edge_mean_tol_px": self.edge_mean_tol_px,
                "edge_p95_tol_px": self.edge_p95_tol_px,
                "deviation_report_min_px": self.deviation_report_min_px,
                "mask_match_tol_px": self.mask_match_tol_px,
                "mask_band_radius": self.mask_band_radius,
                "anomaly_min_retention": self.anomaly_min_retention,
                "anomaly_suppressed_report": self.anomaly_suppressed_report,
                "anomaly_ring_dilate": self.anomaly_ring_dilate,
            },
        }

    def canonical_json(self) -> str:
        return json.dumps(
            self.version_payload(), sort_keys=True, ensure_ascii=False, separators=(",", ":")
        )

    @property
    def param_version(self) -> str:
        digest = hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()
        return f"pv-{digest[:12]}"

    @property
    def schema_version(self) -> str:
        return SCHEMA_VERSION

    def to_json(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(dataclasses.asdict(self), handle, ensure_ascii=False, indent=2)

    @classmethod
    def from_json(cls, path: str) -> "FusionConfig":
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        known = {f.name for f in dataclasses.fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})

    def with_overrides(self, **overrides: Any) -> "FusionConfig":
        data = dataclasses.asdict(self)
        data.update(overrides)
        return FusionConfig(**data)
