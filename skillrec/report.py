"""Human-readable recommendation evidence report (Markdown)."""

from __future__ import annotations

from typing import Any


def _fmt(value: float, digits: int = 6) -> str:
    if value is None:
        return "-"
    return f"{float(value):.{digits}f}"


def render_recommendations_markdown(bundle: dict[str, Any], top_k: int = 3) -> str:
    lines: list[str] = []
    lines.append("# 候选岗位排序与邻居贡献依据")
    lines.append("")
    lines.append(
        "每个目标职位列出得分最高的若干候选；并对排名第一的候选给出"
        "**逐采样邻居贡献分解**（贡献之和等于候选余弦得分，容差内闭合）。"
    )
    lines.append("")
    lines.append(f"- 目标职位数：{bundle['manifest']['targets']}")
    lines.append(f"- 候选岗位数：{bundle['manifest']['candidates']}")
    lines.append(f"- 采样预算 K：{bundle['config']['sampling']['budget']}；"
                 f"降权系数 λ：{bundle['config']['sampling']['downweight']}")
    lines.append("")

    for target_id in bundle["target_ids"]:
        result = bundle["results"][target_id]
        sampling = result["sampling"]
        preference = result["preference"]
        ranking = result["ranking"]
        contributions = result["contributions"]

        marker_codes = [marker["code"] for marker in result.get("markers", [])]
        lines.append(f"## 目标 `{target_id}`")
        lines.append("")
        lines.append(
            f"- 采样状态：`{sampling['status']}`；候选池 {sampling['pool_size']} 项，"
            f"实采 {sampling['selected_count']}/{sampling['budget']}，缺口 {sampling['gap']}"
        )
        lines.append(
            f"- 偏好范数：`{_fmt(preference['norm'], 6)}`；"
            f"降级标记：`{preference['degraded']}`；"
            f"类型缺失："
            + ", ".join(
                f"`{channel['edge_type']}`(present={channel['present']})"
                for channel in preference["channels"]
                if not channel["present"]
            )
            or "无"
        )
        lines.append(f"- 标记：{', '.join(f'`{code}`' for code in marker_codes) if marker_codes else '无'}")
        lines.append("")
        lines.append(f"### 候选排序（前 {min(top_k, len(ranking))}）")
        lines.append("")
        lines.append("| 排名 | 候选岗位 | 余弦得分 | 并列 | 降级 |")
        lines.append("| ---: | --- | ---: | --- | --- |")
        for entry in ranking[:top_k]:
            flags = []
            if entry["tied"]:
                flags.append("tie:" + ",".join(entry["tie_group"]))
            if entry["preference_degraded"]:
                flags.append("preference_degraded")
            if entry["candidate_degenerate"]:
                flags.append("candidate_degenerate")
            lines.append(
                f"| {entry['rank']} | `{entry['candidate_id']}` | {_fmt(entry['score'])} | "
                f"{'是' if entry['tied'] else '否'} | {', '.join(flags) or '—'} |"
            )
        lines.append("")

        top_candidate = contributions["candidates"][0]
        lines.append(f"### 排名第一候选 `{top_candidate['candidate_id']}` 的邻居贡献分解")
        lines.append("")
        lines.append(
            f"候选得分 `{_fmt(top_candidate['score'], 10)}`；"
            f"贡献之和 `{_fmt(top_candidate['contribution_sum'], 10)}`；"
            f"绝对误差 `{top_candidate['contribution_abs_error']:.2e}`；"
            f"账目可解释：**{top_candidate['explainable']}**；"
            f"降级：`{top_candidate['degraded']}`"
        )
        lines.append("")
        if top_candidate["neighbor_contributions"]:
            lines.append(
                "| 邻居 | 边编号 | 边类型 | 度桶 | 采样权重 | 通道权重占比 | 贡献 | 状态 |"
            )
            lines.append("| --- | --- | --- | --- | ---: | ---: | ---: | --- |")
            for record in top_candidate["neighbor_contributions"]:
                lines.append(
                    f"| `{record['neighbor_id']}` | `{record['edge_id']}` | `{record['edge_type']}` | "
                    f"`{record['bucket']}` | {_fmt(record['sample_weight'], 6)} | "
                    f"{_fmt(record['weight_share_in_channel'], 6)} | {_fmt(record['contribution'], 10)} | "
                    f"`{record['status']}` |"
                )
            lines.append(
                f"| **合计** |  |  |  |  |  | **{_fmt(top_candidate['contribution_sum'], 10)}** |  |"
            )
        else:
            lines.append("该目标没有采样邻居（空邻域或降级零向量），贡献全部为 0。")
        lines.append("")
        lines.append("---")
        lines.append("")

    return "\n".join(lines)
