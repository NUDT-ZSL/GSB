"""Sampling coverage report: explicit markers and budget-gap accounting."""

from __future__ import annotations

from collections import Counter
from typing import Any


def build_coverage(results: dict[str, dict[str, Any]], config: dict[str, Any]) -> dict[str, Any]:
    marker_counts: Counter[str] = Counter()
    gap_targets: list[dict[str, Any]] = []
    per_target: dict[str, Any] = {}

    for target_id in sorted(results):
        target_result = results[target_id]
        sampling = target_result["sampling"]
        markers = target_result.get("markers", sampling.get("markers", []))
        for marker in markers:
            marker_counts[marker["code"]] += 1

        gap = int(sampling.get("gap", 0))
        if gap > 0 or sampling.get("status") == "empty":
            if sampling.get("pool_size", 0) == 0:
                reason = "empty_neighborhood"
            else:
                reason = "pool_size_below_budget"
            gap_targets.append(
                {
                    "target_id": target_id,
                    "budget": sampling["budget"],
                    "pool_size": sampling["pool_size"],
                    "selected_count": sampling["selected_count"],
                    "gap": gap,
                    "reason": reason,
                }
            )

        channel_selected = Counter(item["edge_type"] for item in sampling["neighbors"])
        per_target[target_id] = {
            "budget": sampling["budget"],
            "status": sampling["status"],
            "pool_size": sampling["pool_size"],
            "selected_count": sampling["selected_count"],
            "gap": gap,
            "max_neighbor_degree": sampling.get("max_neighbor_degree", 0),
            "max_bucket_candidate_count": sampling.get("max_bucket_candidate_count", 0),
            "channel_selected_counts": {et: channel_selected.get(et, 0) for et in config["sampling"]["channels"]},
            "preference_degraded": target_result["preference"]["degraded"],
            "markers": markers,
        }

    total_gap = sum(item["gap"] for item in gap_targets)
    return {
        "targets_total": len(results),
        "targets_with_any_marker": sum(1 for tid in results if results[tid].get("markers")),
        "marker_counts": dict(sorted(marker_counts.items())),
        "gap_total_slots": total_gap,
        "gap_targets": gap_targets,
        "per_target": per_target,
    }


def render_coverage_markdown(coverage: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("# 采样覆盖报告")
    lines.append("")
    lines.append(f"- 目标职位数：{coverage['targets_total']}")
    lines.append(f"- 带显式标记的目标数：{coverage['targets_with_any_marker']}")
    lines.append(f"- 未达固定预算的缺口槽位总数：{coverage['gap_total_slots']}")
    lines.append("")
    lines.append("## 标记计数")
    lines.append("")
    if coverage["marker_counts"]:
        lines.append("| 标记码 | 次数 | 含义 |")
        lines.append("| --- | ---: | --- |")
        meanings = {
            "EMPTY_NEIGHBORHOOD": "空邻域：目标没有任何类型化关联邻居",
            "BUDGET_SHORTFALL": "候选规模小于预算，定长集合未填满",
            "BUDGET_BELOW_MAX_DEGREE_SCALE": "预算小于最大度桶候选规模，需降权配额防热门占位",
            "TYPE_MISSING_AFTER_SAMPLING": "分桶采样后某边类型邻居数为零，使用零向量占位",
            "PREFERENCE_DEGRADED": "偏好范数低于阈值，输出零向量并降级传播",
            "CONTRIBUTION_UNEXPLAINABLE": "贡献和与得分超出容差，该项标记为不可解释",
            "CANDIDATE_DEGENERATE": "候选岗位特征范数过小，余弦按 0 分处理",
        }
        for code, count in coverage["marker_counts"].items():
            lines.append(f"| `{code}` | {count} | {meanings.get(code, '')} |")
    else:
        lines.append("无标记。")
    lines.append("")
    lines.append("## 预算缺口明细")
    lines.append("")
    if coverage["gap_targets"]:
        lines.append("| 目标 | 预算 | 候选数 | 实采数 | 缺口 | 原因 |")
        lines.append("| --- | ---: | ---: | ---: | ---: | --- |")
        for item in coverage["gap_targets"]:
            lines.append(
                f"| `{item['target_id']}` | {item['budget']} | {item['pool_size']} | "
                f"{item['selected_count']} | {item['gap']} | `{item['reason']}` |"
            )
    else:
        lines.append("所有目标均采满固定预算。")
    lines.append("")
    lines.append("## 逐目标标记")
    lines.append("")
    for target_id, info in coverage["per_target"].items():
        codes = [marker["code"] for marker in info["markers"]]
        lines.append(
            f"- `{target_id}`: status={info['status']}, pool={info['pool_size']}, "
            f"selected={info['selected_count']}, gap={info['gap']}, "
            f"channels={info['channel_selected_counts']}, degraded={info['preference_degraded']}, "
            f"markers={codes if codes else '—'}"
        )
    lines.append("")
    return "\n".join(lines)
