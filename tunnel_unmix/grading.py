"""按检测阈值汇总超限通道-区域，输出可追溯分级清单。

级别定义（阈值均来自配置，可按设备验收标准调整）：
    L0 可用：所有指标低于 L1 阈值
    L1 关注：任一指标触及 L1
    L2 警告：任一指标触及 L2（含边缘对比度下降超限度）
    L3 严重：任一指标触及 L3（残余泄漏/噪声显著超限或边缘细节严重损失）
"""

from __future__ import annotations

import numpy as np


def _level_for_value(value: float, t1: float, t2: float, t3: float) -> int:
    if value is None or not np.isfinite(value):
        return 0
    if value >= t3:
        return 3
    if value >= t2:
        return 2
    if value >= t1:
        return 1
    return 0


def build_grading(manifest: dict,
                  leak_map: dict[str, np.ndarray],
                  noise_map: dict[str, list[dict]],
                  edge_drop_map: dict[tuple[str, int], float],
                  cfg: dict) -> dict:
    thresholds = cfg["grading"]
    channel_ids = manifest["channel_ids"]

    entries = []
    for region in manifest["regions"]:
        rid = region["id"]
        kind = region["kind"]
        bbox = region["bbox"]
        leak_values = leak_map.get(rid)
        noise_rows = {row["channel_index"]: row for row in noise_map.get(rid, [])}
        for c, cid in enumerate(channel_ids):
            leak = float(leak_values[c]) if leak_values is not None else None
            noise_row = noise_rows.get(c, {})
            noise_amp = noise_row.get("noise_amplification")
            edge_drop = edge_drop_map.get((rid, c))

            triggers = []
            level_leak = _level_for_value(
                leak, thresholds["leak_L1"], thresholds["leak_L2"], thresholds["leak_L3"])
            if level_leak:
                trig_level = level_leak
                thresholds_by_level = {1: thresholds["leak_L1"],
                                       2: thresholds["leak_L2"],
                                       3: thresholds["leak_L3"]}
                triggers.append({
                    "metric": "residual_leak", "level": trig_level,
                    "value": round(leak, 6),
                    "threshold": thresholds_by_level[trig_level],
                    "rule": f"residual_leak={leak:.4f} >= "
                            f"leak_L{trig_level}={thresholds_by_level[trig_level]}",
                })

            level_noise = _level_for_value(
                noise_amp, thresholds["noise_L1"], thresholds["noise_L2"],
                thresholds["noise_L3"])
            if level_noise:
                thresholds_by_level = {1: thresholds["noise_L1"],
                                       2: thresholds["noise_L2"],
                                       3: thresholds["noise_L3"]}
                triggers.append({
                    "metric": "noise_amplification", "level": level_noise,
                    "value": round(float(noise_amp), 6),
                    "threshold": thresholds_by_level[level_noise],
                    "rule": f"noise_amplification={noise_amp:.4f} >= "
                            f"noise_L{level_noise}={thresholds_by_level[level_noise]}",
                })

            if edge_drop is not None and np.isfinite(edge_drop):
                edge_t1 = float(thresholds.get(
                    "edge_L1", cfg["edge"]["contrast_drop_limit"]))
                edge_t2 = float(thresholds.get("edge_L2", 0.22))
                edge_t3 = float(thresholds.get("edge_L3", 0.35))
                level_edge = _level_for_value(edge_drop, edge_t1, edge_t2, edge_t3)
                if level_edge:
                    edge_thresholds = {1: edge_t1, 2: edge_t2, 3: edge_t3}
                    triggers.append({
                        "metric": "edge_contrast_drop", "level": level_edge,
                        "value": round(float(edge_drop), 6),
                        "threshold": edge_thresholds[level_edge],
                        "rule": f"edge_contrast_drop={edge_drop:.4f} >= "
                                f"edge_L{level_edge}={edge_thresholds[level_edge]}",
                    })

            grade_level = max((t["level"] for t in triggers), default=0)
            if grade_level == 0:
                continue
            entries.append({
                "channel": cid,
                "channel_index": c,
                "region_id": rid,
                "region_kind": kind,
                "bbox": bbox,
                "residual_leak": round(leak, 6) if leak is not None else None,
                "noise_amplification": (round(float(noise_amp), 6)
                                        if noise_amp is not None else None),
                "edge_contrast_drop": (round(float(edge_drop), 6)
                                       if edge_drop is not None else None),
                "grade_level": grade_level,
                "grade": f"L{grade_level}",
                "triggers": triggers,
                "reasons": [t["rule"] for t in triggers],
            })

    entries.sort(key=lambda e: (-e["grade_level"],
                                -(e["residual_leak"] or 0.0),
                                e["region_id"], e["channel_index"]))
    counts = {f"L{i}": 0 for i in range(4)}
    for entry in entries:
        counts[entry["grade"]] += 1
    max_level = max((e["grade_level"] for e in entries), default=0)

    region_summary = {}
    for region in manifest["regions"]:
        rid = region["id"]
        region_entries = [e for e in entries if e["region_id"] == rid]
        region_summary[rid] = {
            "kind": region["kind"],
            "bbox": region["bbox"],
            "max_grade_level": max((e["grade_level"] for e in region_entries), default=0),
            "max_grade": f"L{max((e['grade_level'] for e in region_entries), default=0)}",
            "entry_count": len(region_entries),
        }

    return {
        "thresholds": thresholds,
        "edge_drop_limit": float(cfg["edge"]["contrast_drop_limit"]),
        "entries": entries,
        "grade_counts": counts,
        "max_grade_level": max_level,
        "max_grade": f"L{max_level}",
        "region_summary": region_summary,
        "total_flagged_entries": len(entries),
    }
