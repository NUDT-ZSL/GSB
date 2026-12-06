"""端到端分析编排：把各模块串成可反复运行的流水线并落盘全部账目/报告。"""
from __future__ import annotations

import copy
import hashlib
import json
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from . import config as C
from . import validate as V
from .psycho import compute_psycho, PsychoFeatures
from .imdct import analysis_mdct
from .rdo import (RDUnit, AllocationResult, build_all_rd_units, greedy_allocate,
                  lagrangian_bisect, rd_tables_to_json, segment_downshift_ranking,
                  targeted_local_plan, find_q_index)
from .entropy import encode_stream, write_bitstream
from .quality import (calibrate_q_cap, score_quality, masking_gap_db,
                      attribute_failure, frame_band_nmr)
from .sensitive import sensitivity_profile, build_smooth_q_kb, schedule_summary


class ComputeCache:
    """跨运行复用心理声学/MDCT 结果（预算事件复用感知熵估计）。"""

    def __init__(self) -> None:
        self.psycho: Dict[str, PsychoFeatures] = {}
        self.coeffs: Dict[str, np.ndarray] = {}
        self.psycho_reused = 0
        self.psycho_recomputed = 0
        self.coeffs_reused = 0
        self.coeffs_recomputed = 0

    def get_psycho(self, sid: str, wave: np.ndarray, force: bool = False) -> PsychoFeatures:
        if not force and sid in self.psycho:
            self.psycho_reused += 1
            return self.psycho[sid]
        self.psycho_recomputed += 1
        psy = compute_psycho(sid, wave)
        self.psycho[sid] = psy
        return psy

    def get_coeffs(self, sid: str, wave: np.ndarray, force: bool = False) -> np.ndarray:
        if not force and sid in self.coeffs:
            self.coeffs_reused += 1
            return self.coeffs[sid]
        self.coeffs_recomputed += 1
        coeffs = analysis_mdct(wave)
        self.coeffs[sid] = coeffs
        return coeffs

    def stats(self) -> Dict[str, int]:
        return {
            "psycho_reused": self.psycho_reused,
            "psycho_recomputed": self.psycho_recomputed,
            "coeffs_reused": self.coeffs_reused,
            "coeffs_recomputed": self.coeffs_recomputed,
        }


def canonical_json_hash(obj: Any) -> str:
    blob = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      default=_json_default).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def rel_artifact(path: Path) -> str:
    """产物路径的可移植表示（相对仓库根；工作目录被环境变量重定向时用绝对路径）。"""
    try:
        return str(path.resolve().relative_to(C.ROOT.resolve()))
    except ValueError:
        return str(path)


def _json_default(o: Any) -> Any:
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.floating):
        return float(o)
    if isinstance(o, np.ndarray):
        return o.tolist()
    return str(o)


@dataclass
class AnalysisResult:
    manifest: Dict[str, Any]
    validation_report: Dict[str, Any]
    waves: Dict[str, np.ndarray]
    budget: int
    cache: ComputeCache
    psycho: Dict[str, PsychoFeatures] = field(default_factory=dict)
    caps: Dict[str, int] = field(default_factory=dict)
    cap_scores: Dict[str, Dict[int, float]] = field(default_factory=dict)
    coeffs: Dict[str, np.ndarray] = field(default_factory=dict)
    units_const: Dict[str, List[RDUnit]] = field(default_factory=dict)
    units_smooth: Dict[str, List[RDUnit]] = field(default_factory=dict)
    g_k: Dict[str, np.ndarray] = field(default_factory=dict)
    alloc_base: Optional[AllocationResult] = None
    alloc_lambda_cross: Optional[Tuple[float, int, list]] = None
    ranking: List[Dict[str, Any]] = field(default_factory=list)
    records: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    elapsed_s: float = 0.0

    def main_entries(self) -> List[Dict[str, Any]]:
        return [e for e in self.manifest["segments"] if not e.get("is_probe")]


def apply_overrides(manifest: Dict[str, Any],
                    label_overrides: Optional[Dict[str, str]] = None,
                    annotation_overrides: Optional[Dict[str, List[Dict[str, Any]]]] = None
                    ) -> Dict[str, Any]:
    man = copy.deepcopy(manifest)
    for entry in man["segments"]:
        sid = entry["segment_id"]
        if label_overrides and sid in label_overrides:
            entry["condition_original"] = entry.get("condition", entry["condition"])
            entry["condition"] = label_overrides[sid]
        if annotation_overrides and sid in annotation_overrides:
            entry["annotations"] = copy.deepcopy(annotation_overrides[sid])
    return man


def _move_rationale(sid: str, cond: str, moves: List[Dict[str, Any]],
                    n_ann: int, q_min: int) -> str:
    if not moves:
        return (f"{sid}（{cond}）：敏感平滑的增码可由段内现有码率份额吸收，"
                f"{n_ann} 个区间采用平滑细化（区内最细步长 {q_min}、"
                f"{C.SENS_TRANSITION_MS:.0f}ms 重叠窗过渡），无需降档。")
    coarsen = [m for m in moves if m["q_to"] > m["q_from"]]
    refine = [m for m in moves if m["q_to"] < m["q_from"]]
    coarsen.sort(key=lambda m: m["distortion_cost_per_bit"])
    parts = [f"频带 b{m['band']} 步长 {m['q_from']}->{m['q_to']}（省 {m['bits_saved']} bits，"
             f"单位比特感知失真代价 {m['distortion_cost_per_bit']:.2e}，段内收益最低）"
             for m in coarsen[:3]]
    text = (f"{sid}（{cond}）：在本段基线码率份额内，针对 {n_ann} 个敏感事件区间的平滑调度"
            f"（区内最细步长 {q_min}、{C.SENS_TRANSITION_MS:.0f}ms 重叠窗过渡）重优化频带步长，"
            f"共调整 {len(moves)} 个频带（降档 {len(coarsen)}、细化 {len(refine)}）。")
    if parts:
        text += " 腾码优先取自单位比特失真收益最低的高掩蔽平稳带：" + "；".join(parts) + "。"
    text += " 所有步长均不越过质量下限标定的步长上限，建议后段内码率不超过原份额。"
    return text


def build_segment_record(entry: Dict[str, Any], wave: np.ndarray,
                         result: AnalysisResult,
                         base_choice_map: Dict[int, Any],
                         base_decoded_path: Optional[Path],
                         persist: bool = True) -> Dict[str, Any]:
    """构建单段完整账目/诊断记录（增量与全量共用，保证逐字段一致）。"""
    sid = entry["segment_id"]
    cond = entry["condition"]
    floor = float(entry["quality_floor"])
    annotations = entry.get("annotations", [])
    psy = result.psycho[sid]
    cap_q = result.caps[sid]
    coeffs = result.coeffs[sid]
    layout = psy.layout
    k_frames = coeffs.shape[0]
    n_bands = layout.n_bands
    base_q = {b: int(base_choice_map[b].q) for b in range(n_bands)}
    q_b_base = np.array([base_q[b] for b in range(n_bands)], dtype=np.int64)

    # ---- 基线：全局 RDO 名义步长、无敏感平滑 ----
    q_kb_base = np.repeat(q_b_base[None, :], k_frames, axis=0)
    base_stream = encode_stream(sid, coeffs, q_kb_base, layout.mdct_bin_ranges,
                                 mode="constant", n_samples=wave.size)
    base_path = C.BITSTREAM_DIR / f"{sid}.alb"
    if persist:
        write_bitstream(base_stream.data, base_path)
    if base_decoded_path is not None and persist:
        base_decoded_path.parent.mkdir(parents=True, exist_ok=True)
        base_stream.decoded_i16.tofile(base_decoded_path)

    q_base = score_quality(wave, base_stream.decoded_i16, psy, annotations)
    gap_db = masking_gap_db(psy, annotations)
    nmr_db, _cell = frame_band_nmr(wave, base_stream.decoded_i16, psy)
    audible_cell_fraction = float(np.mean(nmr_db > 0.0))
    seg_crossed = any(c["segment_id"] == sid for c in result.alloc_base.cap_crossings)
    budget_flag = bool(seg_crossed and result.alloc_base.status != "ok")

    qs_base = q_base.score_sensitive
    sensitive_weak = bool(
        annotations and qs_base is not None
        and (qs_base < floor or (q_base.score_global - qs_base >= 0.02))
    )
    attr_base = attribute_failure(
        score=q_base.score, floor=floor, score_global=q_base.score_global,
        score_sensitive=qs_base, has_annotations=bool(annotations),
        budget_flag=budget_flag, mask_gap_db=gap_db,
        sensitive_weak=sensitive_weak,
        audible_cell_fraction=audible_cell_fraction,
    )

    # ---- 敏感平滑（同一泰名步长）：处理后对照 ----
    q_kb_smooth = build_smooth_q_kb(q_b_base, result.g_k[sid], n_bands)
    sens_stream = encode_stream(f"{sid}_sensitive", coeffs, q_kb_smooth,
                                 layout.mdct_bin_ranges, mode="smooth", n_samples=wave.size)
    sens_path = C.BITSTREAM_DIR / f"{sid}.sensitive.alb"
    if persist:
        write_bitstream(sens_stream.data, sens_path)
    q_smooth = score_quality(wave, sens_stream.decoded_i16, psy, annotations)
    sched = schedule_summary(q_b_base, q_kb_smooth, annotations)

    # ---- 段内再分配：在本段基线码率份额内对“平滑调度 RD 表”做拉格朗日贪心 ----
    seg_base_bits = int(base_stream.payload_bits)
    local_alloc = greedy_allocate(result.units_smooth[sid], seg_base_bits,
                                  respect_cap=True)
    local_choice = local_alloc.choices_by_segment()[sid]
    q_b_rec = np.array([int(local_choice[b].q) for b in range(n_bands)], dtype=np.int64)
    q_kb_rec = build_smooth_q_kb(q_b_rec, result.g_k[sid], n_bands)
    rec_stream = encode_stream(f"{sid}_recommended", coeffs, q_kb_rec,
                                layout.mdct_bin_ranges, mode="smooth", n_samples=wave.size)
    rec_path = C.BITSTREAM_DIR / f"{sid}.recommended.alb"
    if persist:
        write_bitstream(rec_stream.data, rec_path)
    q_rec = score_quality(wave, rec_stream.decoded_i16, psy, annotations)

    # 对外账目：相对基线名义步长的有向调整（逐段取舍依据）
    smooth_unit_by_band = {u.band: u for u in result.units_smooth[sid]}
    rec_moves: List[Dict[str, Any]] = []
    for b in range(n_bands):
        q_from = int(base_q[b])
        q_to = int(q_b_rec[b])
        if q_to == q_from:
            continue
        unit = smooth_unit_by_band[b]
        i_from = find_q_index(unit, q_from)
        i_to = find_q_index(unit, q_to)
        bits_delta = int(unit.rates[i_to] - unit.rates[i_from])
        dist_delta = float(unit.dist_perc[i_to] - unit.dist_perc[i_from])
        ratio = dist_delta / max(abs(bits_delta), 1)
        rec_moves.append({
            "band": int(b),
            "freq_low_hz": round(float(layout.edges_hz[b]), 1),
            "freq_high_hz": round(float(layout.edges_hz[b + 1]), 1),
            "q_from": q_from,
            "q_to": q_to,
            "bits_delta": bits_delta,
            "bits_saved": int(max(0, -bits_delta)),
            "distortion_cost_per_bit": round(ratio, 12),
            "within_cap": bool(q_to <= cap_q),
            "rationale": (f"频带 b{b}（{layout.edges_hz[b]:.0f}-"
                          f"{layout.edges_hz[b + 1]:.0f}Hz）名义步长 {q_from}->{q_to}，"
                          f"平滑调度下该带码率变化 {bits_delta:+d} bits，"
                          f"边际感知失真/比特={ratio:.2e}"),
        })
    rec_moves.sort(key=lambda m: (m["q_to"] <= m["q_from"],
                                  m["distortion_cost_per_bit"]))
    q_min = int(q_kb_rec.min())
    rationale = _move_rationale(sid, cond, rec_moves, len(annotations), q_min)
    plan_status = local_alloc.status
    shortfall_bits = int(max(0, rec_stream.payload_bits - seg_base_bits))

    band_rows = []
    for b, (lo_bin, hi_bin) in enumerate(layout.mdct_bin_ranges):
        ch = base_choice_map[b]
        band_rows.append({
            "band": b,
            "freq_low_hz": round(float(layout.edges_hz[b]), 1),
            "freq_high_hz": round(float(layout.edges_hz[b + 1]), 1),
            "mdct_bin_range": [int(lo_bin), int(hi_bin)],
            "quant_step_q": int(ch.q),
            "rice_r": int(base_stream.rice_r[b]),
            "rate_bits": int(base_stream.band_bits[b]),
            "rd_model_rate_bits": int(ch.rate_bits),
            "distortion_perc": round(float(ch.dist_perc), 10),
            "distortion_raw_sse": round(float(ch.dist_raw), 3),
            "mask_threshold_db": round(float(psy.mask_threshold_db[b]), 3),
            "mask_threshold_lsb": round(float(psy.mask_threshold_lsb[b]), 2),
        })

    rank_row = next((r for r in result.ranking if r["segment_id"] == sid), None)
    seg_d = sum(ch.dist_perc for ch in base_choice_map.values())
    total_d_all = sum(c.dist_perc for c in result.alloc_base.choices) or 1.0
    record = {
        "segment_id": sid,
        "index": int(entry.get("index", 0)),
        "condition": cond,
        "condition_original": str(entry.get("condition_original", cond)),
        "is_probe": False,
        "seed": int(entry["seed"]),
        "sample_rate": int(entry["sample_rate"]),
        "bit_depth": int(entry["bit_depth"]),
        "n_samples": int(wave.size),
        "duration_s": round(wave.size / C.SAMPLE_RATE, 6),
        "quality_floor": floor,
        "annotations": annotations,
        "sample_summary": V.sample_summary(wave),
        "psycho": {
            **psy.curve_payload(),
            "complexity_index": round(psy.complexity_index, 6),
            "perceptual_entropy_bits": round(psy.perceptual_entropy_bits, 3),
        },
        "cap_q": cap_q,
        "cap_calibration_global_scores": {str(q): round(s, 6) for q, s in result.cap_scores[sid].items()},
        "attribution_diagnostics": {
            "mask_gap_db": round(gap_db, 3),
            "audible_cell_fraction": round(audible_cell_fraction, 6),
            "sensitive_weak": bool(sensitive_weak),
            "budget_flag": budget_flag,
        },
        "allocation": {
            "budget_total_bits": int(result.budget),
            "segment_allocated_bits": int(base_stream.payload_bits),
            "segment_model_bits": int(sum(ch.rate_bits for ch in base_choice_map.values())),
            "budget_occupancy_fraction": round(base_stream.payload_bits / result.budget, 8),
            "distortion_perc_total": round(float(seg_d), 8),
            "distortion_contribution_share": round(float(seg_d / total_d_all), 8),
            "next_cut_cost_per_bit": None if rank_row is None else rank_row["next_cut_cost_per_bit"],
            "downshift_priority": None if rank_row is None else rank_row["cut_priority"],
            "cap_crossed": bool(budget_flag),
            "bands": band_rows,
        },
        "codec_base": {
            "stream_file": rel_artifact(base_path),
            "payload_bits": int(base_stream.payload_bits),
            "total_bytes": int(len(base_stream.data)),
            "rice_r": [int(r) for r in base_stream.rice_r],
            "decoded_pcm_file": rel_artifact(base_decoded_path) if base_decoded_path is not None else None,
        },
        "quality_base": {**q_base.to_dict(), "quality_floor": floor,
                         "passed": bool(q_base.score >= floor), "attribution": attr_base},
        "sensitive": {
            "config": {"sens_q_factor": C.SENS_Q_FACTOR, "transition_ms": C.SENS_TRANSITION_MS,
                       "transition_samples": C.SENS_TRANSITION_SAMPLES,
                       "weight_in_score": C.QUALITY_SENS_WEIGHT},
            "schedule": sched,
            "stream_file": rel_artifact(sens_path),
            "payload_bits": int(sens_stream.payload_bits),
            "delta_bits_vs_base": int(sens_stream.payload_bits - base_stream.payload_bits),
            "quality_before": q_base.to_dict(),
            "quality_after": q_smooth.to_dict(),
            "improvement": {
                "score_delta": round(float(q_smooth.score - q_base.score), 6),
                "sensitive_score_delta": (None if q_smooth.score_sensitive is None or q_base.score_sensitive is None
                                          else round(float(q_smooth.score_sensitive - q_base.score_sensitive), 6)),
            },
            "reallocation": {
                "strategy": "segment_local_lagrangian_reopt_smooth",
                "segment_base_bit_budget": seg_base_bits,
                "smooth_at_base_payload_bits": int(sens_stream.payload_bits),
                "q_nominal_base": [int(x) for x in q_b_base],
                "q_nominal_recommended": [int(x) for x in q_b_rec],
                "moves": rec_moves,
                "recommended_payload_bits": int(rec_stream.payload_bits),
                "recommended_model_bits": int(local_alloc.total_rate_bits),
                "within_segment_budget": bool(rec_stream.payload_bits <= seg_base_bits),
                "plan_status": plan_status,
                "shortfall_bits": shortfall_bits,
                "rationale": rationale,
            },
            "codec_recommended": {
                "stream_file": rel_artifact(rec_path),
                "payload_bits": int(rec_stream.payload_bits),
                "total_bytes": int(len(rec_stream.data)),
                "quality": {**q_rec.to_dict(), "quality_floor": floor,
                            "passed": bool(q_rec.score >= floor)},
            },
        },
        "final_view": {"stage": "recommended",
                       "allocated_bits": int(rec_stream.payload_bits),
                       "quality_score": round(float(q_rec.score), 6),
                       "quality_score_sensitive": None if q_rec.score_sensitive is None
                       else round(float(q_rec.score_sensitive), 6),
                       "passed": bool(q_rec.score >= floor)},
    }
    return record


def run_analysis(*, write: bool = False,
                 budget: Optional[int] = None,
                 manifest: Optional[Dict[str, Any]] = None,
                 waves: Optional[Dict[str, np.ndarray]] = None,
                 cache: Optional[ComputeCache] = None,
                 label_overrides: Optional[Dict[str, str]] = None,
                 annotation_overrides: Optional[Dict[str, List[Dict[str, Any]]]] = None,
                 write_bitstreams: bool = True) -> AnalysisResult:
    """执行完整分析流水线；write=True 时落盘全部标准产物。"""
    t_start = time.time()
    C.ensure_dirs()
    cache = cache or ComputeCache()

    base_manifest = manifest or V.load_manifest()
    manifest = apply_overrides(base_manifest, label_overrides, annotation_overrides)
    eff_budget = int(budget if budget is not None
                     else manifest.get("total_budget_bits", C.TOTAL_BUDGET_BITS))
    manifest["total_budget_bits"] = eff_budget

    validation_report, loaded_waves, _results = V.validate_corpus(manifest)
    if waves is not None:
        loaded_waves.update(waves)
    waves = loaded_waves

    result = AnalysisResult(manifest=manifest, validation_report=validation_report,
                            waves=waves, budget=eff_budget, cache=cache)

    for entry in manifest["segments"]:
        result.psycho[entry["segment_id"]] = cache.get_psycho(
            entry["segment_id"], waves[entry["segment_id"]])

    for entry in result.main_entries():
        sid = entry["segment_id"]
        wave = waves[sid]
        psy = result.psycho[sid]
        floor = float(entry["quality_floor"])
        cap_q, cap_scores = calibrate_q_cap(wave, psy, floor)
        result.caps[sid] = cap_q
        result.cap_scores[sid] = cap_scores
        result.coeffs[sid] = cache.get_coeffs(sid, wave)
        result.units_const[sid] = build_all_rd_units(
            sid, result.coeffs[sid], psy.layout, psy.mask_threshold_lsb,
            wave.size, cap_q, mode="constant")
        _, g_k = sensitivity_profile(entry.get("annotations", []), wave.size)
        result.g_k[sid] = g_k
        result.units_smooth[sid] = build_all_rd_units(
            sid, result.coeffs[sid], psy.layout, psy.mask_threshold_lsb,
            wave.size, cap_q, mode="smooth", g_k=g_k)

    all_const_units = [u for sid in result.units_const for u in result.units_const[sid]]
    result.alloc_base = greedy_allocate(all_const_units, eff_budget, respect_cap=True)
    result.ranking = segment_downshift_ranking(result.alloc_base, all_const_units)
    try:
        lam, lam_total, _ = lagrangian_bisect(all_const_units, eff_budget)
        result.alloc_lambda_cross = (lam, lam_total, None)
        result.alloc_base.lambda_bisect = lam
    except Exception:
        result.alloc_lambda_cross = None

    choice_map = result.alloc_base.choices_by_segment()
    for entry in result.main_entries():
        sid = entry["segment_id"]
        base_decoded_path = C.DECODED_DIR / f"{sid}.pcm" if write_bitstreams else None
        result.records[sid] = build_segment_record(
            entry, waves[sid], result, choice_map[sid], base_decoded_path,
            persist=write)

    result.elapsed_s = round(time.time() - t_start, 2)
    if write:
        write_all_artifacts(result)
    return result


def _accounts_payload(result: AnalysisResult, recommended: bool = False) -> Dict[str, Any]:
    alloc = result.alloc_base
    seg_rows = []
    for entry in result.main_entries():
        sid = entry["segment_id"]
        rec = result.records[sid]
        if recommended:
            sa = rec["sensitive"]["reallocation"]
            qrec = rec["sensitive"]["codec_recommended"]["quality"]
            seg_rows.append({
                "segment_id": sid,
                "condition": rec["condition"],
                "allocated_bits": int(sa["recommended_payload_bits"]),
                "budget_occupancy_fraction": round(sa["recommended_payload_bits"] / result.budget, 8),
                "quality_score": qrec["quality_score"],
                "quality_score_sensitive": qrec["score_sensitive"],
                "quality_floor": rec["quality_floor"],
                "passed": qrec["passed"],
                "cap_q": rec["cap_q"],
                "strategy": sa["strategy"],
                "plan_status": sa["plan_status"],
                "shortfall_bits": sa["shortfall_bits"],
                "within_segment_budget": sa["within_segment_budget"],
                "reallocation_moves": sa["moves"],
                "rationale": sa["rationale"],
                "base_allocated_bits": rec["allocation"]["segment_allocated_bits"],
                "base_quality_score": rec["quality_base"]["quality_score"],
                "base_passed": rec["quality_base"]["passed"],
                "smooth_quality_score": rec["sensitive"]["quality_after"]["quality_score"],
            })
        else:
            al = rec["allocation"]
            qb = rec["quality_base"]
            seg_rows.append({
                "segment_id": sid,
                "condition": rec["condition"],
                "seed": rec["seed"],
                "allocated_bits": al["segment_allocated_bits"],
                "model_bits": al["segment_model_bits"],
                "budget_occupancy_fraction": al["budget_occupancy_fraction"],
                "budget_occupancy_pct": round(100.0 * al["budget_occupancy_fraction"], 3),
                "distortion_perc_total": al["distortion_perc_total"],
                "distortion_contribution_share": al["distortion_contribution_share"],
                "next_cut_cost_per_bit": al["next_cut_cost_per_bit"],
                "downshift_priority": al["downshift_priority"],
                "cap_q": rec["cap_q"],
                "cap_crossed": al["cap_crossed"],
                "quality_score": qb["quality_score"],
                "quality_global": qb["score_global"],
                "quality_sensitive": qb["score_sensitive"],
                "quality_floor": rec["quality_floor"],
                "passed": qb["passed"],
                "attribution": qb["attribution"],
                "diagnostics": rec["attribution_diagnostics"],
                "bands": al["bands"],
                "stream_file": rec["codec_base"]["stream_file"],
            })
    total_allocated = sum(r["allocated_bits"] for r in seg_rows)
    payload = {
        "format": "alab-accounts-recommended-v1" if recommended else "alab-accounts-v1",
        "budget_total_bits": result.budget,
        "total_allocated_bits": int(total_allocated),
        "budget_usage_ratio": round(total_allocated / result.budget, 8),
        "budget_usage_pct": round(100.0 * total_allocated / result.budget, 3),
        "slack_bits": int(result.budget - total_allocated),
        "constraint_satisfied": bool(total_allocated <= result.budget),
        "allocator_status": alloc.status if alloc else None,
        "lambda_star_greedy": alloc.lambda_star if alloc else None,
        "lambda_bisection": result.alloc_lambda_cross[0] if result.alloc_lambda_cross else None,
        "segments": seg_rows,
    }
    if not recommended:
        payload["downshift_ranking"] = result.ranking
        payload["downshift_move_log"] = alloc.move_log if alloc else []
    return payload


def write_all_artifacts(result: AnalysisResult) -> None:
    C.ensure_dirs()
    V.write_validation_report(result.validation_report)

    psycho_payload = {"format": "alab-psycho-v1", "segments": {}}
    for sid, psy in result.psycho.items():
        entry = next(e for e in result.manifest["segments"] if e["segment_id"] == sid)
        psycho_payload["segments"][sid] = {
            "condition": entry["condition"], "is_probe": bool(entry.get("is_probe")),
            **psy.curve_payload(),
            "complexity_index": round(psy.complexity_index, 6),
            "perceptual_entropy_bits": round(psy.perceptual_entropy_bits, 3),
        }
    with open(C.PSYCHO_PATH, "w", encoding="utf-8") as fh:
        json.dump(psycho_payload, fh, ensure_ascii=False, indent=2)

    with open(C.RD_TABLES_PATH, "w", encoding="utf-8") as fh:
        json.dump(rd_tables_to_json(result.units_const), fh, ensure_ascii=False)

    accounts = _accounts_payload(result, recommended=False)
    with open(C.ACCOUNTS_PATH, "w", encoding="utf-8") as fh:
        json.dump(accounts, fh, ensure_ascii=False, indent=2)
    accounts_rec = _accounts_payload(result, recommended=True)
    with open(C.ACCOUNTS_RECOMMENDED_PATH, "w", encoding="utf-8") as fh:
        json.dump(accounts_rec, fh, ensure_ascii=False, indent=2)

    quality_payload = {"format": "alab-quality-v1", "segments": {}}
    for entry in result.main_entries():
        rec = result.records[entry["segment_id"]]
        quality_payload["segments"][entry["segment_id"]] = {
            "condition": rec["condition"],
            "quality_floor": rec["quality_floor"],
            "quality_base": rec["quality_base"],
            "quality_smooth": rec["sensitive"]["quality_after"],
            "quality_recommended": rec["sensitive"]["codec_recommended"]["quality"],
            "below_floor_base": not rec["quality_base"]["passed"],
        }
    quality_payload["below_floor_segments"] = [
        sid for sid, rec in result.records.items() if not rec["quality_base"]["passed"]]
    with open(C.QUALITY_PATH, "w", encoding="utf-8") as fh:
        json.dump(quality_payload, fh, ensure_ascii=False, indent=2)

    sens_payload = {"format": "alab-sensitive-v1", "segments": {}}
    for entry in result.main_entries():
        sens_payload["segments"][entry["segment_id"]] = result.records[entry["segment_id"]]["sensitive"]
    with open(C.SENSITIVE_PATH, "w", encoding="utf-8") as fh:
        json.dump(sens_payload, fh, ensure_ascii=False, indent=2)

    with open(C.RECORDS_PATH, "w", encoding="utf-8") as fh:
        json.dump({"format": "alab-segment-records-v1", "budget_total_bits": result.budget,
                   "records": result.records}, fh, ensure_ascii=False, indent=2)

    from .view import write_view
    write_view(result.records, result.budget)
