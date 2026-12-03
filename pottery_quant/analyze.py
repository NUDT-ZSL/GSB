"""误差汇总、排序错位清单与归因判定。

归因方法（可由验收脚本独立复算）：
1. 由 FP 与量化排序枚举所有**逆序对**：FP 中排在前的类型 (a,b) 在量化排序中
   次序被反转；每个逆序对就是一项可定位的“错位”。
2. 对每个逆序对计算 FP/量化/去截断反事实/逐块反事实的得分差（margin）。
3. 按严格因果恢复规则给逆序对打标签，优先级：
   - ``saturation``：错位涉及的器物行或相关器型列存在饱和事件，且“去掉截断”
     的反事实得分恢复 FP 次序；
   - ``merge_loss``：当前为合并粒度，且逐块缩放反事实恢复 FP 次序；
   - ``close_scores``：FP 领先对分差 <= ``close_score_gap``，两器型本就接近；
   - ``quant_rounding``：其余残余整数舍入。
4. 器物级标签取其“最高 stakes 逆序对”（FP 名次最靠前的反转对）的标签，
   全部逆序对证据随记录输出。
"""

from __future__ import annotations
from typing import Any

import numpy as np

from .engine import rank_positions

LABEL_SATURATION = "saturation"
LABEL_MERGE_LOSS = "merge_loss"
LABEL_CLOSE = "close_scores"
LABEL_ROUNDING = "quant_rounding"

RULE_DESCRIPTION = (
    "枚举 FP/量化排序逆序对；对每对用反事实 margin 做严格恢复判定："
    "饱和事件触及且去截断反事实恢复 FP 次序 -> saturation；"
    "合并粒度且逐块反事实恢复 -> merge_loss；"
    "FP 对分差 <= close_score_gap -> close_scores；否则 quant_rounding。"
    "器物标签取 FP 名次最靠前的逆序对标签。"
)


def error_report(Sq: np.ndarray, Sfp: np.ndarray, tolerance: float,
                 artifact_ids: list[str], type_ids: list[str]) -> dict[str, Any]:
    diff = Sq - Sfp
    absdiff = np.abs(diff)
    m, n = Sq.shape
    per_artifact: list[dict[str, Any]] = []
    over_elements: list[dict[str, Any]] = []
    for i in range(m):
        row = absdiff[i]
        over_js = np.where(row > tolerance)[0]
        per_artifact.append({
            "artifact_index": i,
            "artifact_id": artifact_ids[i],
            "max_abs_err": float(row.max()),
            "mean_abs_err": float(row.mean()),
            "n_over_tol": int(len(over_js)),
            "over_tol_type_ids": [type_ids[int(j)] for j in over_js],
        })
        for j in over_js:
            over_elements.append({
                "artifact_index": i,
                "artifact_id": artifact_ids[i],
                "type_index": int(j),
                "type_id": type_ids[int(j)],
                "fp32_score": float(Sfp[i, j]),
                "quant_score": float(Sq[i, j]),
                "signed_error": float(diff[i, j]),
                "abs_error": float(absdiff[i, j]),
            })
    worst = max(per_artifact, key=lambda r: r["max_abs_err"])
    return {
        "tolerance": float(tolerance),
        "n_score_elements": int(m * n),
        "global_max_abs_err": float(absdiff.max()),
        "global_mean_abs_err": float(absdiff.mean()),
        "global_rmse": float(np.sqrt(np.mean(diff ** 2))),
        "worst_artifact": worst,
        "n_over_tol_elements": len(over_elements),
        "n_artifacts_over_tol": int(sum(1 for r in per_artifact if r["n_over_tol"] > 0)),
        "per_artifact": per_artifact,
        "over_tol_elements": over_elements,
    }


def ranking_comparison(order_fp: np.ndarray, order_q: np.ndarray,
                       Sfp: np.ndarray, Sq: np.ndarray,
                       artifact_ids: list[str], type_ids: list[str]) -> dict[str, Any]:
    pos_fp = rank_positions(order_fp)
    pos_q = rank_positions(order_q)
    m, n = order_fp.shape
    artifacts: list[dict[str, Any]] = []
    top1_mismatch: list[int] = []
    rank_movements = []
    for i in range(m):
        items = []
        for j in range(n):
            pf, pq = int(pos_fp[i, j]), int(pos_q[i, j])
            if pf != pq:
                items.append({
                    "type_index": j,
                    "type_id": type_ids[j],
                    "fp_rank_1based": pf + 1,
                    "quant_rank_1based": pq + 1,
                    "rank_shift_quant_minus_fp": pq - pf,
                    "fp32_score": float(Sfp[i, j]),
                    "quant_score": float(Sq[i, j]),
                })
        items.sort(key=lambda r: (-abs(r["rank_shift_quant_minus_fp"]),
                                  r["fp_rank_1based"]))
        rank_movements.extend(abs(int(pos_q[i, j]) - int(pos_fp[i, j])) for j in range(n))
        top1_ok = bool(order_fp[i, 0] == order_q[i, 0])
        if not top1_ok:
            top1_mismatch.append(i)
        artifacts.append({
            "artifact_index": i,
            "artifact_id": artifact_ids[i],
            "top1_match": top1_ok,
            "fp_top1_type": type_ids[int(order_fp[i, 0])],
            "quant_top1_type": type_ids[int(order_q[i, 0])],
            "fp_ranking": [type_ids[int(j)] for j in order_fp[i]],
            "quant_ranking": [type_ids[int(j)] for j in order_q[i]],
            "displacement_items": items,
            "n_rank_changed_types": len(items),
        })
    return {
        "n_artifacts": m,
        "top1_agreement": float(sum(1 for a in artifacts if a["top1_match"]) / m),
        "top1_match_count": m - len(top1_mismatch),
        "top1_mismatch_artifacts": top1_mismatch,
        "artifacts_with_rank_change": [a["artifact_index"] for a in artifacts
                                       if a["n_rank_changed_types"] > 0],
        "rank_position_mae": float(np.mean(rank_movements)),
        "artifacts": artifacts,
    }


def find_inversion_pairs(order_fp: np.ndarray, order_q: np.ndarray) -> dict[int, list[dict[str, int]]]:
    """枚举每件器物 FP/量化排序之间的全部逆序对。

    返回 {artifact_index: [{"a": fp 在前类型, "b": FP 在后但量化反超类型,
    "fp_rank_a", "fp_rank_b", "q_rank_a", "q_rank_b"}, ...]}，
    按 FP 名次 (fp_rank_a, fp_rank_b) 排序。
    """
    pos_q = rank_positions(order_q)
    out: dict[int, list[dict[str, int]]] = {}
    m = order_fp.shape[0]
    for i in range(m):
        fp_seq = [int(j) for j in order_fp[i]]
        pairs: list[dict[str, int]] = []
        for p in range(len(fp_seq)):
            a = fp_seq[p]
            for q in range(p + 1, len(fp_seq)):
                b = fp_seq[q]
                if int(pos_q[i, b]) < int(pos_q[i, a]):
                    pairs.append({
                        "a": a, "b": b,
                        "fp_rank_a": p, "fp_rank_b": q,
                        "q_rank_a": int(pos_q[i, a]),
                        "q_rank_b": int(pos_q[i, b]),
                    })
        pairs.sort(key=lambda x: (x["fp_rank_a"], x["fp_rank_b"]))
        out[i] = pairs
    return out


def _margin(S: np.ndarray | None, i: int, a: int, b: int, fallback: float) -> float:
    if S is None:
        return fallback
    return float(S[i, a] - S[i, b])


def classify_inversion(
    *,
    artifact_index: int,
    pair: dict[str, int],
    Sfp: np.ndarray,
    Sq: np.ndarray,
    S_nosat: np.ndarray | None,
    S_block: np.ndarray | None,
    events: list[dict[str, Any]],
    granularity: str,
    cfg: dict[str, Any],
) -> dict[str, Any]:
    """判定单个逆序对的错位原因（严格反事实恢复）。"""
    a, b = pair["a"], pair["b"]
    close_gap = float(cfg["close_score_gap"])
    m_fp = float(Sfp[artifact_index, a] - Sfp[artifact_index, b])
    m_q = float(Sq[artifact_index, a] - Sq[artifact_index, b])
    m_nosat = _margin(S_nosat, artifact_index, a, b, m_q)
    m_block = _margin(S_block, artifact_index, a, b, m_q)

    sat_x = [e for e in events if e["tensor"] == "X"
             and e["position"].get("artifact_index") == artifact_index]
    sat_w_pair = [e for e in events if e["tensor"] == "W"
                  and e["position"].get("type_index") in (a, b)]
    sat_touch = bool(sat_x or sat_w_pair)
    sat_pair_effect = abs(m_q - m_nosat)
    merge_pair_effect = abs(m_q - m_block)
    is_merged = granularity in ("merged_adjacent", "global")

    quant_inverted = m_q <= 1e-12
    nosat_restores = m_nosat > 1e-12
    block_restores = m_block > 1e-12

    label = LABEL_ROUNDING
    reason = ""
    if sat_touch and quant_inverted and nosat_restores and sat_pair_effect > 1e-9:
        label = LABEL_SATURATION
        reason = (f"逆序对 T{a + 1:02d}>T{b + 1:02d}（FP 名次 "
                  f"{pair['fp_rank_a'] + 1}/{pair['fp_rank_b'] + 1}）："
                  f"该器物行饱和 {len(sat_x)} 处、相关器型列饱和 {len(sat_w_pair)} 处；"
                  f"量化 margin {m_q:+.4f} 已反转，去截断反事实 margin {m_nosat:+.4f} 恢复 FP "
                  f"margin {m_fp:+.4f}，截断对边影响 {sat_pair_effect:.4f}。")
    elif is_merged and quant_inverted and block_restores and merge_pair_effect > 1e-9:
        label = LABEL_MERGE_LOSS
        reason = (f"逆序对 T{a + 1:02d}>T{b + 1:02d}：粒度 {granularity} 合并相邻块共享缩放，"
                  f"量化 margin {m_q:+.4f} 反转；逐块缩放反事实 margin {m_block:+.4f} 恢复 FP "
                  f"margin {m_fp:+.4f}，合并对边影响 {merge_pair_effect:.4f}。")
    elif m_fp <= close_gap:
        label = LABEL_CLOSE
        reason = (f"逆序对 T{a + 1:02d}>T{b + 1:02d}：FP 分差仅 {m_fp:.4f} "
                  f"<= close_score_gap={close_gap:.4f}，两器型本就接近，"
                  f"整数舍入使量化 margin 变为 {m_q:+.4f}。")
    else:
        reason = (f"逆序对 T{a + 1:02d}>T{b + 1:02d}：FP 分差 {m_fp:.4f} 大于 "
                  f"close_gap={close_gap:.4f}，且无饱和/合并反事实恢复证据，"
                  f"归为残余整数舍入（量化 margin {m_q:+.4f}）。")

    return {
        "pair": {"a_type_index": a, "b_type_index": b,
                 "a_type_id": f"T{a + 1:02d}", "b_type_id": f"T{b + 1:02d}",
                 "fp_rank_a": pair["fp_rank_a"] + 1, "fp_rank_b": pair["fp_rank_b"] + 1,
                 "quant_rank_a": pair["q_rank_a"] + 1,
                 "quant_rank_b": pair["q_rank_b"] + 1},
        "margins": {"fp32": m_fp, "quant": m_q,
                    "nosat_counterfactual": m_nosat,
                    "per_block_counterfactual": m_block},
        "evidence": {
            "sat_events_on_artifact_row": len(sat_x),
            "sat_events_on_pair_weight_columns": len(sat_w_pair),
            "sat_touch": sat_touch,
            "sat_pair_effect": sat_pair_effect,
            "merge_pair_effect": merge_pair_effect,
            "nosat_restores_fp_order": bool(nosat_restores),
            "per_block_restores_fp_order": bool(block_restores),
            "fp_pair_gap": m_fp,
            "close_score_gap": close_gap,
            "granularity": granularity,
        },
        "label": label,
        "reason": reason,
    }


def attribute_with_orders(
    *,
    order_fp: np.ndarray,
    order_q: np.ndarray,
    ranking_cmp: dict[str, Any],
    Sfp: np.ndarray,
    Sq: np.ndarray,
    events: list[dict[str, Any]],
    granularity: str,
    cfg: dict[str, Any],
    S_nosat: np.ndarray | None = None,
    S_block: np.ndarray | None = None,
    S_channel: np.ndarray | None = None,
    scope_artifact_indices: list[int] | None = None,
) -> dict[str, Any]:
    """枚举逆序对并逐条归因；器物标签取最高 stakes 逆序对。"""
    cmp_by_artifact = {a["artifact_index"]: a for a in ranking_cmp["artifacts"]}
    inversions = find_inversion_pairs(order_fp, order_q)

    if scope_artifact_indices is None:
        scope = sorted(i for i, pairs in inversions.items() if pairs)
    else:
        scope = sorted(i for i in scope_artifact_indices
                       if inversions.get(i))

    records: list[dict[str, Any]] = []
    pair_label_counts: dict[str, int] = {}
    for i in scope:
        pair_verdicts = [
            classify_inversion(
                artifact_index=i, pair=pair, Sfp=Sfp, Sq=Sq,
                S_nosat=S_nosat, S_block=S_block, events=events,
                granularity=granularity, cfg=cfg)
            for pair in inversions[i]
        ]
        for v in pair_verdicts:
            pair_label_counts[v["label"]] = pair_label_counts.get(v["label"], 0) + 1
        primary = pair_verdicts[0]  # 已按 FP 名次排序，首个即最高 stakes
        cmp_rec = cmp_by_artifact[i]
        records.append({
            "artifact_index": i,
            "artifact_id": cmp_rec["artifact_id"],
            "fp_top1_type": cmp_rec["fp_top1_type"],
            "quant_top1_type": cmp_rec["quant_top1_type"],
            "top1_match": cmp_rec["top1_match"],
            "n_inversion_pairs": len(pair_verdicts),
            "displacement_items": cmp_rec["displacement_items"],
            "primary_cause": primary["label"],
            "attribution": primary,
            "inversion_pairs": pair_verdicts,
        })

    artifact_label_counts: dict[str, int] = {}
    for rec in records:
        artifact_label_counts[rec["primary_cause"]] = \
            artifact_label_counts.get(rec["primary_cause"], 0) + 1
    return {
        "rule": RULE_DESCRIPTION,
        "granularity": granularity,
        "close_score_gap": float(cfg["close_score_gap"]),
        "scope": ("指定器物集合中存在逆序对的器物" if scope_artifact_indices is not None
                  else "全部存在排序逆序对的器物"),
        "n_attributed": len(records),
        "artifact_label_counts": artifact_label_counts,
        "pair_label_counts": pair_label_counts,
        "records": records,
        "counterfactuals_used": {
            "nosat": S_nosat is not None,
            "per_block": S_block is not None,
            "per_channel": S_channel is not None,
        },
    }
