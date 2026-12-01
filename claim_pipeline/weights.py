"""事件稀有度、重复频次权重与重复组上限回缩。

权重模型（在原始样本空间计算，过程全部留痕）：
- 事件 e 的样本数 n_e、有效样本总数 N；
- 稀有度系数 R_e = (N / n_e) ** rarity_power，常见单证 R_e 接近 1，稀有事件显著增大；
- 样本所属组大小 g（独立样本 g=1），重复频次因子 D(g) = g ** (-duplicate_decay)，
  默认 sqrt 衰减（decay=0.5），即重复越多单样本基础权重越低但不被完全抹除；
- 单样本原始权重 w_raw = R_e * D(g)；
- 组（或混合标签组内的同一事件子组）原始总权重若超过该事件独立样本权重上限
  cap_e = R_e（g=1 时的权重），则按比例回缩：
  w_cap = w_raw * min(1, cap_e / sum(w_raw))。
  组内原始权重相等时，回缩后每个样本恰好为 cap_e / g，即按组内样本数均等回缩。
- 去重索引中代表样本承载“整个组回缩后的总权重” training_weight，
  再归一化为总和 1 的 sampling_weight 供采样使用。
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from .validation import SamplingConfig

EPS = 1e-12


def compute_event_stats(valid_samples: list[dict[str, Any]]) -> dict[str, Any]:
    counts: dict[str, int] = defaultdict(int)
    for sample in valid_samples:
        counts[sample["event_type"]] += 1
    total = len(valid_samples)
    stats: dict[str, dict[str, Any]] = {}
    for event_type, count in counts.items():
        stats[event_type] = {
            "sample_count": count,
            "proportion": count / total if total else 0.0,
            "rarity_coefficient": total / count if count else 0.0,
        }
    return {"total": total, "events": stats}


def assign_weights(
    valid_samples: list[dict[str, Any]],
    groups: list[dict[str, Any]],
    event_stats: dict[str, Any],
    config: SamplingConfig,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """计算每个原始样本的权重记录，以及去重索引（保留代表样本）行。

    返回 (weight_table, dedup_index_rows)。
    """
    rarity_raw = {
        event: stats["rarity_coefficient"] ** config.rarity_power
        for event, stats in event_stats["events"].items()
    }

    sample_by_id = {s["sample_id"]: s for s in valid_samples}
    weight_records: dict[str, dict[str, Any]] = {}
    group_weight_summaries: dict[str, dict[str, Any]] = {}
    dedup_rows: list[dict[str, Any]] = []

    for group in groups:
        group_id = group["group_id"]
        group_size = group["sample_count"]
        decay = config.duplicate_decay
        duplicate_factor = group_size ** (-decay)

        # 按事件子组分别执行上限约束（正常数据一个组只含一个事件类型）
        event_members: dict[str, list[str]] = defaultdict(list)
        for member in group["members"]:
            event_members[member["event_type"]].append(member["sample_id"])

        group_raw_total = 0.0
        group_capped_total = 0.0
        retraction_factors: dict[str, float] = {}
        subgroup_details: dict[str, dict[str, Any]] = {}

        for event_type, member_ids in event_members.items():
            cap = float(rarity_raw[event_type])  # 同事件独立样本（g=1）权重上限
            per_raw = cap * duplicate_factor
            raw_sum = per_raw * len(member_ids)
            if raw_sum > cap + EPS:
                factor = cap / raw_sum
                exceeded = True
            else:
                factor = 1.0
                exceeded = False
            capped_per = per_raw * factor
            capped_sum = capped_per * len(member_ids)

            retraction_factors[event_type] = factor
            subgroup_details[event_type] = {
                "cap": cap,
                "raw_total": raw_sum,
                "retraction_factor": factor,
                "capped_total": capped_sum,
                "cap_exceeded": exceeded,
            }
            group_raw_total += raw_sum
            group_capped_total += capped_sum

            for sample_id in member_ids:
                weight_records[sample_id] = {
                    "sample_id": sample_id,
                    "event_type": event_type,
                    "source_doc_id": sample_by_id[sample_id]["source_doc_id"],
                    "group_id": group_id,
                    "group_size": group_size,
                    "is_representative": sample_id == group["representative_id"],
                    "rarity_coefficient": rarity_raw[event_type],
                    "duplicate_frequency": group_size,
                    "duplicate_factor": duplicate_factor,
                    "raw_weight": per_raw,
                    "cap_limit": cap,
                    "retraction_factor": factor,
                    "capped_weight": capped_per,
                }

        primary_event = group["event_type"]
        primary_detail = subgroup_details[primary_event]
        group_weight_summaries[group_id] = {
            "group_id": group_id,
            "event_type": primary_event,
            "group_size": group_size,
            "cap_limit": primary_detail["cap"],
            "raw_total_weight": group_raw_total,
            "retraction_factor": primary_detail["retraction_factor"],
            "capped_total_weight": group_capped_total,
            "cap_exceeded": any(d["cap_exceeded"] for d in subgroup_details.values()),
            "subgroups": subgroup_details,
        }

        rep_id = group["representative_id"]
        rep_record = weight_records[rep_id]
        dedup_rows.append(
            {
                "sample_id": rep_id,
                "event_type": primary_event,
                "is_representative": True,
                "group_id": group_id,
                "group_kind": group["group_kind"],
                "group_size": group_size,
                "source_doc_id": sample_by_id[rep_id]["source_doc_id"],
                "source_doc_count": group["source_doc_count"],
                "rarity_coefficient": rarity_raw[primary_event],
                "duplicate_frequency": group_size,
                "training_weight": group_capped_total,
                "representative_capped_weight": rep_record["capped_weight"],
                "cap_limit": primary_detail["cap"],
                "retraction_factor": primary_detail["retraction_factor"],
            }
        )

    # 归一化：去重后保留样本（代表 / 独立样本）的训练权重总和为 1
    weight_sum = sum(row["training_weight"] for row in dedup_rows)
    for row in dedup_rows:
        row["sampling_weight"] = row["training_weight"] / weight_sum if weight_sum > 0 else 0.0

    weight_table = [weight_records[s["sample_id"]] for s in valid_samples]
    return weight_table, dedup_rows, group_weight_summaries
