"""需求 4：顺序链逐对冲突校验。

冲突来源类型：edge_fit（边贴合误差超阈值）、size_discontinuity（尺寸不连续）、
fold_direction（折痕方向与邻页矛盾）。冲突页保留在链中，仅打标记。
"""

from __future__ import annotations


def check_conflicts(order_result: dict, measures: list, cfg) -> list:
    """返回冲突记录列表：{page_id, neighbor_id, source_type, detail}。"""
    by_id = {m.page_id: m for m in measures}
    order = order_result["order"]
    records = []
    for i in range(len(order) - 1):
        a, b = by_id[order[i]], by_id[order[i + 1]]
        pair_conflicts = []

        # 边贴合误差（来自顺序链条目）
        entry = next(e for e in order_result["chain"]
                     if e.get("page_id") == b.page_id)
        fit = entry.get("edge_fit_mm")
        if fit is not None and fit > cfg.edge_fit_max_mm:
            pair_conflicts.append(("edge_fit",
                                   "边贴合误差 %.2fmm 超阈值 %.2fmm"
                                   % (fit, cfg.edge_fit_max_mm)))

        # 尺寸不连续
        dh = abs(a.height_mm - b.height_mm)
        if dh > cfg.size_disc_max_mm:
            pair_conflicts.append(("size_discontinuity",
                                   "纸高差 %.2fmm 超阈值 %.2fmm" % (dh, cfg.size_disc_max_mm)))

        # 折痕方向矛盾：相邻页折痕相对位置不一致
        fa, fb = a.fold_rel_x, b.fold_rel_x
        if fa is not None and fb is not None and abs(fa - fb) > cfg.fold_dir_max_px:
            pair_conflicts.append(("fold_direction",
                                   "折痕相对位置差 %.1fpx 超阈值 %.1fpx"
                                   % (abs(fa - fb), cfg.fold_dir_max_px)))

        for source, detail in pair_conflicts:
            records.append({"page_id": a.page_id, "neighbor_id": b.page_id,
                            "source_type": source, "detail": detail})
            records.append({"page_id": b.page_id, "neighbor_id": a.page_id,
                            "source_type": source, "detail": detail})
    return records
