"""端到端流水线编排与汇总报告。"""
from __future__ import annotations

from collections import Counter

import numpy as np

from . import archive as archive_mod
from . import features as features_mod
from . import reference as reference_mod
from .attribution import assign_wafers, identify_anomalies, summarize_processes
from .config import Config
from .features import build_feature_matrix
from .gmm import select_components
from .generator import generate_batch
from .scaling import Standardizer


def hidden_label_agreement(wafers, assignments: list[dict]) -> dict:
    """用隐藏模式标签核对聚类结果（过渡晶圆不参与纯模式一致性）。"""
    pure = [(w.hidden_pattern, row["component"])
            for w, row in zip(wafers, assignments)
            if w.hidden_pattern != "TRANSITION"]
    pattern_to_components: dict[str, Counter] = {}
    for hidden, component in pure:
        pattern_to_components.setdefault(hidden, Counter())[component] += 1
    mapping = {
        pattern: counter.most_common(1)[0][0]
        for pattern, counter in pattern_to_components.items()
    }
    correct = sum(
        1 for hidden, component in pure if mapping.get(hidden) == component
    )
    return {
        "n_pure_wafers": len(pure),
        "n_agreement": correct,
        "agreement_rate": (correct / len(pure)) if pure else None,
        "pattern_to_dominant_component": mapping,
        "n_transition_wafers": sum(
            1 for w in wafers if w.hidden_pattern == "TRANSITION"),
    }


def transition_detection_report(wafers, assignments: list[dict]) -> dict:
    """用隐藏过渡标签核对过渡判据的查准/查全（数据驱动判据的诚实评估）。"""
    hidden_transition = {
        w.wafer_id for w in wafers if w.hidden_pattern == "TRANSITION"
    }
    flagged = {
        row["wafer_id"] for row in assignments if row["is_transition"]
    }
    true_positive = len(flagged & hidden_transition)
    false_positive = len(flagged - hidden_transition)
    false_negative = len(hidden_transition - flagged)
    precision = true_positive / len(flagged) if flagged else None
    recall = (true_positive / len(hidden_transition)
              if hidden_transition else None)
    return {
        "n_hidden_transition": len(hidden_transition),
        "n_flagged_transition": len(flagged),
        "true_positive": true_positive,
        "false_positive": false_positive,
        "false_negative": false_negative,
        "precision": precision,
        "recall": recall,
        "note": (
            "强可分特征下后验天然偏硬，过渡判据采用绝对阈值 OR 批次内相对"
            "低分位；该报告用于核对相对判据与隐藏过渡标签的重合程度。"
        ),
    }


def run_pipeline(cfg: Config) -> dict:
    master_seed = int(cfg.get("master_seed"))
    wafers = generate_batch(cfg)
    feature_matrix, feature_names, bases = build_feature_matrix(cfg, wafers)
    standardizer = Standardizer.fit(cfg, feature_matrix)
    scaled = standardizer.transform(feature_matrix)

    selection = select_components(scaled, cfg, master_seed, criterion="bic")
    model = selection.models[selection.selected_k]
    wafer_ids = [w.wafer_id for w in wafers]
    assignments = assign_wafers(model, scaled, wafer_ids, cfg)
    anomalies = identify_anomalies(assignments, model, cfg)
    process_summary = summarize_processes(wafers, assignments, anomalies, cfg)
    agreement = hidden_label_agreement(wafers, assignments)
    transition_report = transition_detection_report(wafers, assignments)

    # 独立参考实现：选 K 复核 + 逐片参数/后验复核。
    ref_selection = reference_mod.reference_select_k(scaled, cfg, master_seed)
    cross_check = reference_mod.cross_check(
        model, scaled, wafer_ids, cfg, master_seed)

    # 人工构造单一模式与过渡模式晶圆，双实现后验复核。
    # 自动选择等密边界上后验最接近的成分对，确保过渡样本处于真实决策边界。
    pair = reference_mod.softest_boundary_pair(model)
    synthetic = reference_mod.make_synthetic_wafers(
        {f"component{pair[0]}": model.means[pair[0]],
         f"component{pair[1]}": model.means[pair[1]]},
        (f"component{pair[0]}", f"component{pair[1]}"),
        cfg, master_seed,
        covariances={
            f"component{pair[0]}": model.covariances[pair[0]],
            f"component{pair[1]}": model.covariances[pair[1]],
        },
    )
    main_syn = model.predict_proba(synthetic["x"])
    ref_syn = cross_check["ref_model"].predict_proba(synthetic["x"])
    sorted_proba = np.sort(main_syn, axis=1)
    synthetic_gap = sorted_proba[:, -1] - sorted_proba[:, -2]
    absolute_threshold = float(cfg.get("attribution", "transition_gap"))
    rel_quantile = float(cfg.get("attribution",
                                  "transition_relative_quantile", default=0.05))
    # 与真实批次相同的双判据：绝对阈值 OR 合成样本内相对低分位阈值。
    sorted_gaps = np.sort(synthetic_gap)
    q_index = max(0, int(np.ceil(rel_quantile * len(sorted_gaps))) - 1)
    relative_threshold = float(sorted_gaps[q_index])
    kinds = np.asarray(synthetic["kinds"])
    single_gap = synthetic_gap[kinds == "single"]
    transition_gap = synthetic_gap[kinds == "transition"]
    synthetic_check = {
        "n_synthetic": len(synthetic["labels"]),
        "single_pattern_labels": [
            lab for lab in synthetic["labels"] if "TRANSITION" not in lab],
        "transition_labels": [
            lab for lab in synthetic["labels"] if "TRANSITION" in lab],
        "posterior_match": bool(np.allclose(main_syn, ref_syn, rtol=1e-7, atol=1e-7)),
        "max_abs_posterior_diff": float(np.max(np.abs(main_syn - ref_syn))),
        "single_gap_min": float(single_gap.min()),
        "single_gap_median": float(np.median(single_gap)),
        "transition_gap_min": float(transition_gap.min()),
        "transition_gap_median": float(np.median(transition_gap)),
        "transition_gap_max": float(transition_gap.max()),
        "absolute_gap_threshold": absolute_threshold,
        "relative_gap_threshold": relative_threshold,
        "n_transition_below_absolute": int(np.sum(transition_gap < absolute_threshold)),
        "n_transition_below_relative": int(np.sum(transition_gap <= relative_threshold)),
        "n_transition_total": int(transition_gap.size),
        "any_transition_detected": bool(np.any(
            (transition_gap < absolute_threshold)
            | (transition_gap <= relative_threshold))),
    }

    archive_dir = archive_mod.write_archive(
        cfg.get("archive", "dir"), cfg=cfg, wafers=wafers,
        feature_matrix=feature_matrix, feature_names=feature_names,
        bases=bases, standardizer=standardizer, scaled_matrix=scaled,
        selection=selection, assignments=assignments, anomalies=anomalies,
        process_summary=process_summary, cross_check_report=cross_check,
        transition_report=transition_report,
        synthetic_check=synthetic_check, reference_selection=ref_selection,
    )
    reload_report = archive_mod.verify_archive(archive_dir, cfg)

    return {
        "archive_dir": str(archive_dir),
        "n_wafers": len(wafers),
        "feature_dimension": features_mod.feature_dimension(cfg),
        "selected_k": selection.selected_k,
        "selection_curve": selection.curve,
        "reference_selected_k": ref_selection["selected_k"],
        "component_weights": model.weights.tolist(),
        "assignments": assignments,
        "anomalies": anomalies,
        "process_summary": process_summary,
        "hidden_label_agreement": agreement,
        "transition_detection": transition_report,
        "cross_check": {k: v for k, v in cross_check.items() if k != "ref_model"},
        "synthetic_check": synthetic_check,
        "reload_report": reload_report,
    }
