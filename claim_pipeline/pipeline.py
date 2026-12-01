"""流水线编排：清单 + 配置 -> 完整体检结果。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from . import SCHEMA_VERSION
from .errors import BusinessError, E_DIM, E_EMPTY_DATASET
from .grouping import build_groups
from .io_utils import write_csv, write_json
from .report import build_comparison_report, render_markdown
from .sampling import build_sampling_plan
from .similarity import cosine_similarity_matrix
from .validation import SamplingConfig, clean_samples, normalize_config
from .weights import assign_weights


def analyze(
    manifest: dict[str, Any] | list[Any],
    config: dict[str, Any] | SamplingConfig | None = None,
    *,
    manifest_path: str | None = None,
    config_path: str | None = None,
) -> dict[str, Any]:
    """执行一次完整样本体检。纯函数式核心：相同 manifest + config 必然得到相同结果。"""
    cfg = config if isinstance(config, SamplingConfig) else normalize_config(config)

    valid_samples, skipped_samples, expected_dim = clean_samples(manifest, cfg)

    if not valid_samples:
        # 整批没有可用样本：若跳过原因集中在某类错误，返回对应业务码
        codes = {item["reason_code"] for item in skipped_samples}
        if codes == {E_LABEL}:
            raise BusinessError(E_LABEL, "全部样本的事件类型标签均为空，无有效样本")
        if codes <= {E_DIM, "E_SAMPLE_ID"}:
            raise BusinessError(E_DIM, "全部样本向量维度非法或不一致，无有效样本")
        raise BusinessError(E_EMPTY_DATASET, "样本清单中没有任何有效样本")

    vectors = np.stack([sample["vector"] for sample in valid_samples], axis=0)
    sim_matrix = cosine_similarity_matrix(vectors)

    groups = build_groups(valid_samples, sim_matrix, cfg.similarity_threshold)

    from .weights import compute_event_stats

    event_stats = compute_event_stats(valid_samples)
    weight_table, dedup_index, group_weight_summaries = assign_weights(
        valid_samples, groups, event_stats, cfg
    )

    sampling_plan = build_sampling_plan(dedup_index, cfg)
    report = build_comparison_report(
        valid_samples, skipped_samples, groups, weight_table, dedup_index, cfg
    )

    retained_ids = {row["sample_id"] for row in dedup_index}
    removed_samples: list[dict[str, Any]] = []
    for group in groups:
        if not group["is_duplicate_group"]:
            continue
        rep_id = group["representative_id"]
        weight_by_id = {row["sample_id"]: row for row in weight_table}
        for member_id in group["redundant_sample_ids"]:
            wrow = weight_by_id[member_id]
            removed_samples.append(
                {
                    "sample_id": member_id,
                    "event_type": wrow["event_type"],
                    "source_doc_id": wrow["source_doc_id"],
                    "group_id": group["group_id"],
                    "representative_id": rep_id,
                    "reason": "redundant_near_duplicate",
                    "reason_detail": (
                        f"与代表样本同组（组大小 {group['sample_count']}，"
                        f"组内最小余弦 {group['pairwise_min_cosine']}）"
                    ),
                    "group_size": group["sample_count"],
                    "capped_weight": round(wrow["capped_weight"], 10),
                }
            )
    removed_samples.sort(key=lambda r: (r["group_id"], r["sample_id"]))

    duplicate_groups = [g for g in groups if g["is_duplicate_group"]]
    independent_samples = [
        {
            "group_id": g["group_id"],
            "sample_id": g["representative_id"],
            "event_type": g["event_type"],
            "source_doc_id": g["source_doc_ids"][0] if g["source_doc_ids"] else "",
            "vector_norm": g["representative_metrics"]["vector_norm"],
            "training_weight": next(
                row["training_weight"] for row in dedup_index if row["sample_id"] == g["representative_id"]
            ),
            "sampling_weight": next(
                row["sampling_weight"] for row in dedup_index if row["sample_id"] == g["representative_id"]
            ),
        }
        for g in groups
        if not g["is_duplicate_group"]
    ]

    # 权重表补充归一化份额（在全部原始样本的 capped_weight 总和上）
    capped_sum = sum(row["capped_weight"] for row in weight_table)
    for row in weight_table:
        row["capped_weight_share"] = (
            row["capped_weight"] / capped_sum if capped_sum > 0 else 0.0
        )

    result = {
        "ok": True,
        "schema_version": SCHEMA_VERSION,
        "params": {
            "manifest_path": manifest_path,
            "config_path": config_path,
            **cfg.to_echo(),
            "expected_vector_dim": expected_dim,
        },
        "summary": {
            "total_records": len(valid_samples) + len(skipped_samples),
            "valid_samples": len(valid_samples),
            "skipped_samples": len(skipped_samples),
            "event_type_count": len(event_stats["events"]),
            "event_types": sorted(event_stats["events"]),
            "group_count_total": len(groups),
            "duplicate_group_count": len(duplicate_groups),
            "independent_sample_count": len(independent_samples),
            "retained_samples": len(dedup_index),
            "removed_samples": len(removed_samples),
            "sampling_total_draws": sampling_plan["total_draws"],
        },
        "event_stats": {
            event: {
                "sample_count": info["sample_count"],
                "proportion": round(info["proportion"], 6),
                "rarity_coefficient": round(info["rarity_coefficient"], 6),
            }
            for event, info in sorted(event_stats["events"].items())
        },
        "skipped_samples": skipped_samples,
        "duplicate_groups": [_public_group(g, group_weight_summaries) for g in duplicate_groups],
        "all_groups": [_public_group(g, group_weight_summaries) for g in groups],
        "independent_samples": independent_samples,
        "dedup_index": [_public_index_row(row) for row in dedup_index],
        "removed_samples": removed_samples,
        "weight_table": weight_table,
        "group_weight_summaries": list(group_weight_summaries.values()),
        "comparison_report": report,
        "sampling_plan": sampling_plan,
    }
    for index, row in enumerate(result["dedup_index"], start=1):
        row["row_index"] = index
    return result


def _public_group(group: dict[str, Any], summaries: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """去掉内部 numpy 中心向量，输出可 JSON 序列化的组视图。"""
    public = {k: v for k, v in group.items() if not k.startswith("_")}
    public["weight_summary"] = summaries[group["group_id"]]
    return public


def _public_index_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "row_index": None,  # 由导出阶段按顺序填充
        "sample_id": row["sample_id"],
        "event_type": row["event_type"],
        "is_representative": row["is_representative"],
        "group_id": row["group_id"],
        "group_kind": row["group_kind"],
        "group_size": row["group_size"],
        "source_doc_id": row["source_doc_id"],
        "source_doc_count": row["source_doc_count"],
        "rarity_coefficient": round(row["rarity_coefficient"], 6),
        "weight": round(row["training_weight"], 10),
        "training_weight": row["training_weight"],
        "representative_capped_weight": round(row["representative_capped_weight"], 10),
        "sampling_weight": row["sampling_weight"],
        "sampling_weight_6dp": round(row["sampling_weight"], 6),
    }


def export_result(result: dict[str, Any], outdir: str | Path) -> dict[str, Path]:
    """把完整结果与各业务表落盘到输出目录，返回产物路径映射。"""
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    paths: dict[str, Path] = {}

    paths["result"] = write_json(out / "result.json", result)
    paths["duplicate_groups"] = write_json(out / "duplicate_groups.json", result["duplicate_groups"])
    paths["all_groups"] = write_json(out / "all_groups.json", result["all_groups"])
    paths["dedup_index"] = write_json(out / "dedup_index.json", result["dedup_index"])
    paths["weight_table"] = write_json(out / "weight_table.json", result["weight_table"])
    paths["removed_samples"] = write_json(out / "removed_samples.json", result["removed_samples"])
    paths["skipped_samples"] = write_json(out / "skipped_samples.json", result["skipped_samples"])
    paths["comparison_report"] = write_json(
        out / "comparison_report.json", result["comparison_report"]
    )
    paths["sampling_plan"] = write_json(out / "sampling_plan.json", result["sampling_plan"])
    paths["independent_samples"] = write_json(
        out / "independent_samples.json", result["independent_samples"]
    )

    index_rows = []
    for idx, row in enumerate(result["dedup_index"], start=1):
        public = dict(row)
        public["row_index"] = idx
        index_rows.append(public)
    paths["dedup_index_csv"] = write_csv(
        out / "dedup_index.csv",
        index_rows,
        [
            "row_index",
            "sample_id",
            "event_type",
            "is_representative",
            "group_id",
            "group_kind",
            "group_size",
            "source_doc_id",
            "source_doc_count",
            "rarity_coefficient",
            "weight",
            "representative_capped_weight",
            "sampling_weight_6dp",
        ],
    )

    paths["weight_table_csv"] = write_csv(
        out / "weight_table.csv",
        result["weight_table"],
        [
            "sample_id",
            "event_type",
            "source_doc_id",
            "group_id",
            "group_size",
            "is_representative",
            "rarity_coefficient",
            "duplicate_frequency",
            "duplicate_factor",
            "raw_weight",
            "cap_limit",
            "retraction_factor",
            "capped_weight",
            "capped_weight_share",
        ],
    )

    paths["removed_samples_csv"] = write_csv(
        out / "removed_samples.csv",
        result["removed_samples"],
        [
            "sample_id",
            "event_type",
            "source_doc_id",
            "group_id",
            "representative_id",
            "reason",
            "group_size",
            "capped_weight",
            "reason_detail",
        ],
    )

    report_md = render_markdown(result["comparison_report"])
    md_path = out / "comparison_report.md"
    md_path.write_text(report_md, encoding="utf-8")
    paths["comparison_report_md"] = md_path

    # 采样批次清单单独导出为 CSV，方便训练侧直接读取
    batch_rows = []
    freq = result["sampling_plan"]["sampling_frequency"]
    for batch in result["sampling_plan"]["batches"]:
        for position, sample_id in enumerate(batch["sample_ids"], start=1):
            batch_rows.append(
                {
                    "batch_index": batch["batch_index"],
                    "position": position,
                    "sample_id": sample_id,
                    "batch_size": result["sampling_plan"]["batch_size"],
                }
            )
    paths["sampling_batches_csv"] = write_csv(out / "sampling_batches.csv", batch_rows, [
        "batch_index",
        "position",
        "sample_id",
        "batch_size",
    ])
    freq_rows = [
        {"sample_id": sid, "sampling_frequency": count, "expected_probability_12dp": result["sampling_plan"]["expected_probability"][sid]}
        for sid, count in sorted(freq.items())
    ]
    paths["sampling_frequency_csv"] = write_csv(out / "sampling_frequency.csv", freq_rows, [
        "sample_id",
        "sampling_frequency",
        "expected_probability_12dp",
    ])
    return paths
