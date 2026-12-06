"""以人工标注样本为独立基准，核对目标配对与极性判定，输出准确率与不一致明细。"""

import json
import os


def load_gold(data_dir):
    with open(os.path.join(data_dir, "gold_annotations.json"), encoding="utf-8") as f:
        return {a["feedback_id"]: a["targets"] for a in json.load(f)["annotations"]}


def evaluate(results, gold):
    """目标配对按 (构件类别, 评价词) 精确匹配；极性在配对成功条目上核对。"""
    per_feedback = []
    tot_gold = tot_pred = tot_hit = tot_pol_ok = 0
    mismatches = []

    pred_by_fb = {}
    for res in results:
        pred_by_fb[res["feedback_id"]] = res["targets"]

    for fb_id, gold_targets in gold.items():
        preds = pred_by_fb.get(fb_id, [])
        gold_keys = {(g["category"], g["opinion"]): g for g in gold_targets}
        pred_keys = {(p["category"], p["opinion"]): p for p in preds}
        hits = gold_keys.keys() & pred_keys.keys()
        pol_ok = sum(1 for k in hits if gold_keys[k]["polarity"] == pred_keys[k]["polarity"])

        for k in sorted(gold_keys.keys() - pred_keys.keys()):
            mismatches.append({"feedback_id": fb_id, "kind": "漏配",
                               "detail": f"基准有 {k}，抽取缺失"})
        for k in sorted(pred_keys.keys() - gold_keys.keys()):
            mismatches.append({"feedback_id": fb_id, "kind": "多配",
                               "detail": f"抽取出 {k}，基准无"})
        for k in sorted(hits):
            if gold_keys[k]["polarity"] != pred_keys[k]["polarity"]:
                mismatches.append({"feedback_id": fb_id, "kind": "极性不符",
                                   "detail": f"{k} 基准={gold_keys[k]['polarity']} 抽取={pred_keys[k]['polarity']}"})

        g, p, h = len(gold_keys), len(pred_keys), len(hits)
        tot_gold += g
        tot_pred += p
        tot_hit += h
        tot_pol_ok += pol_ok
        per_feedback.append({"feedback_id": fb_id, "gold": g, "pred": p,
                             "hit": h, "polarity_ok": pol_ok})

    precision = tot_hit / tot_pred if tot_pred else 0.0
    recall = tot_hit / tot_gold if tot_gold else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    pol_acc = tot_pol_ok / tot_hit if tot_hit else 0.0
    return {
        "pairing": {"precision": round(precision, 4), "recall": round(recall, 4),
                    "f1": round(f1, 4), "gold": tot_gold, "pred": tot_pred, "hit": tot_hit},
        "polarity_accuracy": round(pol_acc, 4),
        "per_feedback": per_feedback,
        "mismatches": mismatches,
    }
