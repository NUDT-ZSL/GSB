"""独立验收：运行全部硬性核对并写出 output/verify_report.json。

核对项对应题面验收：
1. 语料解析/校验/非法标注拒绝；
2. 纯音掩蔽阈值 vs 独立解析值（容差），静音/纯噪声复杂度可区分；
3. 预算约束 + 从持久化 RD 表独立重跑贪心分配 + 从 PCM 独立复算频带码率；
4. 解码码流并独立复算感知质量评分，下限判定与清单一致；
5. 敏感平滑前后对比、建议分配预算与逐段依据；
6. 事件增量 vs 全量逐段一致（含持久化记录的独立比对）；
7. 查询筛选与账目文件一致、条件压力定位；
8. 事件路径/顺序/复用统计；
9. MDCT 完美重建；
10. 三类失败归因分类器的确定性单元核对。
11. 紧预算压力诊断产物（不达标清单/归因/平滑修复弧）。
"""
from __future__ import annotations

import csv
import json
import platform
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from . import config as C
from . import validate as V
from .entropy import decode_stream, read_bitstream
from .imdct import analysis_mdct, perfect_reconstruction_error
from .psycho import (build_band_layout, band_index_for_freqs, bark_hz,
                     quiet_threshold_db, lsb_rms_to_db)
from .view import filter_rows


class Check:
    def __init__(self, cid: str, name: str):
        self.id = cid
        self.name = name
        self.ok = True
        self.detail = ""
        self.metrics: Dict[str, Any] = {}

    def fail(self, detail: str, **metrics: Any) -> "Check":
        self.ok = False
        self.detail = detail
        self.metrics.update(metrics)
        return self

    def pass_(self, detail: str = "", **metrics: Any) -> "Check":
        self.detail = detail
        self.metrics.update(metrics)
        return self

    def to_dict(self) -> Dict[str, Any]:
        return {"id": self.id, "name": self.name, "ok": self.ok,
                "detail": self.detail, "metrics": self.metrics}


def _load_json(path: Path) -> Any:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _main_ids(accounts: Dict[str, Any]) -> List[str]:
    return [s["segment_id"] for s in accounts["segments"]]


# ---------------------------------------------------------------------------
# 独立解析纯音掩蔽曲线（不调用 psycho.assemble_masking_curve）
# ---------------------------------------------------------------------------

def independent_analytic_tone_curve(freq_hz: float, peak_i16: int
                                     ) -> Tuple[np.ndarray, int]:
    edges = np.asarray(C.CRITICAL_EDGES_HZ, dtype=np.float64)
    centers = np.sqrt(edges[:-1] * edges[1:])
    zc = bark_hz(centers)
    rms_lsb = peak_i16 / np.sqrt(2.0)
    tone_db = C.SPL_CALIB_DB + 20.0 * np.log10(rms_lsb / C.INT16_SCALE)
    tone_band = int(np.argmin(np.abs(centers - freq_hz)))
    thr = quiet_threshold_db(centers)
    levels = np.full(centers.size, -300.0)
    levels[tone_band] = tone_db
    for m in range(centers.size):
        if levels[m] <= -200:
            continue
        dz = zc - zc[m]
        spread = np.where(dz >= 0,
                          -C.SPREAD_UP_DB_PER_BARK * dz,
                          C.SPREAD_DOWN_DB_PER_BARK * dz)
        cand = levels[m] + spread - C.MASK_OFFSET_DB
        thr = np.maximum(thr, cand)
    return np.maximum(thr, C.QUIET_FLOOR_DB), tone_band


# ---------------------------------------------------------------------------
# 独立贪心复算（只读 rd_tables.json，算法按需求规则另行显式实现）
# ---------------------------------------------------------------------------

def independent_greedy(units: List[Dict[str, Any]], budget: int
                         ) -> Tuple[Dict[Tuple[str, int], int], int, str]:
    state = [0] * len(units)
    ptr = [0] * len(units)
    move_lists: List[List[Tuple[int, int, int, float]]] = []
    seg_order = {u["seg"]: i for i, u in enumerate(units)}
    for u in units:
        ml: List[Tuple[int, int, int, float]] = []
        qs = u["q"]
        rs = u["rate_bits"]
        dp = u["dist_perc"]
        for i in range(len(qs) - 1):
            d_r = rs[i] - rs[i + 1]
            if d_r <= 0:
                continue
            d_d = max(0.0, dp[i + 1] - dp[i])
            ml.append((i, i + 1, int(d_r), float(d_d / max(d_r, 1e-12))))
        move_lists.append(ml)
    total = sum(int(u["rate_bits"][0]) for u in units)
    respect_cap = True
    status = "ok"
    guard = 0
    while total > budget:
        guard += 1
        if guard > 200000:
            status = "infeasible"
            break
        best = None
        for ui, u in enumerate(units):
            p = ptr[ui]
            if p >= len(move_lists[ui]):
                continue
            i_from, i_to, d_r, ratio = move_lists[ui][p]
            q_to = u["q"][i_to]
            if respect_cap and q_to > int(u["cap_q"]):
                continue
            key = (ratio, seg_order.get(u["seg"], 0), u["band"], ui, p)
            if best is None or key < best[0]:
                best = (key, ui, i_to, d_r)
        if best is None:
            if respect_cap:
                respect_cap = False
                status = "cap_violated"
                continue
            status = "infeasible"
            break
        _, ui, i_to, d_r = best
        ptr[ui] += 1
        state[ui] = i_to
        total -= d_r
        if total <= budget:
            break
    choices: Dict[Tuple[str, int], int] = {}
    total_chosen = 0
    for ui, u in enumerate(units):
        q = int(u["q"][state[ui]])
        choices[(u["seg"], u["band"])] = q
        total_chosen += int(u["rate_bits"][state[ui]])
    return choices, total_chosen, status


def independent_rice_band_bits(coeffs_band: np.ndarray, q: int, r: int) -> int:
    """verify 自己的 Rice 码长复算（使用账目中记录的 r）。"""
    idx = np.round(coeffs_band.astype(np.float64) / q).astype(np.int64)
    u = np.abs(idx) * 2 + (idx < 0).astype(np.int64)
    return int(np.sum((u >> r) + 1 + r))


# ---------------------------------------------------------------------------
# 独立感知质量复算（同规格 STFT-NMR，独立实现）
# ---------------------------------------------------------------------------

def independent_quality(ref_i16: np.ndarray, dec_i16: np.ndarray,
                        frame_mask_lsb: np.ndarray, frame_centers: np.ndarray,
                        annotations: List[Dict[str, Any]],
                        k_db: float = C.QUALITY_CELL_K_DB,
                        sens_weight: float = C.QUALITY_SENS_WEIGHT
                        ) -> Tuple[float, float, Optional[float]]:
    n = min(ref_i16.size, dec_i16.size)
    err = (ref_i16[:n].astype(np.int64) - dec_i16[:n].astype(np.int64)).astype(np.float64)
    win_len, hop = C.STFT_WIN, C.STFT_HOP
    win = np.hanning(win_len)
    gain_sq = float(np.sum(win) ** 2)
    n_frames = max(1, int(np.ceil(max(0, n - win_len) / hop)) + 1)
    padded = np.zeros(n_frames * hop + win_len)
    padded[:n] = err
    freqs = np.fft.rfftfreq(win_len, d=1.0 / C.SAMPLE_RATE)
    edges = np.asarray(C.CRITICAL_EDGES_HZ)
    bidx = np.searchsorted(edges, freqs, side="right") - 1
    bidx = np.clip(bidx, 0, len(edges) - 2)
    bidx = np.where(freqs >= edges[-1], len(edges) - 2, bidx)
    n_bands = len(edges) - 1
    cell_sum = 0.0
    cell_count = 0
    sens_cells: List[float] = []
    sens_frames = set()
    w_samples = C.SENS_TRANSITION_SAMPLES
    for ann in annotations:
        lo = int(ann["start"]) - w_samples
        hi = int(ann["end"]) + w_samples
        for k in range(n_frames):
            center = k * hop + win_len // 2
            if lo <= center <= hi:
                sens_frames.add(k)
    for k in range(n_frames):
        frame = padded[k * hop:k * hop + win_len] * win
        spec = np.fft.rfft(frame)
        for b in range(n_bands):
            mask = bidx == b
            p2 = float(np.sum(np.abs(spec[mask]) ** 2))
            rms_err = np.sqrt(2.0 * p2 / gain_sq)
            t_mask = float(frame_mask_lsb[k, b]) if k < frame_mask_lsb.shape[0] else 1.0
            nmr = (rms_err ** 2) / (t_mask ** 2 + C.QUALITY_T0_LSB ** 2)
            nmr_db = 10.0 * np.log10(max(nmr, 1e-12))
            cell = float(np.exp(-max(0.0, nmr_db) / k_db))
            cell_sum += cell
            cell_count += 1
            if k in sens_frames:
                sens_cells.append(cell)
    q_global = cell_sum / max(1, cell_count)
    q_sens = (sum(sens_cells) / len(sens_cells)) if sens_cells else None
    score = q_global if q_sens is None else (1 - sens_weight) * q_global + sens_weight * q_sens
    return float(score), q_global, q_sens


def run_verify() -> Dict[str, Any]:
    checks: List[Check] = []

    # ---- C0 环境 ----
    c0 = Check("C0_env", "Python 3.10+ 与 NumPy 环境")
    py_ok = sys.version_info >= (3, 10)
    c0.pass_(f"python={sys.version.split()[0]} numpy={np.__version__}",
             python=sys.version.split()[0], numpy=np.__version__,
             platform=platform.platform()) if py_ok else c0.fail("需要 Python>=3.10")
    checks.append(c0)

    # ---- C1 校验报告与非法标注拒绝 ----
    c1 = Check("C1_validation", "语料格式/长度/对齐与非法标注拒绝")
    try:
        vr = _load_json(C.VALIDATION_PATH)
        manifest = V.load_manifest()
        main_entries = [e for e in manifest["segments"] if not e.get("is_probe")]
        problems = []
        if not vr.get("all_main_segments_ok"):
            problems.append("存在主段校验失败")
        if not vr.get("all_aligned"):
            problems.append("存在未对齐段")
        if not vr.get("fixture_all_handled"):
            problems.append("非法标注夹具未全部按预期拒绝/隔离")
        for seg in vr["segments"]:
            if not seg["is_probe"]:
                if seg["sample_rate"] != C.SAMPLE_RATE or seg["bit_depth"] != C.BIT_DEPTH:
                    problems.append(f"{seg['segment_id']} 位宽/采样率错误")
                if seg["pcm_n_samples"] != C.SEGMENT_N_SAMPLES:
                    problems.append(f"{seg['segment_id']} 长度不一致")
        fixture = vr.get("invalid_annotation_fixture", [])
        rejected_reasons = []
        for case in fixture:
            for rej in case.get("rejected", []):
                if not rej.get("reason"):
                    problems.append(f"夹具 {case['case_id']} 拒绝原因缺失")
                rejected_reasons.append(rej["reason"])
            # 越界坐标必须原样保留，不得截断
            for inp in case["input_annotations"]:
                if inp.get("end", 0) > C.SEGMENT_N_SAMPLES or inp.get("start", 0) < 0 \
                        or not isinstance(inp.get("start"), int) or inp.get("start", 0) >= inp.get("end", 1):
                    rej = next((r for r in case.get("rejected", [])
                                if r["annotation_id"] == inp.get("id")), None)
                    if rej is None:
                        problems.append(f"非法标注 {inp.get('id')} 未被拒绝")
                    elif "越界" in (rej.get("reason") or "") and rej.get("end") != inp["end"]:
                        problems.append(f"越界标注坐标被截断: {inp.get('id')}")
        if problems:
            c1.fail("; ".join(problems[:8]), n_fixture_cases=len(fixture))
        else:
            c1.pass_(f"8 个刺激段全部对齐；{len(fixture)} 个非法标注用例均给出原因并拒绝/隔离",
                     n_main=len(main_entries), n_fixture_cases=len(fixture),
                     n_rejected_reasons=len(rejected_reasons))
    except Exception as exc:  # noqa: BLE001
        c1.fail(f"校验报告读取失败: {exc!r}")
    checks.append(c1)

    # ---- C2 纯音掩蔽解析核对 + 静音/噪声区分 ----
    c2 = Check("C2_tone_masking", "纯音掩蔽阈值解析偏差与静音/噪声复杂度区分")
    try:
        psycho_rep = _load_json(C.PSYCHO_PATH)["segments"]
        tone_rep = psycho_rep[C.PROBE_TONE]
        ana_curve, tone_band = independent_analytic_tone_curve(1000.0, 16000)
        est_curve = np.asarray(tone_rep["mask_threshold_db"], dtype=float)
        diffs = np.abs(est_curve - ana_curve)
        max_err = float(np.max(diffs))
        band_err = float(diffs[tone_band])
        # 用磁盘 PCM 直接重算估计曲线，核对报告产物一致性
        tone_entry = next(e for e in manifest["segments"] if e["segment_id"] == C.PROBE_TONE)
        tone_wave = V.load_pcm(tone_entry)
        from .psycho import compute_psycho
        tone_psy = compute_psycho(C.PROBE_TONE, tone_wave)
        # 报告曲线按 3 位小数落盘，按相同舍入精度核对产物一致性
        artifact_err = float(np.max(np.abs(np.round(tone_psy.mask_threshold_db, 3)
                                          - np.round(est_curve, 3))))
        sil = psycho_rep[C.PROBE_SILENCE]
        noi = psycho_rep[C.PROBE_NOISE]
        sil_ci, sil_pe = sil["complexity_index"], sil["perceptual_entropy_bits"]
        noi_ci, noi_pe = noi["complexity_index"], noi["perceptual_entropy_bits"]
        problems = []
        if max_err > C.TONE_TOL_DB:
            problems.append(f"纯音曲线最大偏差 {max_err:.3f} dB > 容差 {C.TONE_TOL_DB}")
        if band_err > 0.5:
            problems.append(f"掩蔽带内偏差 {band_err:.3f} dB 过大")
        if artifact_err > 1e-6:
            problems.append(f"心理声学报告曲线与 PCM 重算不一致 ({artifact_err:.2e})")
        if not (sil_ci < 1e-9 and sil_pe < 1e-9):
            problems.append(f"静音复杂度非零: ci={sil_ci} pe={sil_pe}")
        if not (noi_ci > 30 and noi_pe > 1000):
            problems.append(f"纯噪声复杂度过低: ci={noi_ci} pe={noi_pe}")
        if not (noi_ci > 10 * max(sil_ci, 1e-12)):
            problems.append("静音/噪声复杂度区分度不足")
        metrics = {"max_curve_err_db": round(max_err, 4),
                   "masker_band_err_db": round(band_err, 4),
                   "artifact_recompute_err": artifact_err,
                   "silence_complexity": sil_ci, "silence_pe_bits": sil_pe,
                   "noise_complexity": round(noi_ci, 3), "noise_pe_bits": round(noi_pe, 1),
                   "tone_band": tone_band}
        if problems:
            c2.fail("; ".join(problems), **metrics)
        else:
            c2.pass_(f"纯音曲线最大偏差 {max_err:.3f} dB（容差 {C.TONE_TOL_DB}）；"
                     f"静音 CI={sil_ci:.2e}/PE={sil_pe:.2e}，噪声 CI={noi_ci:.1f}/PE={noi_pe:.0f}",
                     **metrics)
    except Exception as exc:  # noqa: BLE001
        c2.fail(f"纯音核对异常: {exc!r}")
    checks.append(c2)

    # ---- C3 预算约束 + 独立分配复算 + 码率复算 ----
    c3 = Check("C3_budget_accounts", "预算约束与分配账目独立复算")
    try:
        accounts = _load_json(C.ACCOUNTS_PATH)
        rd = _load_json(C.RD_TABLES_PATH)
        budget = int(accounts["budget_total_bits"])
        problems = []
        if not accounts.get("constraint_satisfied"):
            problems.append("账目声明预算约束未满足")
        if accounts["total_allocated_bits"] > budget:
            problems.append(f"总分配 {accounts['total_allocated_bits']} > 预算 {budget}")
        seg_sum = sum(s["allocated_bits"] for s in accounts["segments"])
        if seg_sum != accounts["total_allocated_bits"]:
            problems.append("分段比特之和与总账不一致")
        occ_sum = sum(s["budget_occupancy_fraction"] for s in accounts["segments"])
        if abs(occ_sum - accounts["budget_usage_ratio"]) > 1e-6:
            problems.append("预算占用比例求和不一致")
        # 独立贪心
        units: List[Dict[str, Any]] = []
        for sid in _main_ids(accounts):
            seg_rd = rd["segments"][sid]
            for u in seg_rd["units"]:
                units.append({"seg": sid, "band": u["band"], "cap_q": seg_rd["cap_q"],
                              "q": u["q"], "rate_bits": u["rate_bits"],
                              "dist_perc": u["dist_perc"]})
        ind_choices, ind_total, ind_status = independent_greedy(units, budget)
        q_mismatch = []
        rate_mismatch = []
        manifest = V.load_manifest()
        waves = {e["segment_id"]: V.load_pcm(e) for e in manifest["segments"]}
        layout = build_band_layout()
        for s in accounts["segments"]:
            sid = s["segment_id"]
            wave = waves[sid]
            coeffs = analysis_mdct(wave)
            for b in s["bands"]:
                key = (sid, b["band"])
                if ind_choices.get(key) != b["quant_step_q"]:
                    q_mismatch.append(f"{sid}/b{b['band']}: 账目 q={b['quant_step_q']} "
                                       f"独立复算 q={ind_choices.get(key)}")
                lo, hi = b["mdct_bin_range"]
                ind_bits = independent_rice_band_bits(
                    coeffs[:, lo:hi], b["quant_step_q"], b["rice_r"])
                if ind_bits != b["rate_bits"]:
                    rate_mismatch.append(f"{sid}/b{b['band']}: 账目 {b['rate_bits']} vs 复算 {ind_bits}")
        if q_mismatch:
            problems.append("独立贪心选步不一致: " + "; ".join(q_mismatch[:5]))
        if rate_mismatch:
            problems.append("PCM 独立码率复算不一致: " + "; ".join(rate_mismatch[:5]))
        # λ 交叉核对：贪心边际 λ 与二分 λ 同量级
        lam_g = accounts.get("lambda_star_greedy")
        lam_b = accounts.get("lambda_bisection")
        lam_ok = lam_g and lam_b and 0.2 < (lam_g / lam_b) < 5.0
        metrics = {"budget": budget, "total_allocated": accounts["total_allocated_bits"],
                    "usage_ratio": accounts["budget_usage_ratio"],
                    "independent_greedy_total": ind_total, "independent_status": ind_status,
                    "q_mismatches": len(q_mismatch), "rate_mismatches": len(rate_mismatch),
                    "lambda_greedy": lam_g, "lambda_bisection": lam_b, "lambda_consistent": bool(lam_ok)}
        if not lam_ok:
            problems.append(f"λ 交叉核对偏离: greedy={lam_g} bisect={lam_b}")
        if problems:
            c3.fail("; ".join(problems[:8]), **metrics)
        else:
            c3.pass_(f"总分配 {accounts['total_allocated_bits']}<=预算 {budget}（"
                     f"{accounts['budget_usage_pct']}%）；独立贪心选步与 PCM 码率复算全部一致；"
                     f"λ greedy={lam_g:.3e} ≈ bisect={lam_b:.3e}", **metrics)
    except Exception as exc:  # noqa: BLE001
        c3.fail(f"预算/账目核对异常: {exc!r}")
    checks.append(c3)

    # ---- C4 解码 + 独立质量复算 + 下限判定 ----
    c4 = Check("C4_quality", "码流解码与感知质量独立复算、下限判定")
    try:
        records = _load_json(C.RECORDS_PATH)["records"]
        quality_rep = _load_json(C.QUALITY_PATH)
        manifest = V.load_manifest()
        waves = {e["segment_id"]: V.load_pcm(e) for e in manifest["segments"]}
        anns_map = {e["segment_id"]: e.get("annotations", [])
                    for e in manifest["segments"] if not e.get("is_probe")}
        problems = []
        score_diffs = []
        decoded_ok = 0
        for sid, rec in records.items():
            stream_path = C.ROOT / rec["codec_base"]["stream_file"]
            if not stream_path.exists():
                stream_path = C.BITSTREAM_DIR / f"{sid}.alb"
            dec = decode_stream(read_bitstream(stream_path))["decoded_i16"]
            ref = waves[sid]
            if dec.size != ref.size:
                problems.append(f"{sid} 解码长度 {dec.size} != 参考 {ref.size}")
                continue
            decoded_ok += 1
            psy = compute_psycho(sid, ref)
            score_ind, _qg, _qs = independent_quality(
                ref, dec, psy.frame_mask_lsb, psy.frame_centers, anns_map[sid])
            reported = rec["quality_base"]["quality_score"]
            d = abs(score_ind - reported)
            score_diffs.append(d)
            if d > 2e-6:
                problems.append(f"{sid} 评分复算偏差 {d:.2e}（报告 {reported} 独立 {score_ind:.6f}）")
            floor = rec["quality_floor"]
            if rec["quality_base"]["passed"] != (reported >= floor):
                problems.append(f"{sid} 达标标志与分数/下限不一致")
        reported_below = set(quality_rep.get("below_floor_segments", []))
        record_below = {sid for sid, r in records.items() if not r["quality_base"]["passed"]}
        if reported_below != record_below:
            problems.append("quality_report 不达标清单与 records 不一致")
        for sid in record_below:
            cause = records[sid]["quality_base"].get("attribution", {}).get("primary_cause")
            if cause not in ("budget_insufficient", "mask_misestimation", "sensitive_uncovered"):
                problems.append(f"不达标段 {sid} 归因非法: {cause}")
        metrics = {"decoded_segments": decoded_ok,
                   "max_score_recompute_diff": float(max(score_diffs) if score_diffs else 0.0),
                   "below_floor": sorted(record_below)}
        if problems:
            c4.fail("; ".join(problems[:8]), **metrics)
        else:
            c4.pass_(f"{decoded_ok} 条码流全部可解码且长度一致；评分独立复算最大偏差 "
                     f"{max(score_diffs):.2e}；不达标清单={sorted(record_below) or '空'}",
                     **metrics)
    except Exception as exc:  # noqa: BLE001
        c4.fail(f"质量核对异常: {exc!r}")
    checks.append(c4)

    return _run_remaining_checks(checks, c0)


def _run_remaining_checks(checks: List[Check], c0: Check) -> Dict[str, Any]:
    # ---- C5 敏感平滑前后对比 + 建议预算/依据 ----
    c5 = Check("C5_sensitive", "敏感区间平滑量化对比与再分配建议")
    try:
        sens = _load_json(C.SENSITIVE_PATH)["segments"]
        rec_acc = _load_json(C.ACCOUNTS_RECOMMENDED_PATH)
        problems = []
        deltas = []
        for sid, sp in sens.items():
            before = sp["quality_before"]["quality_score"]
            after = sp["quality_after"]["quality_score"]
            deltas.append(after - before)
            if after < before - 1e-9:
                problems.append(f"{sid} 平滑后总分下降 {before:.4f}->{after:.4f}")
            ra = sp["reallocation"]
            if not ra.get("rationale"):
                problems.append(f"{sid} 缺少逐段取舍依据")
            if not ra.get("within_segment_budget"):
                problems.append(f"{sid} 建议分配超出段基份额")
            for mv in ra.get("moves", []):
                if not mv.get("rationale"):
                    problems.append(f"{sid} 存在无依据的再分配动作")
        if not rec_acc.get("constraint_satisfied"):
            problems.append("建议分配总和超过总预算")
        if rec_acc["total_allocated_bits"] > rec_acc["budget_total_bits"]:
            problems.append("建议账目预算约束失败")
        rec_rows = {s["segment_id"]: s for s in rec_acc["segments"]}
        for sid, sp in sens.items():
            qpl = sp["codec_recommended"]["quality"]["quality_score"]
            if abs(qpl - rec_rows[sid]["quality_score"]) > 1e-6:
                problems.append(f"{sid} 建议评分在 sensitive 报告与 accounts_recommended 不一致")
        metrics = {"mean_smooth_score_delta": round(float(np.mean(deltas)), 6),
                   "min_smooth_score_delta": round(float(min(deltas)), 6),
                   "recommended_total": rec_acc["total_allocated_bits"],
                   "budget": rec_acc["budget_total_bits"],
                   "n_segments": len(sens)}
        if problems:
            c5.fail("; ".join(problems[:8]), **metrics)
        else:
            c5.pass_(f"8 段平滑后评分均不低于处理前（平均 ΔQ={np.mean(deltas):+.4f}）；"
                     f"建议总码率 {rec_acc['total_allocated_bits']}<=预算 "
                     f"{rec_acc['budget_total_bits']}，逐段依据齐全", **metrics)
    except Exception as exc:  # noqa: BLE001
        c5.fail(f"敏感/再分配核对异常: {exc!r}")
    checks.append(c5)

    # ---- C6 增量 vs 全量逐段一致（含持久化记录独立比对）----
    c6 = Check("C6_incremental", "标注/标签修改依赖闭包增量与全量逐段一致")
    try:
        events = _load_json(C.EVENTS_PATH)
        problems = []
        if not events.get("overall_all_match"):
            problems.append(f"事件报告总体不一致: {events.get('first_mismatch')}")
        for step in events.get("steps", []):
            cmp = step.get("comparison", {})
            if not cmp.get("all_match"):
                problems.append(f"步骤 {step.get('step_id')} 不一致: {cmp.get('first_mismatch')}")
        inc_docs = _load_json(C.OUTPUT_DIR / "event_incremental_records.json")
        full_docs = _load_json(C.OUTPUT_DIR / "event_full_records.json")
        from .events import compare_records
        cmp_persist = compare_records(inc_docs["records"], full_docs["records"])
        if not cmp_persist["all_match"]:
            problems.append(f"持久化增量/全量记录不一致: {cmp_persist['first_mismatch']}")
        e1 = next(s for s in events["steps"] if s["step_id"] == "E1_annotation_change")
        if len(e1.get("unaffected_accounts_unchanged", [])) != 7:
            problems.append("E1 未受影响段账目保持数量不为 7")
        metrics = {"overall_all_match": events.get("overall_all_match"),
                   "persisted_all_match": cmp_persist["all_match"],
                   "first_mismatch": events.get("first_mismatch"),
                   "e1_unaffected": len(e1.get("unaffected_accounts_unchanged", [])),
                   "compared_segments": cmp_persist["n_segments_compared"]}
        if problems:
            c6.fail("; ".join(problems[:8]), **metrics)
        else:
            c6.pass_("E1-E4 增量与全量逐段逐字段一致，首个不一致为 null；"
                     "E1 的 7 个未受影响段账目与此前完全相同", **metrics)
    except Exception as exc:  # noqa: BLE001
        c6.fail(f"增量一致性核对异常: {exc!r}")
    checks.append(c6)

    # ---- C7 查询视图与筛选一致性 ----
    c7 = Check("C7_query", "诊断视图筛选与账目一致、条件压力可定位")
    try:
        view = _load_json(C.VIEW_JSON_PATH)
        rows = view["rows"]
        rec_acc = _load_json(C.ACCOUNTS_RECOMMENDED_PATH)
        base_acc = _load_json(C.ACCOUNTS_PATH)
        rec_map = {s["segment_id"]: s for s in rec_acc["segments"]}
        base_map = {s["segment_id"]: s for s in base_acc["segments"]}
        problems = []
        if len(rows) != 8:
            problems.append(f"视图行数 {len(rows)} != 8")
        for r in rows:
            ra = rec_map[r["segment_id"]]
            if r["allocated_bits"] != ra["allocated_bits"]:
                problems.append(f"{r['segment_id']} 视图比特与建议账目不一致")
            if abs(r["quality_score"] - ra["quality_score"]) > 1e-6:
                problems.append(f"{r['segment_id']} 视图评分与建议账目不一致")
            if r["passed"] != ra["passed"]:
                problems.append(f"{r['segment_id']} 达标标志不一致")
            if r["condition"] != base_map[r["segment_id"]]["condition"]:
                problems.append(f"{r['segment_id']} 条件标签不一致")
        # CSV 与 JSON 一致
        with open(C.VIEW_CSV_PATH, "r", encoding="utf-8-sig", newline="") as fh:
            csv_rows = list(csv.DictReader(fh))
        if {r["segment_id"] for r in csv_rows} != {r["segment_id"] for r in rows}:
            problems.append("CSV 与 JSON 视图段集合不一致")
        # 筛选结果与账目独立一致
        for cond in C.CONDITIONS:
            filtered = filter_rows(rows, condition=cond)
            expect = [sid for sid, r in rec_map.items() if r["condition"] == cond]
            if sorted(r["segment_id"] for r in filtered) != sorted(expect):
                problems.append(f"条件筛选 {cond} 结果与账目不一致")
        for passed in (True, False):
            filtered = filter_rows(rows, passed=passed)
            expect = sorted(sid for sid, r in rec_map.items() if bool(r["passed"]) == passed)
            if sorted(r["segment_id"] for r in filtered) != expect:
                problems.append(f"达标筛选 passed={passed} 与账目不一致")
        csum = view["condition_summary"]
        recomputed_bits = {c: sum(r["allocated_bits"] for r in rows if r["condition"] == c)
                           for c in C.CONDITIONS}
        for c, bits in recomputed_bits.items():
            if csum["by_condition"][c]["allocated_bits"] != bits:
                problems.append(f"条件汇总 {c} 比特重算不一致")
        pressure = csum["budget_pressure_condition"]
        top_bits_cond = max(recomputed_bits, key=lambda c: recomputed_bits[c])
        metrics = {"n_rows": len(rows),
                   "budget_pressure_condition": pressure,
                   "top_bits_condition": top_bits_cond,
                   "condition_bits": recomputed_bits,
                   "quality_risk_condition": csum.get("quality_risk_condition")}
        if problems:
            c7.fail("; ".join(problems[:8]), **metrics)
        else:
            c7.pass_(f"视图/CSV/筛选与账目完全一致；预算占用最高条件={top_bits_cond}，"
                     f"压力指数定位={pressure}", **metrics)
    except Exception as exc:  # noqa: BLE001
        c7.fail(f"查询视图核对异常: {exc!r}")
    checks.append(c7)

    # ---- C8 事件路径/顺序/复用统计 ----
    c8 = Check("C8_event_paths", "预算/标注事件处理路径、确定性顺序与复用统计")
    try:
        events = _load_json(C.EVENTS_PATH)
        ids = [s["step_id"] for s in events["steps"]]
        problems = []
        for required in ("E1_annotation_change", "E2_label_change",
                         "E3_budget_change", "E4_overlap_batch"):
            if required not in ids:
                problems.append(f"缺少事件步骤 {required}")
        e3 = next(s for s in events["steps"] if s["step_id"] == "E3_budget_change")
        if e3.get("path") != "full_reallocate_but_reuse_psycho":
            problems.append("预算事件未走全量重分配+PE 复用路径")
        if int(e3.get("reuse_stats", {}).get("psycho_reused", 0)) < 8:
            problems.append("预算事件未复用至少 8 段感知熵估计")
        e4 = next(s for s in events["steps"] if s["step_id"] == "E4_overlap_batch")
        order = e4.get("deterministic_order")
        if order != ["annotation_change", "budget_change"]:
            problems.append(f"交叠批次顺序非确定性约定: {order}")
        if not events.get("reuse_totals"):
            problems.append("缺少复用统计汇总")
        metrics = {"steps": ids, "e3_psycho_reused": e3.get("reuse_stats", {}).get("psycho_reused"),
                   "e4_order": order, "reuse_totals": events.get("reuse_totals")}
        if problems:
            c8.fail("; ".join(problems), **metrics)
        else:
            c8.pass_("四类事件路径齐全；交叠按 标注→预算 确定性处理；预算事件复用 8+ 段 PE",
                     **metrics)
    except Exception as exc:  # noqa: BLE001
        c8.fail(f"事件路径核对异常: {exc!r}")
    checks.append(c8)

    # ---- C9 MDCT 完美重建 ----
    c9 = Check("C9_mdct_pr", "整数 MDCT 无量化往返重建精度")
    try:
        err = perfect_reconstruction_error()
        if err > 10:
            c9.fail(f"MDCT 往返最大误差 {err} 样本过大")
        else:
            c9.pass_(f"整数系数往返最大绝对误差 {err} 样本（仅整数化舍入）", max_abs_err=err)
    except Exception as exc:  # noqa: BLE001
        c9.fail(f"MDCT 核对异常: {exc!r}")
    checks.append(c9)

    # ---- C10 归因分类器三类路径 ----
    c10 = Check("C10_attribution_rules", "三类失败归因规则确定性")
    try:
        from .quality import attribute_failure
        a_budget = attribute_failure(score=0.70, floor=0.80, score_global=0.72,
                                     score_sensitive=0.70, has_annotations=True,
                                     budget_flag=True, mask_gap_db=2.0,
                                     sensitive_weak=True)
        a_sens = attribute_failure(score=0.78, floor=0.80, score_global=0.86,
                                   score_sensitive=0.74, has_annotations=True,
                                   budget_flag=False, mask_gap_db=2.0,
                                   sensitive_weak=True)
        a_mask = attribute_failure(score=0.79, floor=0.80, score_global=0.79,
                                   score_sensitive=0.80, has_annotations=True,
                                   budget_flag=False, mask_gap_db=10.0,
                                   sensitive_weak=False, audible_cell_fraction=0.2)
        ok = (a_budget["primary_cause"] == "budget_insufficient"
              and a_sens["primary_cause"] == "sensitive_uncovered"
              and a_mask["primary_cause"] == "mask_misestimation")
        metrics = {"budget_case": a_budget["primary_cause"],
                   "sensitive_case": a_sens["primary_cause"],
                   "mask_case": a_mask["primary_cause"]}
        if ok:
            c10.pass_("budget/sensitive/mask 三类归因均按规则命中", **metrics)
        else:
            c10.fail(f"归因结果错误: {metrics}", **metrics)
    except Exception as exc:  # noqa: BLE001
        c10.fail(f"归因规则核对异常: {exc!r}")
    checks.append(c10)

    # ---- C11 紧预算压力诊断：真实流水线的不达标清单/归因/平滑修复 ----
    c11 = Check("C11_stress_diagnostic", "紧预算下不达标段归因与敏感平滑修复弧")
    try:
        stress_path = C.OUTPUT_DIR / "stress_diagnostic.json"
        if not stress_path.exists():
            c11.fail("缺少 output/stress_diagnostic.json（请先运行 events/all）")
        else:
            st = _load_json(stress_path)
            rows = {r["segment_id"]: r for r in st["rows"]}
            below = st.get("below_floor_segments", [])
            problems = []
            if not below:
                problems.append("压力预算下未产生任何不达标段，诊断弧未被演示")
            for sid in below:
                row = rows.get(sid, {})
                cause = row.get("primary_cause")
                if cause not in ("budget_insufficient", "mask_misestimation",
                                 "sensitive_uncovered"):
                    problems.append(f"{sid} 归因非法: {cause}")
                if row.get("base_passed") is not False:
                    problems.append(f"{sid} 清单与 passed 标志不一致")
                if row.get("smooth_delta", 0) < -1e-9:
                    problems.append(f"{sid} 平滑后评分下降")
            # 压力场景中至少有一个不达标段的归因来自三类规则之一且证据齐全
            evidence_ok = all(rows[s].get("attribution_evidence") for s in below)
            metrics = {"stress_budget": st.get("budget_total_bits"),
                       "allocator_status": st.get("allocator_status"),
                       "below_floor": below,
                       "recovered_by_smooth": [s for s in below
                                              if rows[s].get("smooth_recovers")],
                       "evidence_ok": evidence_ok}
            if problems or not evidence_ok:
                c11.fail("; ".join(problems) or "归因证据缺失", **metrics)
            else:
                rec = metrics["recovered_by_smooth"]
                c11.pass_(f"压力预算 {st.get('budget_total_bits')} 下不达标段 {below} 均有合法归因；"
                          f"敏感平滑修复 {rec or '（评分均改善）'}", **metrics)
    except Exception as exc:  # noqa: BLE001
        c11.fail(f"压力诊断核对异常: {exc!r}")
    checks.append(c11)

    report = {
        "format": "alab-verify-report-v1",
        "ok": all(c.ok for c in checks),
        "n_checks": len(checks),
        "n_passed": sum(1 for c in checks if c.ok),
        "checks": [c.to_dict() for c in checks],
    }
    C.VERIFY_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(C.VERIFY_PATH, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    for c in checks:
        print(f"[{'PASS' if c.ok else 'FAIL'}] {c.id:12s} {c.name} — {c.detail}")
    print(f"\nVERIFY {report['n_passed']}/{report['n_checks']} checks passed; "
          f"report -> {C.VERIFY_PATH}")
    return report


def main() -> int:
    report = run_verify()
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
