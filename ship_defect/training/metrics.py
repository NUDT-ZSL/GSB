"""事件级精确率/召回率/F1，跨重叠窗口去重。"""

from __future__ import annotations

from ..data.vocab import LABEL_TYPE
from ..utils.errors import E_EMPTY_LABELS, fail


def predicted_event_keys(windows, predictions: np.ndarray) -> set:
    """把每个窗口的 B-xxx 预测映射为去重事件键。

    事件键 ``(report_id, paragraph, type)`` 与构造阶段的真实事件键一致，
    同一处缺陷在重叠窗口重复预测只计一次。
    """
    keys = set()
    for win, pred in zip(windows, predictions):
        for pos, label_id in enumerate(pred):
            if int(label_id) not in LABEL_TYPE:
                continue
            para_idx = int(win.para_of_pos[pos])
            keys.add((win.report_id, para_idx, LABEL_TYPE[int(label_id)]))
    return keys


def gold_event_keys(windows) -> set:
    keys = set()
    for win in windows:
        keys.update(win.event_keys)
    return keys


def pr_f1(windows, predictions):
    gold = gold_event_keys(windows)
    pred = predicted_event_keys(windows, predictions)
    if not gold:
        raise fail(E_EMPTY_LABELS, "验证集没有任何真实缺陷事件，F1 无定义")
    tp = len(gold & pred)
    precision = tp / len(pred) if pred else 0.0
    recall = tp / len(gold) if gold else 0.0
    f1 = (
        2 * precision * recall / (precision + recall)
        if precision + recall > 0 else 0.0
    )
    return {
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "tp": tp,
        "fp": len(pred - gold),
        "fn": len(gold - pred),
        "n_gold": len(gold),
        "n_pred": len(pred),
    }
