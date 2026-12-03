from __future__ import annotations

from typing import Any

from .config import (
    ANCHOR_SAMPLE_ID,
    LABEL_CN,
    LABEL_ORDER,
    NEW_FIBER_SOURCE_ID,
    TOP_ATTRIBUTION_COUNT,
    WATER_CLASS,
)


def _label_cn(label: str | None) -> str:
    return LABEL_CN.get(label or "", label or "未知")


def build_recommendation(
    target_record: dict[str, Any],
    attribution: dict[str, Any],
    influence_v1: Any,
    influence_v2: Any,
) -> dict[str, Any]:
    comparison = attribution["prediction_comparison"]
    label_v1 = comparison["v1"]["predicted_label"]
    label_v2 = comparison["v2"]["predicted_label"]
    true_label = target_record["label"]
    stage = attribution["exact_stage_decomposition"]
    removed_records = [
        row for row in attribution["attribution_records"] if row["component"] == "removed_in_v2"
    ]
    added_records = [
        row for row in attribution["attribution_records"] if row["component"] == "added_in_v2"
    ]
    top_removed_other = [
        row for row in removed_records if row["sample_id"] != ANCHOR_SAMPLE_ID
    ][:3]
    top_added = added_records[:5]
    source_by_id = {source["source_id"]: source for source in attribution["top_sources"]}
    fiber_source = source_by_id.get(NEW_FIBER_SOURCE_ID)
    anchor_influence = influence_v1.by_id[ANCHOR_SAMPLE_ID]
    actions: list[dict[str, str]] = []

    if true_label == WATER_CLASS and label_v1 == WATER_CLASS and label_v2 != WATER_CLASS:
        priority = "P1-立即修补"
        rationale = (
            f"生成器已知真值为水渍缺损：v1水渍概率={comparison['v1']['water_probability']:.3f}，"
            f"v2降至={comparison['v2']['water_probability']:.3f}并判为否定。"
            f"精确阶段分解显示，v2移除样本阶段贡献={stage['removed_samples_stage_effect']:+.4f}，"
            f"新增样本阶段贡献={stage['added_samples_stage_effect']:+.4f}，"
            f"权重重标定={stage['ensemble_weight_recalibration_effect']:+.4f}。"
            f"构造锚点 {ANCHOR_SAMPLE_ID} 的v1 LOO影响值="
            f"{anchor_influence['influence_delta']:+.3f}，单独移除后目标页翻为"
            f"{anchor_influence['loo_predicted_label']}，是旧纸张纹理来源中的主导样本；"
            f"新增来源 `{NEW_FIBER_SOURCE_ID}` 含 {fiber_source['sample_count'] if fiber_source else 0} "
            "个同纹理×纤维区间正常样本，是最大新增贡献来源，但本次概率下降的最大分解项来自旧样本移除。"
            "修复优先级应按已知水渍状态设为P1；训练集应先恢复/复核关键旧纹理原型，同时核查新增纤维样本标签。"
        )
        actions.append(
            {
                "action": "恢复/加权关键旧纹理水渍原型",
                "target": "TR-WATER-ANCHOR-001 / SRC-TR-TEX-WATER-OLD",
                "evidence": (
                    f"v1影响值={anchor_influence['influence_delta']:.3f}，"
                    "单样本移除后目标页判定翻转；该样本在v2被删除。"
                ),
            }
        )
        for row in top_removed_other:
            actions.append(
                {
                    "action": "复核v2删除的旧纹理样本是否符合质量策略",
                    "target": f"{row['sample_id']} / {row['source_id']}",
                    "evidence": (
                        f"归因排名{row['attribution_rank']}，分配贡献"
                        f"{row['allocated_contribution']:+.4f}，来源：{row['source_name']}"
                    ),
                }
            )
        for row in top_added:
            actions.append(
                {
                    "action": "核查新增纤维走向样本标签与特征提取口径",
                    "target": f"{row['sample_id']} / {row['source_id']}",
                    "evidence": (
                        f"归因排名{row['attribution_rank']}，分配贡献"
                        f"{row['allocated_contribution']:+.4f}，标签={row['sample_label']}"
                    ),
                }
            )
        actions.append(
            {
                "action": "训练集取舍建议",
                "target": NEW_FIBER_SOURCE_ID,
                "evidence": (
                    f"该来源 {fiber_source['sample_count'] if fiber_source else 0} 个正常样本与目标同属"
                    "纹理b4×纤维b2区间，是归因排名最靠前的新增来源；其绝对分配贡献合计="
                    f"{fiber_source['abs_allocated_contribution_sum']:.4f}。应先核对实物标签，再决定保留、"
                    "降权或补充同区间水渍样本；不应在未核验前删除全部新纤维数据，也不应让关键旧纹理原型永久缺失。"
                ),
            }
        )
    elif attribution["flipped"]:
        priority = "P2-人工复核"
        rationale = f"两版预测发生翻转：{label_v1} -> {label_v2}，需结合来源影响与实物状态复核。"
        actions.append(
            {
                "action": "按归因排名核查高影响样本",
                "target": "top attribution records",
                "evidence": "优先检查前若干条新增/移除样本来源及其标签。",
            }
        )
    else:
        priority = "P3-常规排期"
        rationale = "两版预测标签未翻转，可按常规修复队列处理。"
        actions.append(
            {
                "action": "维持当前修补优先级",
                "target": target_record["page_id"],
                "evidence": f"v1={label_v1}, v2={label_v2}",
            }
        )

    return {
        "repair_priority": priority,
        "rationale": rationale,
        "training_set_actions": actions,
    }


def build_diagnostic(
    *,
    target_record: dict[str, Any],
    attribution: dict[str, Any],
    influence_v1: Any,
    influence_v2: Any,
    cooccurrence_v1: dict[str, Any],
    cooccurrence_v2: dict[str, Any],
    weights_v1: dict[str, float],
    weights_v2: dict[str, float],
    recommendation: dict[str, Any],
) -> dict[str, Any]:
    def trim_influence(result: Any, limit: int = 10) -> list[dict[str, Any]]:
        return [
            {
                "rank": row["rank"],
                "sample_id": row["sample_id"],
                "source_id": row["source_id"],
                "source_name": row["source_name"],
                "sample_label": row["sample_label"],
                "influence_delta": row["influence_delta"],
                "abs_influence": row["abs_influence"],
                "direction_cn": row["direction_cn"],
                "is_dominant": row["is_dominant"],
                "loo_predicted_label": row["loo_predicted_label"],
                "constructed_single_removal_flip": row["constructed_single_removal_flip"],
            }
            for row in result.records[:limit]
        ]

    def cluster_highlights(co_report: dict[str, Any], limit: int = 3) -> list[dict[str, Any]]:
        highlights = []
        for cluster in co_report["clusters"][:limit]:
            highlights.append(
                {
                    "cluster_id": cluster["cluster_id"],
                    "member_count": cluster["member_count"],
                    "member_ids": cluster["member_ids"],
                    "high_pair_count": cluster["high_pair_count"],
                    "forbidden_pair_count": cluster["forbidden_pair_count"],
                    "max_cooccurrence_score": cluster["max_cooccurrence_score"],
                    "forbidden_pairs": [
                        {
                            "sample_id_a": pair["sample_id_a"],
                            "sample_id_b": pair["sample_id_b"],
                            "source_id_a": pair["source_id_a"],
                            "source_id_b": pair["source_id_b"],
                            "interaction_delta": pair["interaction_delta"],
                            "cooccurrence_score": pair["cooccurrence_score"],
                            "pair_removal_flips_target": pair["pair_removal_flips_target"],
                        }
                        for pair in cluster["forbidden_simultaneous_removal_pairs"][:5]
                    ],
                }
            )
        return highlights

    return {
        "page_id": target_record["page_id"],
        "source_id": target_record["source_id"],
        "source_name": target_record["source_name"],
        "true_label": target_record["label"],
        "true_label_cn": _label_cn(target_record["label"]),
        "generated_known_truth_available": bool(target_record.get("embedded_truth")),
        "features": target_record["features"],
        "ensemble_weights": {"v1": weights_v1, "v2": weights_v2},
        "prediction_comparison": attribution["prediction_comparison"],
        "flip": attribution["flipped"],
        "exact_stage_decomposition": attribution["exact_stage_decomposition"],
        "dominant_influence": {
            "v1_top10": trim_influence(influence_v1),
            "v2_top10": trim_influence(influence_v2),
        },
        "flip_attribution_top": attribution["top_attribution_records"],
        "top_sources": attribution["top_sources"][:5],
        "cooccurrence_highlights": {
            "v1": cluster_highlights(cooccurrence_v1),
            "v2": cluster_highlights(cooccurrence_v2),
        },
        "recommendation": recommendation["repair_priority"],
        "recommendation_rationale": recommendation["rationale"],
        "training_set_actions": recommendation["training_set_actions"],
    }


def render_diagnostic_markdown(diagnostic: dict[str, Any]) -> str:
    comparison = diagnostic["prediction_comparison"]
    lines: list[str] = []
    lines.append(f"# 书页诊断视图：{diagnostic['page_id']}")
    lines.append("")
    lines.append(
        f"- 来源：`{diagnostic['source_id']}` {diagnostic['source_name']}"
    )
    lines.append(f"- 生成器已知标签：`{diagnostic['true_label']}`（{diagnostic['true_label_cn']}）")
    lines.append(f"- 修复优先级：**{diagnostic['recommendation']}**")
    lines.append("")
    lines.append("## 两版预测对照")
    lines.append("")
    lines.append("| 版本 | 预测标签 | 水渍概率 | 各类概率 |")
    lines.append("| --- | --- | ---: | --- |")
    for version in ("v1", "v2"):
        item = comparison[version]
        probabilities = item["all_probabilities"]
        probs = " ".join(
            f"{label}={probabilities.get(label, 0.0):.3f}" for label in LABEL_ORDER
        )
        lines.append(
            f"| {version} | `{item['predicted_label']}` ({_label_cn(item['predicted_label'])}) "
            f"| {item['water_probability']:.4f} | {probs} |"
        )
    lines.append("")
    lines.append(f"翻转判定：**{'是' if diagnostic['flip'] else '否'}**；"
                 f"水渍概率变化(v2-v1)={comparison['observed_water_probability_change_v2_minus_v1']:+.4f}")
    stage = diagnostic["exact_stage_decomposition"]
    lines.append(
        "阶段分解：移除样本="
        f"{stage['removed_samples_stage_effect']:+.4f}，权重重标定="
        f"{stage['ensemble_weight_recalibration_effect']:+.4f}，新增样本="
        f"{stage['added_samples_stage_effect']:+.4f}，校验误差="
        f"{stage['abs_check_error']:.2e}"
    )
    lines.append("")
    for version_name, title in [("v1", "旧版本 v1 主导影响样本"), ("v2", "新版本 v2 主导影响样本")]:
        lines.append(f"## {title}（Top 10，按 |影响值| 降序）")
        lines.append("")
        lines.append("| 排名 | 样本 | 来源 | 标签 | 影响值Δ | 方向 | 主导 | 移除后标签 | 构造翻转 |")
        lines.append("| ---: | --- | --- | --- | ---: | --- | --- | --- | --- |")
        for row in diagnostic["dominant_influence"][f"{version_name}_top10"]:
            lines.append(
                f"| {row['rank']} | `{row['sample_id']}` | `{row['source_id']}` | {row['sample_label']} "
                f"| {row['influence_delta']:+.4f} | {row['direction_cn']} | "
                f"{'是' if row['is_dominant'] else '否'} | `{row['loo_predicted_label']}` | "
                f"{'是' if row['constructed_single_removal_flip'] else '否'} |"
            )
        lines.append("")

    lines.append(f"## 翻转归因 Top {TOP_ATTRIBUTION_COUNT}")
    lines.append("")
    lines.append("| 排名 | 样本 | 组件 | 来源 | 原始LOO贡献 | 分配贡献 | 方向 |")
    lines.append("| ---: | --- | --- | --- | ---: | ---: | --- |")
    for row in diagnostic["flip_attribution_top"]:
        lines.append(
            f"| {row['attribution_rank']} | `{row['sample_id']}` | {row['component_cn']} "
            f"| `{row['source_id']}` | {row['raw_loo_contribution']:+.4f} "
            f"| {row['allocated_contribution']:+.4f} | {row['direction']} |"
        )
    lines.append("")
    lines.append("## 贡献最大来源")
    lines.append("")
    for source in diagnostic["top_sources"]:
        lines.append(
            f"- `{source['source_id']}` {source['source_name']}：样本数 {source['sample_count']}，"
            f"绝对分配贡献合计 {source['abs_allocated_contribution_sum']:.4f}，"
            f"代表样本 {', '.join(source['top_sample_ids'][:3])}"
        )
    lines.append("")
    lines.append("## 高共现簇与不可同时移除组合")
    lines.append("")
    for version_name in ("v1", "v2"):
        lines.append(f"### {version_name}")
        highlights = diagnostic["cooccurrence_highlights"][version_name]
        if not highlights:
            lines.append("- 未发现超过阈值的高共现簇。")
        for cluster in highlights:
            lines.append(
                f"- `{cluster['cluster_id']}`：{cluster['member_count']} 个样本，"
                f"高共现对 {cluster['high_pair_count']}，不可同时移除对 {cluster['forbidden_pair_count']}，"
                f"最大交互增量 {cluster['max_cooccurrence_score']:.4f}"
            )
            for pair in cluster["forbidden_pairs"]:
                lines.append(
                    f"  - 不可同时移除：`{pair['sample_id_a']}` × `{pair['sample_id_b']}` "
                    f"（`{pair['source_id_a']}` / `{pair['source_id_b']}`），"
                    f"交互增量 {pair['interaction_delta']:+.4f}，"
                    f"共现度 {pair['cooccurrence_score']:.4f}，"
                    f"联合移除翻转={pair['pair_removal_flips_target']}"
                )
        lines.append("")
    lines.append("## 修复与训练集取舍建议")
    lines.append("")
    lines.append(f"- {diagnostic['recommendation_rationale']}")
    for action in diagnostic["training_set_actions"]:
        lines.append(f"- **{action['action']}**：`{action['target']}` — {action['evidence']}")
    lines.append("")
    return "\n".join(lines)
