"""归属判决、过渡形态识别、异常晶圆判定与工序归因。"""
from __future__ import annotations

from collections import Counter, defaultdict

import numpy as np

from .config import Config
from .gmm import GaussianMixture


def assign_wafers(model: GaussianMixture, z: np.ndarray,
                  wafer_ids: list[str], cfg: Config) -> list[dict]:
    tol = float(cfg.get("gmm", "posterior_sum_tol"))
    gap_threshold = float(cfg.get("attribution", "transition_gap"))
    rel_quantile = float(cfg.get("attribution",
                                 "transition_relative_quantile", default=0.05))
    proba = model.predict_proba(z)
    all_gaps = np.sort(proba.max(axis=1) - np.sort(proba, axis=1)[:, -2])
    # 相对判据：取批次内最小的 transition_relative_quantile 比例差距作为动态阈值。
    # 双判据取“或”：满足绝对阈值，或落入批次内相对低分位即标记为过渡形态。
    q_index = max(0, int(np.ceil(rel_quantile * len(all_gaps))) - 1)
    relative_threshold = float(all_gaps[q_index])
    results = []
    for i, wafer_id in enumerate(wafer_ids):
        posterior = proba[i]
        posterior_sum = float(posterior.sum())
        if abs(posterior_sum - 1.0) > tol:
            raise ValueError(f"{wafer_id} 后验和 {posterior_sum} 超出浮点容差")
        order = np.argsort(posterior)[::-1]
        top1, top2 = int(order[0]), int(order[1])
        gap = float(posterior[top1] - posterior[top2])
        by_absolute = gap < gap_threshold
        by_relative = gap <= relative_threshold
        is_transition = bool(by_absolute or by_relative)
        if by_absolute:
            triggered = "absolute"
        elif by_relative:
            triggered = "relative_quantile"
        else:
            triggered = None
        results.append({
            "wafer_id": wafer_id,
            "component": top1,
            "second_component": top2,
            "posterior": [float(p) for p in posterior],
            "posterior_sum": posterior_sum,
            "posterior_gap": gap,
            "is_transition": is_transition,
            "transition_trigger": triggered if is_transition else None,
            "absolute_gap_threshold": gap_threshold,
            "relative_gap_threshold": relative_threshold,
            "transition_rule": (
                f"后验差距 {gap:.4f} 触发 {triggered} 判据"
                f"（绝对阈值 {gap_threshold:.4f} / 相对分位阈值 {relative_threshold:.4f}）"
                if is_transition
                else f"后验差距 {gap:.4f} 同时高于绝对阈值 {gap_threshold:.4f} "
                     f"与相对分位阈值 {relative_threshold:.4f}"
            ),
        })
    return results


def identify_anomalies(assignments: list[dict], model: GaussianMixture,
                       cfg: Config) -> list[dict]:
    dominant_component = int(np.argmax(model.weights))
    dominant_weight = float(model.weights[dominant_component])
    minor_threshold = float(cfg.get("attribution",
                                    "minor_component_weight", default=0.20))
    weight_floor = float(cfg.get("attribution",
                                 "dominant_weight_floor", default=0.30))
    anomalies = []
    for row in assignments:
        reasons = []
        component_weight = float(model.weights[row["component"]])
        is_minor = component_weight < minor_threshold
        if is_minor:
            reasons.append(
                f"偏离主成分 {dominant_label(dominant_component)}"
                f"（权重 {dominant_weight:.3f}，主导门槛 {weight_floor:.3f}），"
                f"归属小权重成分 {row['component']}（权重 {component_weight:.3f} "
                f"< 次要成分阈值 {minor_threshold:.3f}）"
            )
        if row["is_transition"]:
            reasons.append(f"过渡形态：{row['transition_rule']}")
        if reasons:
            anomalies.append({
                "wafer_id": row["wafer_id"],
                "component": row["component"],
                "component_weight": component_weight,
                "posterior_gap": row["posterior_gap"],
                "is_transition": row["is_transition"],
                "reasons": reasons,
            })
    return anomalies


def dominant_label(component: int) -> str:
    return f"成分#{component}"


def summarize_processes(wafers, assignments: list[dict],
                        anomalies: list[dict], cfg: Config) -> dict:
    pattern_steps = cfg.get("generation", "process", "pattern_steps") or {}
    min_share = float(cfg.get("attribution", "min_process_share"))
    min_count = int(cfg.get("attribution", "min_anomaly_count"))

    assignment_by_id = {row["wafer_id"]: row for row in assignments}
    anomaly_ids = {row["wafer_id"] for row in anomalies}

    # 工序 -> 成分计数（全部晶圆）与异常晶圆集合。
    step_component_counts: dict[str, Counter] = defaultdict(Counter)
    step_total: Counter = Counter()
    step_anomalies: dict[str, list[str]] = defaultdict(list)
    # 成分 -> 工序计数，用于模式-工序关联。
    component_step_counts: dict[int, Counter] = defaultdict(Counter)

    for wafer in wafers:
        row = assignment_by_id[wafer.wafer_id]
        component = row["component"]
        for step in wafer.process_steps:
            step_total[step] += 1
            step_component_counts[step][component] += 1
            component_step_counts[component][step] += 1
            if wafer.wafer_id in anomaly_ids:
                step_anomalies[step].append(wafer.wafer_id)

    all_steps = list(cfg.get("generation", "process", "steps"))
    process_table = []
    for step in all_steps:
        total = step_total.get(step, 0)
        comp_counts = dict(step_component_counts.get(step, {}))
        process_table.append({
            "process_step": step,
            "n_wafers": total,
            "component_counts": comp_counts,
            "anomaly_wafers": sorted(set(step_anomalies.get(step, []))),
            "n_anomalies": len(set(step_anomalies.get(step, []))),
        })

    # 异常晶圆在各工序上的集中度。
    anomaly_step_counter: Counter = Counter()
    wafer_step_map = {w.wafer_id: list(w.process_steps) for w in wafers}
    for wafer_id in anomaly_ids:
        anomaly_step_counter.update(wafer_step_map[wafer_id])
    total_anomalies = len(anomaly_ids)
    suggestions = []
    if total_anomalies >= min_count:
        for step, count in anomaly_step_counter.most_common():
            share = count / total_anomalies
            if share >= min_share:
                kind = "single_process_concentrated"
            else:
                kind = "multi_process_mixed"
            # 该工序最常出现的成分，结合配置中的模式-工序假设给出建议。
            mode_component = step_component_counts[step].most_common(1)
            suggestions.append({
                "process_step": step,
                "anomaly_count": int(count),
                "anomaly_share": float(share),
                "attribution_type": kind,
                "dominant_component_on_step": (
                    mode_component[0][0] if mode_component else None
                ),
                "configured_pattern_step": [
                    pattern for pattern, steps in pattern_steps.items()
                    if steps and step in steps
                ],
                "advice": (
                    f"异常在工序 {step} 占比 {share:.0%}，"
                    + ("呈单工序集中，优先排查该工序工艺窗口。"
                       if kind == "single_process_concentrated"
                       else "呈多工序混合，需跨工序联合排查叠加影响。")
                ),
            })

    component_step_summary = {
        str(component): dict(counter)
        for component, counter in sorted(component_step_counts.items())
    }
    return {
        "batch_id": wafers[0].batch_id,
        "n_wafers": len(wafers),
        "n_anomalies": total_anomalies,
        "dominant_component": int(np.argmax(
            [sum(counter.get(c, 0) for counter in step_component_counts.values())
             for c in sorted({a["component"] for a in assignments})]
        )) if assignments else None,
        "process_table": process_table,
        "component_step_summary": component_step_summary,
        "attribution_suggestions": suggestions,
    }
