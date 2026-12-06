"""拉格朗日率失真优化：逐 (段, 频带) RD 表 + 边际代价贪心分配。

离散 Lagrangian 表述：对每个频带在量化步长梯上选择 q，最小化
    J(q) = D_perc(q) + lambda * R(q)
其中 D_perc 是掩蔽加权的系数量化失真（映射到时域 LSB MSE 量纲），
R 是 Golomb-Rice 熵编码精确比特数。

预算执行采用确定性的“边际代价贪心”：从最细步长 q=1 开始，每一步把
``D_perc`` 增加 / 节省比特 比值最小的 (段,带) 降一档——这正是离散
Lagrangian 扫 λ 的路径：最先砍掉的是“单位比特失真收益最低”的单元。
每段有质量下限标定的步长上限 ``cap_q``；正常降档不得越过；若预算在
所有单元到达 cap 后仍不足，则进入紧急降档并记录越限段（交由质量诊断
归因 ``budget_insufficient``）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from . import config as C
from .entropy import choose_rice_param, signed_to_unsigned
from .sensitive import smooth_step_for_nominal


@dataclass
class RDUnit:
    seg_id: str
    band: int
    cap_q: int
    qs: List[int]
    rates: List[int]          # 该 q 下熵编码载荷比特（精确）
    dist_raw: List[float]     # 系数域量化误差 SSE
    dist_perc: List[float]    # 掩蔽加权、按样本归一的感知失真
    mode: str = "constant"

    def move_ratios(self) -> List[Tuple[int, int, int, float]]:
        """相邻梯档间的有效降档动作。

        返回 [(from_idx, to_idx, dR_saved, cost_per_bit)]，跳过不省比特的档。
        """
        moves = []
        for i in range(len(self.qs) - 1):
            d_r = self.rates[i] - self.rates[i + 1]
            if d_r <= 0:
                continue
            d_d = max(0.0, self.dist_perc[i + 1] - self.dist_perc[i])
            moves.append((i, i + 1, int(d_r), float(d_d / max(d_r, 1e-12))))
        return moves


@dataclass
class ChosenUnit:
    seg_id: str
    band: int
    q_index: int
    q: int
    rate_bits: int
    dist_perc: float
    dist_raw: float
    cap_q: int


@dataclass
class AllocationResult:
    budget_bits: int
    total_rate_bits: int
    choices: List[ChosenUnit]
    move_log: List[Dict[str, Any]] = field(default_factory=list)
    status: str = "ok"                 # ok | cap_violated | infeasible
    cap_crossings: List[Dict[str, Any]] = field(default_factory=list)
    lambda_star: Optional[float] = None
    lambda_bisect: Optional[float] = None
    slack_bits: int = 0

    def choices_by_segment(self) -> Dict[str, Dict[int, ChosenUnit]]:
        out: Dict[str, Dict[int, ChosenUnit]] = {}
        for ch in self.choices:
            out.setdefault(ch.seg_id, {})[ch.band] = ch
        return out


def _eval_band_quant(coeffs_band: np.ndarray, q_eff: np.ndarray | int
                      ) -> Tuple[int, float, np.ndarray]:
    """量化一个频带的系数块，返回 (rice_bits, error_sse, indices)。"""
    cb = coeffs_band.astype(np.int64)
    if np.ndim(q_eff) == 0:
        q = int(q_eff)
        indices = np.round(cb.astype(np.float64) / q).astype(np.int64)
        recon = indices * q
    else:
        q_block = np.asarray(q_eff, dtype=np.int64)[:, None]
        indices = np.round(cb.astype(np.float64) / q_block).astype(np.int64)
        recon = indices * q_block
    error_sse = float(np.sum((cb - recon) ** 2))
    u = signed_to_unsigned(indices.reshape(-1))
    _, bits = choose_rice_param(u)
    return int(bits), error_sse, indices


def build_rd_unit(seg_id: str, band: int, coeffs: np.ndarray,
                  bin_lo: int, bin_hi: int, mask_lsb: float,
                  n_samples: int, cap_q: int,
                  mode: str = "constant", g_k: Optional[np.ndarray] = None,
                  q_ladder: Tuple[int, ...] = C.Q_LADDER) -> RDUnit:
    """构建单个 (段,带) 的 RD 表。

    mode='constant'：全块使用同一名义步长（基线分配）。
    mode='smooth'：候选名义步长经敏感轮廓调度到各块（再分配规划用）。
    """
    cb = coeffs[:, bin_lo:bin_hi]
    weight = 1.0 / (float(mask_lsb) ** 2 + C.QUALITY_T0_LSB ** 2)
    qs: List[int] = []
    rates: List[int] = []
    dist_raw: List[float] = []
    dist_perc: List[float] = []
    for q in q_ladder:
        if mode == "smooth":
            if g_k is None:
                raise ValueError("smooth 模式需要 g_k 灵敏度轮廓")
            q_eff = smooth_step_for_nominal(int(q), g_k)
            bits, sse, _ = _eval_band_quant(cb, q_eff)
        else:
            bits, sse, _ = _eval_band_quant(cb, int(q))
        qs.append(int(q))
        rates.append(bits)
        dist_raw.append(sse)
        dist_perc.append(weight * sse / max(1, n_samples))
    return RDUnit(seg_id=seg_id, band=band, cap_q=int(cap_q), qs=qs,
                  rates=rates, dist_raw=dist_raw, dist_perc=dist_perc, mode=mode)


def build_all_rd_units(seg_id: str, coeffs: np.ndarray, layout,
                       mask_lsb_per_band: np.ndarray, n_samples: int,
                       cap_q: int, mode: str = "constant",
                       g_k: Optional[np.ndarray] = None
                       ) -> List[RDUnit]:
    units: List[RDUnit] = []
    for b, (lo, hi) in enumerate(layout.mdct_bin_ranges):
        units.append(build_rd_unit(
            seg_id, b, coeffs, lo, hi,
            float(mask_lsb_per_band[b]), n_samples, cap_q,
            mode=mode, g_k=g_k,
        ))
    return units


def greedy_allocate(units: List[RDUnit], budget_bits: int,
                    respect_cap: bool = True) -> AllocationResult:
    """边际代价贪心分配，保证总比特 <= budget_bits（除非梯尽仍不足）。"""
    # 每个单元的当前档指针与可用动作
    state_idx = [0 for _ in units]
    move_lists = [u.move_ratios() for u in units]
    move_ptr = [0 for _ in units]
    total_rate = sum(u.rates[0] for u in units)  # 全部 q=1（最细）

    move_log: List[Dict[str, Any]] = []
    cap_crossings: List[Dict[str, Any]] = []
    status = "ok"
    seg_order = {u.seg_id: i for i, u in enumerate(units)}  # 稳定 tie-break

    def next_move(u: RDUnit, ptr: int):
        if ptr >= len(move_lists[units.index(u)]):
            return None
        return move_lists[units.index(u)][ptr]

    # 用索引映射避免 units.index
    while total_rate > budget_bits:
        best = None  # (ratio, seg_order, band, ui, move_tuple)
        for ui, u in enumerate(units):
            ptr = move_ptr[ui]
            if ptr >= len(move_lists[ui]):
                continue
            i_from, i_to, d_r, ratio = move_lists[ui][ptr]
            q_to = u.qs[i_to]
            if respect_cap and q_to > u.cap_q:
                continue
            key = (ratio, seg_order.get(u.seg_id, 0), u.band, ui, ptr)
            if best is None or key < best[0]:
                best = (key, ui, i_from, i_to, d_r, ratio, q_to)
        if best is None:
            # 正常 cap 内无动作：若允许紧急越 cap，放开 cap 再找
            if respect_cap:
                respect_cap = False
                status = "cap_violated"
                continue
            status = "infeasible"
            break
        _, ui, i_from, i_to, d_r, ratio, q_to = best
        u = units[ui]
        old_q = u.qs[state_idx[ui]]
        state_idx[ui] = i_to
        move_ptr[ui] += 1
        total_rate -= d_r
        move_log.append({
            "order": len(move_log) + 1,
            "segment_id": u.seg_id,
            "band": u.band,
            "q_from": int(old_q),
            "q_to": int(q_to),
            "bits_saved": int(d_r),
            "distortion_cost_per_bit": round(float(ratio), 12),
            "within_cap": bool(q_to <= u.cap_q),
        })
        if q_to > u.cap_q:
            cap_crossings.append({
                "segment_id": u.seg_id, "band": u.band,
                "q": int(q_to), "cap_q": int(u.cap_q),
            })
        if total_rate <= budget_bits:
            break

    choices: List[ChosenUnit] = []
    for ui, u in enumerate(units):
        i = state_idx[ui]
        choices.append(ChosenUnit(
            seg_id=u.seg_id, band=u.band, q_index=i, q=u.qs[i],
            rate_bits=int(u.rates[i]), dist_perc=float(u.dist_perc[i]),
            dist_raw=float(u.dist_raw[i]), cap_q=int(u.cap_q),
        ))
    total_chosen = sum(ch.rate_bits for ch in choices)
    lambda_star = move_log[-1]["distortion_cost_per_bit"] if move_log else None
    result = AllocationResult(
        budget_bits=int(budget_bits),
        total_rate_bits=int(total_chosen),
        choices=choices,
        move_log=move_log,
        status=status if total_chosen <= budget_bits else "infeasible",
        cap_crossings=cap_crossings,
        lambda_star=lambda_star,
        slack_bits=int(budget_bits - total_chosen),
    )
    return result


def lagrangian_bisect(units: List[RDUnit], budget_bits: int,
                        respect_cap: bool = True,
                        iterations: int = 48) -> Tuple[Optional[float], int, List[ChosenUnit]]:
    """λ 二分交叉核对：每单元独立最小化 D_perc + λR，找满足预算的 λ。"""

    def choose_for_lambda(lam: float) -> List[ChosenUnit]:
        out = []
        for u in units:
            best_i = 0
            best_j = float(u.dist_perc[0] + lam * u.rates[0])
            for i in range(1, len(u.qs)):
                if respect_cap and u.qs[i] > u.cap_q:
                    break  # q 递增，后续都越 cap
                j = u.dist_perc[i] + lam * u.rates[i]
                if j < best_j:
                    best_j = j
                    best_i = i
            out.append(ChosenUnit(
                seg_id=u.seg_id, band=u.band, q_index=best_i, q=u.qs[best_i],
                rate_bits=int(u.rates[best_i]), dist_perc=float(u.dist_perc[best_i]),
                dist_raw=float(u.dist_raw[best_i]), cap_q=int(u.cap_q),
            ))
        return out

    lam_lo, lam_hi = 0.0, 1.0
    # 扩大上界直到 λ 解的总率 <= 预算
    for _ in range(40):
        chosen = choose_for_lambda(lam_hi)
        if sum(c.rate_bits for c in chosen) <= budget_bits:
            break
        lam_hi *= 10.0
    else:
        return None, -1, []
    for _ in range(iterations):
        lam_mid = 0.5 * (lam_lo + lam_hi)
        chosen = choose_for_lambda(lam_mid)
        total = sum(c.rate_bits for c in chosen)
        if total > budget_bits:
            lam_lo = lam_mid  # λ 太小 -> 码率太高
        else:
            lam_hi = lam_mid
    chosen = choose_for_lambda(lam_hi)
    return float(lam_hi), int(sum(c.rate_bits for c in chosen)), chosen


def segment_downshift_ranking(alloc: AllocationResult,
                              units: List[RDUnit]) -> List[Dict[str, Any]]:
    """对当前分配做“再降一档”的段级排序：单位比特失真收益最低者在前。

    收益用该段下一个可用降档动作的 ``ΔD/ΔR`` 表示（越小越应先砍）。
    """
    unit_map = {(u.seg_id, u.band): u for u in units}
    chosen_map = alloc.choices_by_segment()
    per_seg: Dict[str, List[Tuple[float, int, int]]] = {}
    for ch in alloc.choices:
        u = unit_map[(ch.seg_id, ch.band)]
        # 当前档之后的第一个有效动作
        for (i_from, i_to, d_r, ratio) in u.move_ratios():
            if i_from == ch.q_index:
                if ch.q <= u.cap_q and u.qs[i_to] > u.cap_q:
                    break
                per_seg.setdefault(ch.seg_id, []).append((ratio, ch.band, d_r))
                break
    ranking = []
    for seg_id, moves in per_seg.items():
        moves.sort()
        ratio, band, d_r = moves[0]
        ranking.append({
            "segment_id": seg_id,
            "next_cut_cost_per_bit": round(float(ratio), 12),
            "next_cut_band": int(band),
            "next_cut_bits_saved": int(d_r),
            "cut_priority": len(ranking) + 1,
        })
    ranking.sort(key=lambda r: (r["next_cut_cost_per_bit"], r["segment_id"]))
    for i, row in enumerate(ranking):
        row["cut_priority"] = i + 1
    return ranking


def rd_tables_to_json(units_by_seg: Dict[str, List[RDUnit]]) -> Dict[str, Any]:
    payload: Dict[str, Any] = {"format": "alab-rd-tables-v1", "segments": {}}
    for seg_id, units in units_by_seg.items():
        payload["segments"][seg_id] = {
            "cap_q": int(units[0].cap_q) if units else 0,
            "mode": units[0].mode if units else "constant",
            "units": [
                {
                    "band": u.band,
                    "q": list(u.qs),
                    "rate_bits": list(u.rates),
                    "dist_raw": [round(float(x), 6) for x in u.dist_raw],
                    "dist_perc": [round(float(x), 12) for x in u.dist_perc],
                }
                for u in units
            ],
        }
    return payload


def find_q_index(unit: RDUnit, q: int) -> int:
    """在梯档中找到与给定步长相等的档序号（找不到则取最近的较粗档）。"""
    if q in unit.qs:
        return unit.qs.index(q)
    for i, qq in enumerate(unit.qs):
        if qq >= q:
            return i
    return len(unit.qs) - 1


def targeted_local_plan(units: List[RDUnit], base_q_by_band: Dict[int, int],
                        segment_bit_budget: int) -> Dict[str, Any]:
    """段内定向再分配：从基线名义步长出发，仅为平滑量化的增码腾出预算。

    起点是基线 RDO 选定的每带 q（此时 smooth RD 总率 = 平滑调度实际码率，
    比基线高一个敏感增码量）。每一步在“下一档降档”动作中选择
    ``ΔD_perc/ΔR`` 最小（单位比特失真收益最低）的频带，直到 smooth 总率
    <= 该段基线码率份额；降档不得越过 ``cap_q``。

    返回 q_plan（按 band）、定向移动日志、最终总率与状态。
    """
    unit_by_band = {u.band: u for u in units}
    state_i: Dict[int, int] = {}
    total = 0
    for b, u in unit_by_band.items():
        i = find_q_index(u, int(base_q_by_band[b]))
        state_i[b] = i
        total += int(u.rates[i])

    moves: List[Dict[str, Any]] = []
    status = "ok"
    while total > segment_bit_budget:
        best = None  # (ratio, band, move)
        for b, u in unit_by_band.items():
            i = state_i[b]
            if i + 1 >= len(u.qs):
                continue
            q_to = u.qs[i + 1]
            if q_to > u.cap_q:
                continue
            d_r = u.rates[i] - u.rates[i + 1]
            if d_r <= 0:
                continue
            d_d = max(0.0, u.dist_perc[i + 1] - u.dist_perc[i])
            ratio = d_d / max(d_r, 1e-12)
            key = (ratio, b)
            if best is None or key < best[0]:
                best = (key, b, i, i + 1, int(d_r), float(ratio), int(u.qs[i]), q_to)
        if best is None:
            status = "shortfall"
            break
        _, b, i_from, i_to, d_r, ratio, q_from, q_to = best
        u = unit_by_band[b]
        state_i[b] = i_to
        total -= d_r
        moves.append({
            "segment_id": u.seg_id,
            "band": b,
            "q_from": q_from,
            "q_to": q_to,
            "bits_saved": d_r,
            "distortion_cost_per_bit": round(ratio, 12),
            "within_cap": bool(q_to <= u.cap_q),
            "order": len(moves) + 1,
        })

    q_plan = {b: unit_by_band[b].qs[state_i[b]] for b in unit_by_band}
    return {
        "q_plan": q_plan,
        "q_index": state_i,
        "moves": moves,
        "total_augmented_bits": int(total),
        "segment_bit_budget": int(segment_bit_budget),
        "status": status,
        "shortfall_bits": int(max(0, total - segment_bit_budget)),
    }
