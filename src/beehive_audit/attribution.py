"""活动片段切分与三类归属：箱内活动 / 外部回声泄漏 / 不确定。

证据（逐段聚合）：
- 能量比 nf_ratio_db（近/远分帧能量比中位数）与近端 RMS；
- 残差相关度：段级残差与按共识延迟对齐的远端的 Pearson 相关，以及帧级残差-远端相关中位数；
- 延迟一致性：段内有效延迟（允许域估计，缺失时用宽扫描峰）相对中位数的集中程度。

规则严格对应任务要求：
R1  近端单讲且近端能量超门限                 -> hive_activity；
R2  近端本地成分弱且残差与远端高度相关、延迟一致 -> external_echo_leak；
R2' 远单讲占主导 + 近端-远端高相关 + 延迟一致     -> external_echo_leak
    （自适应已充分消回声时，状态与延迟一致性构成等价的外部回声证据）；
R3  其余（典型为双讲混合/证据冲突）             -> uncertain。
"""
from __future__ import annotations

import numpy as np

from .config import (
    ATTRIB_BOX,
    ATTRIB_ECHO,
    ATTRIB_UNCERTAIN,
    STATE_DOUBLE,
    STATE_FAR_ONLY,
    STATE_NEAR_ONLY,
    AuditConfig,
)
from .schedule import inspection_ids

TALK_STATES = (STATE_NEAR_ONLY, STATE_FAR_ONLY, STATE_DOUBLE)


def pearson_corr(x: np.ndarray, y: np.ndarray) -> float:
    if x.size < 2:
        return 0.0
    xc = x - float(np.mean(x))
    yc = y - float(np.mean(y))
    denom = float(np.sqrt(np.sum(xc * xc) * np.sum(yc * yc)))
    if denom < 1e-12:
        return 0.0
    return float(np.sum(xc * yc) / denom)


def shifted_reference(signal: np.ndarray, start: int, end: int, delay: int) -> np.ndarray:
    """ref[t] = signal[t - delay]，t ∈ [start,end)，越界为 0。"""
    n = end - start
    ref = np.zeros(n, dtype=np.float64)
    indices = np.arange(start, end, dtype=np.int64) - delay
    valid = (indices >= 0) & (indices < signal.shape[0])
    ref[valid] = signal[indices[valid]]
    return ref


def build_segments(frame_rows: list[dict], cfg: AuditConfig) -> list[tuple[int, int]]:
    """把非安静帧按最大短间隔桥接成片段，返回帧范围 [a,b]。"""
    n = len(frame_rows)
    active = [str(r["hyst_state"]) in TALK_STATES for r in frame_rows]
    groups: list[tuple[int, int]] = []
    f = 0
    while f < n:
        if not active[f]:
            f += 1
            continue
        a = f
        end = f
        g = f + 1
        while g < n:
            if active[g]:
                end = g
                g += 1
            elif g - end <= cfg.segment_merge_gap_frames:
                g += 1  # 桥接短暂安静/抖动
            else:
                break
        if end - a + 1 >= cfg.min_segment_frames:
            groups.append((a, end))
        f = end + 1
    return groups


def _dominant_state(rows: list[dict]) -> tuple[str, float]:
    counts = {s: 0 for s in TALK_STATES}
    for r in rows:
        state = str(r["hyst_state"])
        if state in counts:
            counts[state] += 1
    total = sum(counts.values()) or 1
    # 同票时按 双讲 > 近单讲 > 远单讲 的优先级
    priority = [STATE_DOUBLE, STATE_NEAR_ONLY, STATE_FAR_ONLY]
    dominant = max(priority, key=lambda s: (counts[s], -priority.index(s)))
    return dominant, counts[dominant] / total


def attribute_segments(sample_id: str, frame_rows: list[dict], near: np.ndarray,
                       far: np.ndarray, residual_full: np.ndarray,
                       cfg: AuditConfig, schedule: list[dict],
                       intervals: list) -> list[dict]:
    segments = build_segments(frame_rows, cfg)
    results: list[dict] = []
    sr = cfg.sample_rate

    for seg_idx, (a, b) in enumerate(segments, start=1):
        rows = frame_rows[a:b + 1]
        start_sample = a * cfg.hop
        end_sample = min((b + 1) * cfg.hop, near.shape[0])

        def med(key: str) -> float:
            return float(np.median([float(r[key]) for r in rows]))

        near_rms_med = med("near_rms")
        far_rms_med = med("far_rms")
        resid_rms_med = med("resid_rms")
        nf_ratio_med = med("nf_ratio_db")
        res_atten_med = med("res_atten_db")
        resid_corr_frame_med = med("resid_far_corr")

        # 段级共识延迟：仅在远端活跃帧上统计；优先允许域有效估计，
        # 缺失（越界/低置信）时用宽扫描峰。近单讲（远端静默）无延迟证据。
        evidence_delays: list[int] = []
        valid_primary = 0
        for r in rows:
            if float(r["far_rms"]) < cfg.far_rms_floor:
                continue
            if str(r["delay_status"]) == "ok" and r["delay_est_samples"] is not None \
                    and int(r["delay_est_samples"]) >= 0:
                evidence_delays.append(int(r["delay_est_samples"]))
                valid_primary += 1
            elif int(r["delay_scan_peak_samples"]) >= 0:
                evidence_delays.append(int(r["delay_scan_peak_samples"]))
        if evidence_delays:
            d_cons = int(round(float(np.median(evidence_delays))))
            delay_consistency = float(np.mean([
                abs(d - d_cons) <= cfg.delay_consistency_tol for d in evidence_delays]))
        else:
            d_cons = None
            delay_consistency = 0.0
        delay_valid_fraction = valid_primary / len(rows)

        ref_delay = d_cons if d_cons is not None else 0
        ref_far = shifted_reference(far, start_sample, end_sample, ref_delay)
        resid_seg = residual_full[start_sample:end_sample]
        if resid_seg.size != ref_far.size:
            m = min(resid_seg.size, ref_far.size)
            resid_seg = resid_seg[:m]
            ref_far = ref_far[:m]
        resid_far_corr_seg = pearson_corr(resid_seg, ref_far)
        near_seg = near[start_sample:end_sample]
        near_far_corr_seg = pearson_corr(near_seg[:ref_far.size], ref_far)

        dominant, purity = _dominant_state(rows)
        near_fraction = float(np.mean([str(r["hyst_state"]) == STATE_NEAR_ONLY for r in rows]))
        far_fraction = float(np.mean([str(r["hyst_state"]) == STATE_FAR_ONLY for r in rows]))
        double_fraction = float(np.mean([str(r["hyst_state"]) == STATE_DOUBLE for r in rows]))

        ids, times = inspection_ids(start_sample, end_sample, sr, schedule)
        linked_di = ";".join(
            iv.interval_id for iv in intervals
            if iv.status == "accepted"
            and iv.start_sample < end_sample and iv.end_sample > start_sample
        )

        basis_parts = [
            f"主导状态={dominant}(纯度{purity:.2f};近{near_fraction:.2f}/远{far_fraction:.2f}/双{double_fraction:.2f})",
            f"能量比中位数={nf_ratio_med:+.2f}dB",
            f"近端RMS中位={near_rms_med:.4f}(门限{cfg.near_activity_rms})",
            f"残差RMS中位={resid_rms_med:.4f}(弱本地门限{cfg.weak_local_rms})",
            f"残差-远端段相关={resid_far_corr_seg:.3f}(帧中位{resid_corr_frame_med:.3f},门限{cfg.resid_corr_high})",
            f"近端-远端段相关={near_far_corr_seg:.3f}(门限{cfg.near_far_corr_high})",
            f"共识延迟={d_cons if d_cons is not None else '无远端参考'}采样,"
            f"延迟一致性={delay_consistency:.2f}(门限{cfg.delay_consistency_min})",
        ]

        label, rule_path, reason = _decide(
            cfg, dominant, purity, near_fraction, far_fraction,
            near_rms_med, resid_rms_med, resid_far_corr_seg, near_far_corr_seg,
            delay_consistency,
        )
        basis_parts.append(f"规则={rule_path}; {reason}")

        confidence, action, priority = _confidence(label, purity, near_rms_med,
                                                     cfg, resid_far_corr_seg,
                                                     near_far_corr_seg, delay_consistency)

        results.append({
            "sample_id": sample_id,
            "segment_id": f"AS-{sample_id}-{seg_idx:02d}",
            "start_frame": a,
            "end_frame": b,
            "start_sample": start_sample,
            "end_sample": end_sample,
            "duration_samples": end_sample - start_sample,
            "duration_sec": round((end_sample - start_sample) / sr, 4),
            "segment_frames": b - a + 1,
            "dominant_state": dominant,
            "state_purity": round(purity, 3),
            "near_fraction": round(near_fraction, 3),
            "far_fraction": round(far_fraction, 3),
            "double_fraction": round(double_fraction, 3),
            "near_rms_median": round(near_rms_med, 6),
            "far_rms_median": round(far_rms_med, 6),
            "resid_rms_median": round(resid_rms_med, 6),
            "nf_ratio_median_db": round(nf_ratio_med, 3),
            "res_atten_median_db": round(res_atten_med, 3),
            "resid_far_corr_frame_median": round(resid_corr_frame_med, 4),
            "resid_far_corr_segment": round(resid_far_corr_seg, 4),
            "near_far_corr_segment": round(near_far_corr_seg, 4),
            "consensus_delay_samples": d_cons if d_cons is not None else "",
            "delay_consistency": round(delay_consistency, 3),
            "delay_valid_fraction": round(delay_valid_fraction, 3),
            "attribution_category": label,
            "confidence": confidence,
            "suggested_action": action,
            "review_priority": priority,
            "rule_path": rule_path,
            "evidence_basis": " | ".join(basis_parts),
            "inspection_ids": ids,
            "inspection_times_sec": times,
            "linked_double_interval_ids": linked_di,
        })
    return results


def _decide(cfg: AuditConfig, dominant: str, purity: float, near_fraction: float,
            far_fraction: float, near_rms_med: float, resid_rms_med: float,
            resid_corr_seg: float, near_corr_seg: float, delay_consistency: float
            ) -> tuple[str, str, str]:
    # R1：近端单讲且能量超门限 -> 箱内活动
    if dominant == STATE_NEAR_ONLY and near_rms_med >= cfg.near_activity_rms:
        return (ATTRIB_BOX, "R1_near_only_energy_above_threshold",
                f"近单讲占比{purity:.2f}且中位近端RMS {near_rms_med:.4f}>={cfg.near_activity_rms}")

    delay_ok = delay_consistency >= cfg.delay_consistency_min
    # R2a：近端本地成分弱 + 残差与远端高度相关 + 延迟一致 -> 外部回声泄漏
    if (resid_rms_med <= cfg.weak_local_rms
            and resid_corr_seg >= cfg.resid_corr_high and delay_ok):
        return (ATTRIB_ECHO, "R2a_weak_local_residual_far_correlated",
                f"残差RMS {resid_rms_med:.4f}<={cfg.weak_local_rms}，残差-远端相关 "
                f"{resid_corr_seg:.3f}>={cfg.resid_corr_high}，延迟一致")

    # R2b：远单讲主导 + 近端与远端高相关 + 延迟一致 -> 外部回声泄漏
    # （自适应已充分消回声时，状态+延迟一致性+近端-远端相关构成等价回声证据）
    if (far_fraction >= 0.60 and near_corr_seg >= cfg.near_far_corr_high and delay_ok):
        return (ATTRIB_ECHO, "R2b_far_only_delay_consistent_echo",
                f"远单讲帧占比{far_fraction:.2f}，近端-远端相关{near_corr_seg:.3f}"
                f">={cfg.near_far_corr_high}，共识延迟一致({delay_consistency:.2f})")

    # R2c：残差本身与远端高度相关且远讲占主导 -> 回声未消净/路径失配泄漏
    if (far_fraction >= 0.50 and resid_corr_seg >= cfg.resid_corr_high and delay_ok):
        return (ATTRIB_ECHO, "R2c_residual_far_correlated_mismatch_leak",
                f"远讲帧占比{far_fraction:.2f}，残差-远端相关{resid_corr_seg:.3f}"
                f">={cfg.resid_corr_high}，延迟一致({delay_consistency:.2f})，"
                f"提示回声路径失配/越界导致泄漏")

    # R3：其余证据不足以支撑单一归属
    if dominant == STATE_DOUBLE or (near_fraction > 0.1 and far_fraction > 0.1):
        reason = "双讲/混合状态：箱内蜂声与外部回声同时存在，需人工复核"
    elif not delay_ok:
        reason = "延迟一致性不足，回声路径证据不稳定"
    elif near_corr_seg < cfg.near_far_corr_high and resid_corr_seg < cfg.resid_corr_high:
        reason = "近端与远端/残差与远端相关均不足，来源证据冲突"
    else:
        reason = "能量与相关证据处于模糊带，不能稳定归为单一来源"
    return ATTRIB_UNCERTAIN, "R3_insufficient_evidence", reason


def _confidence(label: str, purity: float, near_rms_med: float, cfg: AuditConfig,
                resid_corr: float, near_corr: float, delay_consistency: float
                ) -> tuple[float, str, str]:
    if label == ATTRIB_BOX:
        margin = min(1.0, max(0.0, (near_rms_med - cfg.near_activity_rms)
                              / cfg.near_activity_rms))
        conf = round(min(0.99, 0.62 + 0.25 * purity + 0.13 * margin), 3)
        return conf, "open_hive_for_inspection", "P1"
    if label == ATTRIB_ECHO:
        link = max(resid_corr, near_corr)
        strength = min(1.0, max(0.0, (link - 0.5) / 0.5))
        conf = round(min(0.98, 0.60 + 0.22 * delay_consistency + 0.16 * strength), 3)
        return conf, "exclude_as_external_echo", "P3"
    conf = round(0.42 + 0.18 * min(1.0, purity) + 0.10 * delay_consistency, 3)
    return min(0.70, conf), "manual_review_with_image_schedule", "P2"
