from __future__ import annotations

from typing import Any

from .config import ACTION_CN, GRADE_CN, KERNEL_CN
from .records import SamplePrediction, distribution, dist_share


def _consensus_for_sample(
    sample_id: str,
    consensus: dict[str, dict[str, SamplePrediction]],
) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for config_id, by_sample in consensus.items():
        pred = by_sample.get(sample_id)
        if pred is None:
            continue
        family = config_id.split(":", 1)[0]
        out[config_id] = {
            "family": family,
            "kernel_cn": KERNEL_CN.get(family, family),
            "pred_action": pred.pred_action,
            "pred_grade": pred.pred_grade,
            "action_correct": pred.action_correct,
            "grade_correct": pred.grade_correct,
            "grade_votes": pred.grade_votes,
        }
    return out


def diagnose_error(
    pred: SamplePrediction,
    consensus: dict[str, dict[str, SamplePrediction]],
    euclid_grade_dist: dict[str, int] | None,
) -> dict[str, Any]:
    grade_wrong = not pred.grade_correct
    action_wrong = not pred.action_correct
    if grade_wrong and action_wrong:
        scope = "both"
        task = "grade"
    elif grade_wrong:
        scope = "grade"
        task = "grade"
    elif action_wrong:
        scope = "action"
        task = "action"
    else:
        scope = "none"
        task = "grade"

    sample_consensus = _consensus_for_sample(pred.sample_id, consensus)
    target_cid = pred.config_id
    if task == "grade":
        others_correct = [
            cid for cid, info in sample_consensus.items()
            if cid != target_cid and info["grade_correct"]
        ]
        all_wrong = all(not info["grade_correct"] for cid, info in sample_consensus.items())
        true_label = pred.true_grade
        wrong_label = pred.pred_grade
        target_dist = distribution(pred.neighbor_grades)
    else:
        others_correct = [
            cid for cid, info in sample_consensus.items()
            if cid != target_cid and info["action_correct"]
        ]
        all_wrong = all(not info["action_correct"] for cid, info in sample_consensus.items())
        true_label = pred.true_action
        wrong_label = pred.pred_action
        target_dist = distribution(pred.neighbor_actions)

    target_family = pred.family
    target_cn = KERNEL_CN.get(target_family, target_family)
    dist_text = "、".join(
        f"{GRADE_CN.get(k, ACTION_CN.get(k, k))} {v} 票" for k, v in sorted(target_dist.items())
    )
    margin = pred.vote_margin(task)

    if others_correct and not all_wrong:
        category = "kernel_boundary_shift"
        correct_kernels = "、".join(
            f"{sample_consensus[cid]['kernel_cn']}({cid})" for cid in others_correct
        )
        detail = (
            f"该样本在 {target_cn} 下被邻域投票判为「{_label_cn(wrong_label)}」，"
            f"top-{len(pred.neighbor_ids)} 近邻构成：{dist_text}，投票优势仅 {margin} 票，边界敏感；"
            f"但 {correct_kernels} 对同一样本给出正确结论「{_label_cn(true_label)}」。"
            f"说明样本本身位于档位/类别边界附近，{target_cn} 的相似度几何把排序推向了错误一侧，"
            f"属于核选择导致的边界偏移，而非数据完全不可分。"
        )
    else:
        category = "intrinsic_structure_hard"
        euclid_text = ""
        if euclid_grade_dist:
            share_true = dist_share(euclid_grade_dist, pred.true_grade)
            euclid_text = (
                f"改用与核无关的 PCA 欧氏距离取 top-{sum(euclid_grade_dist.values())} 近邻，"
                f"真值「{GRADE_CN.get(pred.true_grade, pred.true_grade)}」占比 {share_true:.0%}，"
                f"分布为 {_dist_cn(euclid_grade_dist)}；"
            )
        kernel_results = "、".join(
            f"{info['kernel_cn']}判「"
            f"{_label_cn(info['pred_grade' if task == 'grade' else 'pred_action'])}」"
            f"{'正确' if (info['grade_correct'] if task == 'grade' else info['action_correct']) else '错误'}"
            for info in sample_consensus.values()
        )
        detail = (
            f"三种核在统一折内划分下均未能正确判别该样本（{kernel_results}）。{euclid_text}"
            f"其局部邻域标签高度混杂或整体落在对立模式区域，反映生成数据中两种技术模式/动作结构本身重叠，"
            f"属于数据结构层面的难分样本；更换核函数只能小幅移动边界，不能稳定纠正。"
        )

    return {
        "error_scope": scope,
        "diagnosis_category": category,
        "diagnosis_detail": detail,
        "kernel_consensus": sample_consensus,
        "neighbor_grade_dist": distribution(pred.neighbor_grades),
        "neighbor_action_dist": distribution(pred.neighbor_actions),
    }


def _label_cn(label: str) -> str:
    return GRADE_CN.get(label, ACTION_CN.get(label, label))


def _dist_cn(dist: dict[str, int]) -> str:
    return "、".join(f"{_label_cn(k)} {v} 个" for k, v in sorted(dist.items()))


def grouped_key(true_action: str, true_grade: str) -> str:
    return f"{ACTION_CN.get(true_action, true_action)} / {GRADE_CN.get(true_grade, true_grade)}"


def select_focus_sample(
    selected_preds: list[SamplePrediction],
    comparison_preds: dict[str, list[SamplePrediction]],
    focus_action: str = "emergency_stop",
) -> dict[str, Any] | None:
    by_config = {
        cid: {p.sample_id: p for p in preds}
        for cid, preds in comparison_preds.items()
    }
    candidates = [
        p for p in selected_preds
        if p.true_action == focus_action and p.pred_grade == "needs_improvement"
    ]
    if not candidates:
        candidates = [p for p in selected_preds if p.true_action == focus_action]
    if not candidates:
        return None

    def score(p: SamplePrediction) -> tuple[int, int, int, float]:
        linear = by_config.get("linear:default", {}).get(p.sample_id)
        disagree = int(linear is not None and linear.pred_grade != p.pred_grade)
        correct = int(p.grade_correct)
        margin = p.vote_margin("grade")
        sim_gap = float(p.neighbor_sims[0] - p.neighbor_sims[-1]) if p.neighbor_sims else 0.0
        return (disagree, correct, margin, sim_gap)

    chosen = max(candidates, key=lambda p: (score(p), _neg_id(p.sample_id)))
    comparisons = {}
    for cid, by_sample in by_config.items():
        other = by_sample.get(chosen.sample_id)
        if other is not None:
            comparisons[cid] = other
    return {"prediction": chosen, "comparisons": comparisons}


def _neg_id(sample_id: str) -> str:
    return sample_id
