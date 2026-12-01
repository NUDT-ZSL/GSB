"""去重前后分布对比报告。

按事件类型输出整数计数与六位小数权重，并标出：
- 权重提升最显著的稀有事件类型（权重份额变化 share_delta 最大）；
- 被压缩最多的常见单证类型（去重+上限回缩造成的权重总量减少绝对量最大）。
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from .validation import SamplingConfig


def r6(value: float) -> float:
    """权重统一保留六位小数（以数值形式落入 JSON，展示层再格式化）。"""
    return round(float(value), 6)


def fmt6(value: float) -> str:
    return f"{float(value):.6f}"


def build_comparison_report(
    valid_samples: list[dict[str, Any]],
    skipped_samples: list[dict[str, Any]],
    groups: list[dict[str, Any]],
    weight_table: list[dict[str, Any]],
    dedup_index: list[dict[str, Any]],
    config: SamplingConfig,
) -> dict[str, Any]:
    before_counts: dict[str, int] = defaultdict(int)
    for sample in valid_samples:
        before_counts[sample["event_type"]] += 1

    before_raw_weight: dict[str, float] = defaultdict(float)
    before_capped_weight: dict[str, float] = defaultdict(float)
    rarity_by_event: dict[str, float] = {}
    for row in weight_table:
        event = row["event_type"]
        before_raw_weight[event] += row["raw_weight"]
        before_capped_weight[event] += row["capped_weight"]
        rarity_by_event[event] = row["rarity_coefficient"]

    after_counts: dict[str, int] = defaultdict(int)
    after_weight: dict[str, float] = defaultdict(float)
    for row in dedup_index:
        after_counts[row["event_type"]] += 1
        after_weight[row["event_type"]] += row["training_weight"]

    total_before_count = len(valid_samples)
    total_after_count = len(dedup_index)
    total_before_weight = sum(before_raw_weight.values())
    total_after_weight = sum(after_weight.values())

    event_types = sorted(before_counts, key=lambda e: (-before_counts[e], e))
    rows: list[dict[str, Any]] = []
    for event in event_types:
        cb = before_counts[event]
        ca = after_counts.get(event, 0)
        wb = before_raw_weight[event]
        wc = before_capped_weight[event]
        wa = after_weight.get(event, 0.0)
        share_before = wb / total_before_weight if total_before_weight else 0.0
        share_capped = wc / sum(before_capped_weight.values()) if sum(before_capped_weight.values()) else 0.0
        share_after = wa / total_after_weight if total_after_weight else 0.0
        compression_mass = wb - wa
        rows.append(
            {
                "event_type": event,
                "rarity_coefficient": r6(rarity_by_event.get(event, 0.0)),
                "sample_count_before": int(cb),
                "sample_count_after": int(ca),
                "sample_count_delta": int(ca - cb),
                "retained_ratio": r6(ca / cb if cb else 0.0),
                "effective_sample_ratio": r6(ca / cb if cb else 0.0),
                "count_share_before": r6(cb / total_before_count if total_before_count else 0.0),
                "count_share_after": r6(ca / total_after_count if total_after_count else 0.0),
                "weight_total_before": r6(wb),
                "weight_total_before_capped": r6(wc),
                "weight_total_after": r6(wa),
                "weight_delta": r6(wa - wb),
                "weight_compression_mass": r6(compression_mass),
                "weight_change_ratio": r6(wa / wb if wb else 0.0),
                "weight_share_before": r6(share_before),
                "weight_share_after": r6(share_after),
                "weight_share_delta": r6(share_after - share_before),
            }
        )

    # 排名与亮点判定（确定性：指标相同时按事件名字典序）
    by_boost = sorted(rows, key=lambda r: (-r["weight_share_delta"], r["event_type"]))
    by_compression = sorted(
        rows, key=lambda r: (-r["weight_compression_mass"], -r["sample_count_before"], r["event_type"])
    )
    rare_candidates = [r for r in rows if r["sample_count_before"] <= max(1, total_before_count // 3)]
    rare_boost = sorted(
        rare_candidates or rows, key=lambda r: (-r["weight_share_delta"], r["event_type"])
    )[0]
    common_candidates = [r for r in rows if r["sample_count_before"] >= max(2, total_before_count // 3)]
    common_compressed = sorted(
        common_candidates or rows,
        key=lambda r: (-r["weight_compression_mass"], -r["sample_count_before"], r["event_type"]),
    )[0]

    skip_code_counts: dict[str, int] = defaultdict(int)
    for item in skipped_samples:
        skip_code_counts[item["reason_code"]] += 1

    report = {
        "metric_convention": {
            "weight_total_before": "全部有效样本按 稀有度×重复频次 计算、经组上限回缩前的原始权重之和",
            "weight_total_before_capped": "全部有效样本经重复组上限回缩后的权重之和",
            "weight_total_after": "去重索引中保留代表样本承载的组回缩总权重之和（采样归一化前）",
            "effective_sample_ratio": "去重后保留样本数 / 去重前有效样本数",
            "weight_share_delta": "去重后权重份额 - 去重前原始权重份额，正值表示相对提升",
        },
        "totals": {
            "valid_sample_count_before": int(total_before_count),
            "retained_sample_count_after": int(total_after_count),
            "removed_sample_count": int(total_before_count - total_after_count),
            "skipped_sample_count": int(len(skipped_samples)),
            "weight_total_before": r6(total_before_weight),
            "weight_total_after": r6(total_after_weight),
        },
        "by_event": rows,
        "rankings": {
            "weight_share_delta_desc": [
                {"event_type": r["event_type"], "weight_share_delta": r["weight_share_delta"]}
                for r in by_boost
            ],
            "weight_compression_mass_desc": [
                {
                    "event_type": r["event_type"],
                    "weight_compression_mass": r["weight_compression_mass"],
                    "weight_change_ratio": r["weight_change_ratio"],
                }
                for r in by_compression
            ],
        },
        "highlights": {
            "most_boosted_rare_event": {
                "event_type": rare_boost["event_type"],
                "metric": "weight_share_delta",
                "value": rare_boost["weight_share_delta"],
                "rarity_coefficient": rare_boost["rarity_coefficient"],
                "sample_count_before": rare_boost["sample_count_before"],
                "selection_rule": "在样本数最少的三分之一稀有事件候选中，权重份额提升最大者",
            },
            "most_compressed_common_event": {
                "event_type": common_compressed["event_type"],
                "metric": "weight_compression_mass",
                "value": common_compressed["weight_compression_mass"],
                "weight_change_ratio": common_compressed["weight_change_ratio"],
                "sample_count_before": common_compressed["sample_count_before"],
                "selection_rule": "在样本数最多的三分之一常见单证候选中，权重绝对压缩量最大者",
            },
        },
        "skipped_code_counts": dict(sorted(skip_code_counts.items())),
        "config_echo": {
            "similarity_threshold": config.similarity_threshold,
            "rarity_power": config.rarity_power,
            "duplicate_decay": config.duplicate_decay,
        },
    }
    return report


def render_markdown(report: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("# 理赔单证样本去重前后对比报告")
    lines.append("")
    totals = report["totals"]
    lines.append(
        f"- 去重前有效样本：**{totals['valid_sample_count_before']}** 条；"
        f"去重后保留：**{totals['retained_sample_count_after']}** 条；"
        f"剔除冗余：**{totals['removed_sample_count']}** 条；"
        f"跳过坏样本：**{totals['skipped_sample_count']}** 条。"
    )
    lines.append(
        f"- 权重总量（六位小数）：去重前原始 `{fmt6(totals['weight_total_before'])}` → "
        f"去重后 `{fmt6(totals['weight_total_after'])}`。"
    )
    h = report["highlights"]
    lines.append(
        f"- 权重提升最显著的稀有事件类型：**{h['most_boosted_rare_event']['event_type']}**"
        f"（份额变化 {fmt6(h['most_boosted_rare_event']['value'])}，"
        f"稀有度系数 {fmt6(h['most_boosted_rare_event']['rarity_coefficient'])}）。"
    )
    lines.append(
        f"- 被压缩最多的常见单证类型：**{h['most_compressed_common_event']['event_type']}**"
        f"（权重压缩量 {fmt6(h['most_compressed_common_event']['value'])}，"
        f"保留比例 {fmt6(h['most_compressed_common_event']['weight_change_ratio'])}）。"
    )
    lines.append("")
    lines.append("## 按事件类型分布对比")
    lines.append("")
    header = [
        "事件类型",
        "样本数(前)",
        "样本数(后)",
        "有效占比",
        "权重总量(前)",
        "权重总量(后)",
        "权重变化",
        "前份额",
        "后份额",
        "份额变化",
    ]
    lines.append("| " + " | ".join(header) + " |")
    lines.append("| " + " | ".join(["---"] * len(header)) + " |")
    for row in report["by_event"]:
        lines.append(
        "| {event} | {cb} | {ca} | {ratio} | {wb} | {wa} | {wd} | {sb} | {sa} | {sd} |".format(
                event=row["event_type"],
                cb=row["sample_count_before"],
                ca=row["sample_count_after"],
                ratio=fmt6(row["effective_sample_ratio"]),
                wb=fmt6(row["weight_total_before"]),
                wa=fmt6(row["weight_total_after"]),
                wd=fmt6(row["weight_delta"]),
                sb=fmt6(row["weight_share_before"]),
                sa=fmt6(row["weight_share_after"]),
                sd=fmt6(row["weight_share_delta"]),
            )
        )
    lines.append("")
    if report["skipped_code_counts"]:
        lines.append("## 跳过的坏样本原因码统计")
        lines.append("")
        for code, count in report["skipped_code_counts"].items():
            lines.append(f"- `{code}`: {count} 条")
        lines.append("")
    return "\n".join(lines)
