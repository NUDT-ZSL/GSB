"""一致性评分与采用建议（业务要求 7）。

评分公式（0-100，越高越好），权重显式记录：
    S = 100 * (w_recall * coverage_recall
               + w_overflow * (1 - overflow_ratio / overflow_ref)
               + w_joint * (1 - joint_rmse / joint_ref))
    其中 w_recall=0.4, w_overflow=0.3, w_joint=0.3
    overflow_ref=0.05（越界 5% 时该分项归零）
    joint_ref=8.0 像素（RMSE 8px 时该分项归零）

分档建议：
- score >= 85 且无失败指标      可直接采用
- 存在轮廓类失败或越界/贴合差   需修轮廓
- 轮廓通过但关节错位            需修关节
"""

WEIGHTS = {
    "w_recall": 0.35,
    "w_overflow": 0.35,
    "w_joint": 0.3,
}
OVERFLOW_REF = 0.05
JOINT_REF = 8.0
ADOPT_SCORE = 80.0

FORMULA_DOC = (
    "S = 100 * (0.35*coverage_recall + "
    "0.35*clip(1-overflow_ratio/0.05,0,1) + "
    "0.3*clip(1-joint_rmse/8.0,0,1))"
)


def score_generation(report):
    outline = report["outline"]
    rmse = report["joints"]["rmse"]
    recall_term = outline["coverage_recall"]
    overflow_term = max(0.0, 1.0 - outline["overflow_ratio"] / OVERFLOW_REF)
    joint_term = max(0.0, 1.0 - rmse / JOINT_REF)
    raw = (
        WEIGHTS["w_recall"] * recall_term
        + WEIGHTS["w_overflow"] * overflow_term
        + WEIGHTS["w_joint"] * joint_term
    )
    score = round(100.0 * min(1.0, max(0.0, raw)), 2)

    failed = set(report["failed_metrics"])
    outline_failed = bool(failed)
    joint_failed = bool(report["joints"]["misaligned"])

    if not outline_failed and not joint_failed and score >= ADOPT_SCORE:
        recommendation = "可直接采用"
        tier = "adopt"
    elif outline_failed and not joint_failed:
        recommendation = "需修轮廓"
        tier = "fix_outline"
    elif joint_failed and not outline_failed:
        recommendation = "需修关节"
        tier = "fix_joint"
    elif outline_failed and joint_failed:
        # 两类问题同时存在时，以越界/贴合类问题为首要修复对象
        recommendation = "需修轮廓"
        tier = "fix_outline"
    else:
        recommendation = "需修关节"
        tier = "fix_joint"

    components = {
        "recall_term": round(recall_term, 6),
        "overflow_term": round(overflow_term, 6),
        "joint_term": round(joint_term, 6),
    }
    return {
        "score": score,
        "tier": tier,
        "recommendation": recommendation,
        "formula": FORMULA_DOC,
        "weights": dict(WEIGHTS),
        "references": {"overflow_ref": OVERFLOW_REF, "joint_ref": JOINT_REF},
        "components": components,
        "adopt_threshold": ADOPT_SCORE,
    }
