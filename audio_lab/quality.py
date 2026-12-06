"""感知质量评分、质量下限 -> 步长上限标定、失败归因。

评分（确定性，可被 verify 独立复算）：
- 对参考/解码波形做同参数 Hann-STFT 临界带分析，得到每帧每带误差 RMS；
- 用参考信号的帧级掩蔽阈值计算噪声-掩蔽比 NMR(dB)；
- 单元得分 q=exp(-max(0,NMR_db)/K)，NMR<=1（噪声低于掩蔽）时 q≈1；
- Q_global 为所有帧-带单元均值；
- Q_sens 为敏感区间（含过渡余量）对应帧的均值；
- 有标注时 Q = (1-W)Q_global + W Q_sens，否则 Q=Q_global。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from . import config as C
from .imdct import (analysis_mdct, band_step_map, constant_q_kb,
                    dequantize_indices, quantize_indices, synthesis_mdct)
from .psycho import PsychoFeatures, stft_band_rms_lsb
from .sensitive import interval_frame_stats


@dataclass
class QualityResult:
    score: float
    score_global: float
    score_sensitive: Optional[float]
    mean_nmr_db: float
    max_nmr_db: float
    sensitive_frame_indices: List[int]
    frame_band_cell: np.ndarray  # (T,B) 单元得分
    nmr_db: np.ndarray          # (T,B)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "quality_score": round(float(self.score), 6),
            "score_global": round(float(self.score_global), 6),
            "score_sensitive": None if self.score_sensitive is None
            else round(float(self.score_sensitive), 6),
            "mean_nmr_db": round(float(self.mean_nmr_db), 4),
            "max_nmr_db": round(float(self.max_nmr_db), 4),
            "sensitive_frame_indices": [int(i) for i in self.sensitive_frame_indices],
        }


def frame_band_nmr(ref_i16: np.ndarray, dec_i16: np.ndarray,
                   psycho: PsychoFeatures) -> Tuple[np.ndarray, np.ndarray]:
    """返回 (nmr_db [T,B], cell_score [T,B])。"""
    n = min(ref_i16.size, dec_i16.size)
    err = (ref_i16[:n].astype(np.int64) - dec_i16[:n].astype(np.int64)).astype(np.float64)
    err_rms, _ = stft_band_rms_lsb(err.astype(np.float64))
    t_mask = psycho.frame_mask_lsb[: err_rms.shape[0], :]
    nmr_linear = (err_rms ** 2) / (t_mask ** 2 + C.QUALITY_T0_LSB ** 2)
    nmr_db = 10.0 * np.log10(np.maximum(nmr_linear, 1e-12))
    cell = np.exp(-np.maximum(nmr_db, 0.0) / C.QUALITY_CELL_K_DB)
    return nmr_db, cell


def score_quality(ref_i16: np.ndarray, dec_i16: np.ndarray,
                  psycho: PsychoFeatures,
                  annotations: Optional[List[Dict[str, Any]]] = None) -> QualityResult:
    nmr_db, cell = frame_band_nmr(ref_i16, dec_i16, psycho)
    q_global = float(np.mean(cell))
    sens_idx: List[int] = []
    q_sens: Optional[float] = None
    if annotations:
        stats = interval_frame_stats(annotations, psycho.frame_centers)
        sens_idx = stats["sensitive_frame_indices"]
        if sens_idx:
            q_sens = float(np.mean(cell[sens_idx, :]))
            score = ((1.0 - C.QUALITY_SENS_WEIGHT) * q_global
                     + C.QUALITY_SENS_WEIGHT * q_sens)
        else:
            score = q_global
    else:
        score = q_global
    return QualityResult(
        score=float(np.clip(score, 0.0, 1.0)),
        score_global=q_global,
        score_sensitive=q_sens,
        mean_nmr_db=float(np.mean(nmr_db)),
        max_nmr_db=float(np.max(nmr_db)),
        sensitive_frame_indices=sens_idx,
        frame_band_cell=cell,
        nmr_db=nmr_db,
    )


def score_global_only(ref_i16: np.ndarray, dec_i16: np.ndarray,
                      psycho: PsychoFeatures) -> float:
    """仅全局频带评分（用于 q_cap 标定，对应平稳掩蔽视角）。"""
    _, cell = frame_band_nmr(ref_i16, dec_i16, psycho)
    return float(np.mean(cell))


def calibrate_q_cap(wave_i16: np.ndarray, psycho: PsychoFeatures,
                    floor: float,
                    ladder: Tuple[int, ...] = C.Q_CAP_CALIBRATION_LADDER
                    ) -> Tuple[int, Dict[int, float]]:
    """标定每段“最低感知质量可容忍的初始步长上限”。

    用无熵编码的直接量化/合成，对候选均匀步长计算**全局**评分，
    取满足 Q_global >= floor + margin 的最粗步长。
    """
    coeffs = analysis_mdct(wave_i16)
    k_frames, h_bins = coeffs.shape
    bin_band = np.zeros(h_bins, dtype=np.int64)
    for b, (lo, hi) in enumerate(psycho.layout.mdct_bin_ranges):
        bin_band[lo:hi] = b
    target = min(0.995, float(floor) + C.Q_CAP_MARGIN)
    scores: Dict[int, float] = {}
    cap_q = int(ladder[0])
    for q in sorted(ladder, reverse=True):  # 粗 -> 细
        q_kb = constant_q_kb(np.full(psycho.layout.n_bands, q, dtype=np.int64),
                             k_frames, psycho.layout.n_bands)
        q_kj = band_step_map(q_kb, bin_band)
        indices = quantize_indices(coeffs, q_kj)
        recon = dequantize_indices(indices, q_kj)
        dec = synthesis_mdct(recon, wave_i16.size)
        qg = score_global_only(wave_i16, dec, psycho)
        scores[int(q)] = qg
        if qg >= target:
            cap_q = int(q)
            break
    return cap_q, scores


def masking_gap_db(psycho: PsychoFeatures, annotations: List[Dict[str, Any]]) -> float:
    """敏感帧局部掩蔽阈值相对整段曲线的最大偏离（dB）。

    正值越大说明整段平均掩蔽曲线越容易低估事件附近的局部掩蔽结构。
    """
    if not annotations:
        return 0.0
    stats = interval_frame_stats(annotations, psycho.frame_centers)
    idx = stats["sensitive_frame_indices"]
    if not idx:
        return 0.0
    t_frame = psycho.frame_mask_lsb[idx, :]
    t_seg = psycho.mask_threshold_lsb[None, :]
    ratio_db = 20.0 * np.log10((t_frame + 1e-9) / (t_seg + 1e-9))
    return float(np.max(ratio_db))


ATTRIBUTION_BUDGET = "budget_insufficient"
ATTRIBUTION_MASK = "mask_misestimation"
ATTRIBUTION_SENS = "sensitive_uncovered"
ATTRIBIONS = (ATTRIBUTION_BUDGET, ATTRIBUTION_MASK, ATTRIBUTION_SENS)

MASK_GAP_THRESHOLD_DB = 6.0


def attribute_failure(*, score: float, floor: float, score_global: float,
                      score_sensitive: Optional[float],
                      has_annotations: bool,
                      budget_flag: bool,
                      mask_gap_db: float = 0.0,
                      sensitive_weak: bool = False,
                      audible_cell_fraction: float = 0.0) -> Dict[str, Any]:
    """确定性失败归因，返回主因、证据与候选原因列表。

    判定优先级（与业务归因一一对应）：
    1. ``budget_insufficient``：分配已越过质量下限步长上限或预算不可行；
    2. ``sensitive_uncovered``：失败由敏感区间局部评分偏弱驱动，且基线编码
       未做平滑量化（敏感区间是标注事件，边界台阶未过渡）；
    3. ``mask_misestimation``：其余情况——平稳段/混响/突发的时变掩蔽结构
       未被段级平均掩蔽曲线与带聚合 RD 权重充分刻画（证据含可闻 NMR 单元比例）。
    """
    if score >= floor:
        return {"primary_cause": None, "attribution": "pass", "evidence": {
            "score": round(float(score), 6), "floor": float(floor)}}
    sensitive_gap = (None if score_sensitive is None
                     else round(score_global - score_sensitive, 4))
    sensitive_flag = False
    if has_annotations and score_sensitive is not None:
        if sensitive_weak or score_sensitive < floor:
            sensitive_flag = True
        elif sensitive_gap is not None and sensitive_gap >= 0.02:
            sensitive_flag = True
    mask_flag = bool(audible_cell_fraction > 0.05
                     or mask_gap_db >= MASK_GAP_THRESHOLD_DB)

    evidence = {
        "score": round(float(score), 6),
        "floor": float(floor),
        "score_global": round(float(score_global), 6),
        "score_sensitive": None if score_sensitive is None else round(float(score_sensitive), 6),
        "sensitive_global_gap": sensitive_gap,
        "budget_flag": bool(budget_flag),
        "sensitive_weak": bool(sensitive_weak),
        "sensitive_flag": sensitive_flag,
        "mask_gap_db": round(float(mask_gap_db), 3),
        "audible_cell_fraction": round(float(audible_cell_fraction), 6),
        "mask_flag": mask_flag,
    }
    candidates = []
    if budget_flag:
        candidates.append(ATTRIBUTION_BUDGET)
    if sensitive_flag:
        candidates.append(ATTRIBUTION_SENS)
    if mask_flag:
        candidates.append(ATTRIBUTION_MASK)

    if budget_flag:
        primary = ATTRIBUTION_BUDGET
    elif sensitive_flag:
        primary = ATTRIBUTION_SENS
    else:
        primary = ATTRIBUTION_MASK
    return {"primary_cause": primary, "attribution": primary,
            "candidate_causes": candidates, "evidence": evidence}
