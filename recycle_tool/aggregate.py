"""按构件类别与材料类别汇总情感倾向，套用再利用判定规则，生成人工复核清单。"""

import numpy as np


def _eval_when(when, feats):
    for key, val in when.items():
        if key == "neg_count_gte" and not feats["neg_count"] >= val:
            return False
        if key == "pos_count_gte" and not feats["pos_count"] >= val:
            return False
        if key == "neg_mean_intensity_gte" and not feats["neg_mean_intensity"] >= val:
            return False
        if key == "dangling_gte" and not feats["dangling"] >= val:
            return False
    return True


def aggregate(targets, dangling, lex):
    """返回 (summary, review_list)。summary 按 (类别, 材料) 聚合。"""
    groups = {}
    for t in targets:
        key = (t["category"], t["material"])
        groups.setdefault(key, []).append(t)

    summary = []
    review = []
    for (cat, mat), items in sorted(groups.items()):
        pols = np.array([t["polarity"] for t in items], dtype=float)
        ints = np.array([t["intensity"] for t in items], dtype=float)
        neg_ints = np.array([t["intensity"] for t in items if t["polarity"] < 0], dtype=float)
        pos_count = int((pols > 0).sum())
        neg_count = int((pols < 0).sum())
        neu_count = int((pols == 0).sum())
        mean_intensity = float(ints.mean()) if len(ints) else 0.0
        neg_mean = float(neg_ints.mean()) if len(neg_ints) else 0.0

        feats = {"pos_count": pos_count, "neg_count": neg_count,
                 "neg_mean_intensity": round(neg_mean, 4), "dangling": 0}
        decision, rule_name = None, None
        for rule in lex.rules:
            if _eval_when(rule["when"], feats):
                decision, rule_name = rule["decision"], rule["name"]
                break

        holders = {t["holder"] for t in items}
        summary.append({
            "category": cat, "material": mat,
            "pos_count": pos_count, "neg_count": neg_count, "neu_count": neu_count,
            "mean_intensity": round(mean_intensity, 4),
            "neg_mean_intensity": round(neg_mean, 4),
            "decision": decision, "rule": rule_name,
            "holders": sorted(holders),
        })

        if pos_count > 0 and neg_count > 0:
            review.append({"type": "CONFLICT", "category": cat,
                           "reason": f"正负评价并存（正{pos_count}/负{neg_count}），需人工裁定"})
        if lex.unknown_label in holders:
            review.append({"type": "UNKNOWN_HOLDER", "category": cat,
                           "reason": "存在来源不明的评价"})

    for d in dangling:
        review.append({"type": "DANGLING", "category": None,
                       "reason": f"悬空评价「{d['opinion']}」（{d['feedback_id']}，原因码 {d['reason_code']}）"})
    return summary, review
