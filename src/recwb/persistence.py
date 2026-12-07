"""把评价流程的全部明细持久化为 CSV/JSON/JSONL 与中文 Markdown 报告。"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Iterable


QUARANTINE_FIELDS = ["code", "code_name", "source_file", "row_number",
                     "record_id", "reason", "raw_json"]

ASSOCIATION_FIELDS = [
    "student_id", "skill_id", "resource_id", "sources",
    "catalog_freq", "exposure_freq", "practice_freq", "frequency",
    "catalog_strength", "covers_steps", "exposure_first_ts", "exposure_last_ts",
]

SPLIT_FIELDS = [
    "student_id", "has_practice", "split_basis", "split_ts", "practice_count",
    "masked_practice_count", "masked_exposure_count", "masked_total",
    "masked_event_ids",
]

MASKED_FIELDS = ["event_kind", "event_id", "student_id", "skill_id",
                 "timestamp", "split_ts"]

SAMPLE_FIELDS = [
    "sample_id", "student_id", "skill_id", "track", "segment",
    "split_ts", "split_basis", "holdout_record_id", "holdout_timestamp",
    "target_steps_text", "skill_attempts", "train_practice_count_on_skill",
    "exposure_pre_count", "masked_practice_count", "masked_exposure_count",
    "masked_total", "loo_skill_cold",
]

CANDIDATE_FIELDS = [
    "sample_id", "student_id", "skill_id", "rank", "resource_id", "title",
    "resource_type", "heat_tier", "assoc_strength", "difficulty",
    "proficiency", "prof_fit", "topic_contribution", "prof_contribution",
    "heat_count_cut", "heat_norm", "heat_penalty", "heat_contribution",
    "score", "coverage_priority", "step_hit_count", "critical_hit",
    "step_hits", "in_recommended",
]

METRICS_FIELDS = [
    "sample_id", "student_id", "skill_id", "segment", "track",
    "target_heat_tier", "target_resource_id", "n_candidates", "k",
    "our_coverage_at_k", "our_critical_coverage_at_k",
    "our_full_target_coverage_at_k", "our_ndcg_at_k",
    "our_topk_ids", "our_top1_resource_id", "our_top1_heat_tier",
    "baseline_coverage_at_k", "baseline_critical_coverage_at_k",
    "baseline_full_target_coverage_at_k", "baseline_ndcg_at_k",
    "baseline_topk_ids",
]

STRATIFIED_FIELDS = [
    "ranker", "scope", "segment", "heat_tier", "n_samples",
    "coverage_mean", "coverage_ci_low", "coverage_ci_high",
    "ndcg_mean", "ndcg_ci_low", "ndcg_ci_high",
    "bootstrap_iterations", "bootstrap_seed",
]

TIER_REACH_FIELDS = [
    "heat_tier", "n_samples", "n_with_relevant_in_tier",
    "our_topk_hit", "our_tier_reach", "our_reach_ci_low", "our_reach_ci_high",
    "baseline_topk_hit", "baseline_tier_reach",
]

STUDENT_METRICS_FIELDS = [
    "student_id", "segment", "n_omission_skills",
    "our_coverage_mean", "our_critical_coverage_mean",
    "our_full_target_coverage_mean", "our_ndcg_mean",
    "baseline_coverage_mean", "baseline_ndcg_mean",
]

ATTRIBUTION_FIELDS = [
    "student_id", "skill_id", "skill_name", "segment", "track",
    "attempts", "omission_records", "critical_omission_records",
    "critical_omission_rate", "step_omission_density", "weakness_score",
    "omission_step_freq", "priority_order_in_student",
    "legacy_hot_topk_ids", "legacy_hot_gap_count", "legacy_hot_gap_steps",
    "workbench_topk_ids", "workbench_gap_count", "workbench_gap_steps",
    "attribution_reason",
]

PRIORITY_QUEUE_FIELDS = [
    "global_rank", "student_id", "skill_id", "skill_name", "segment",
    "weakness_score", "critical_omission_records", "legacy_hot_gap_count",
    "priority_reason",
]


def write_csv(path: str | Path, rows: Iterable[dict[str, Any]],
              fieldnames: list[str]) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({field: _csv_value(row.get(field, "")) for field in fieldnames})
    return target


def _csv_value(value: Any) -> Any:
    if isinstance(value, (list, tuple, set)):
        return ";".join(str(item) for item in value)
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return ""
    return value


def write_json(path: str | Path, obj: Any) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )
    return target


def write_jsonl(path: str | Path, items: Iterable[dict[str, Any]]) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8") as handle:
        for item in items:
            handle.write(json.dumps(item, ensure_ascii=False, sort_keys=False) + "\n")
    return target


def _fmt_pct(value: Any) -> str:
    try:
        return f"{float(value):.1%}"
    except (TypeError, ValueError):
        return str(value)


def build_report_markdown(payload: dict[str, Any]) -> str:
    config = payload["config"]
    validation = payload["validation_report"]
    stratified = payload["stratified"]
    tier_reach = payload["tier_reach"]
    attribution = payload["attribution"]
    queue = payload["priority_queue"]
    student_metrics = payload.get("student_metrics", [])
    comparison = payload.get("comparison")
    n_samples = len(payload["samples"])
    n_masked = sum(info["masked_total"] for info in payload["splits"].values())

    def strat_row(row: dict[str, Any]) -> str:
        return (
            f"| {row['ranker']} | {row['scope']} | {row['segment']} | {row['heat_tier']} "
            f"| {row['n_samples']} | {_fmt_pct(row['coverage_mean'])} "
            f"[{_fmt_pct(row['coverage_ci_low'])}, {_fmt_pct(row['coverage_ci_high'])}] "
            f"| {float(row['ndcg_mean']):.4f} "
            f"[{float(row['ndcg_ci_low']):.4f}, {float(row['ndcg_ci_high']):.4f}] |"
        )

    our_overall = next(r for r in stratified
                       if r["ranker"] == "our" and r["scope"] == "overall")
    base_overall = next(r for r in stratified
                        if r["ranker"] == "hot_baseline" and r["scope"] == "overall")
    lines: list[str] = []
    lines.append("# 学习资源推荐评价工作台 · 离线评价报告")
    lines.append("")
    lines.append(f"- 配置哈希：`{config.config_hash()}`；k={config.k}；"
                 f"权重 主题={config.w_topic} / 熟练度={config.w_prof} / 热度惩罚={config.w_heat}")
    lines.append(f"- 自助重采样：{config.bootstrap_iterations} 次，种子 {config.bootstrap_seed}，"
                 f"置信水平 {config.bootstrap_ci:.0%}（百分位区间）")
    lines.append(f"- 评价样本：{n_samples} 个（按学员×遗漏技能点）；"
                 f"切分点后屏蔽事件合计 {n_masked} 条")
    lines.append("")
    lines.append("## 一、数据解析与错误隔离")
    lines.append("")
    lines.append("| 文件 | 原始行 | 有效行 | 隔离行 |")
    lines.append("| --- | ---: | ---: | ---: |")
    for name, stats in validation["files"].items():
        lines.append(f"| `{name}` | {stats['rows']} | {stats['valid']} | "
                     f"{stats['rows'] - stats['valid']} |")
    lines.append("")
    if validation["quarantine_by_code"]:
        lines.append("隔离错误码分布：")
        lines.append("")
        lines.append("| 错误码 | 含义 | 条数 |")
        lines.append("| --- | --- | ---: |")
        from .errors import ERROR_CODES
        for code, count in sorted(validation["quarantine_by_code"].items()):
            lines.append(f"| `{code}` | {ERROR_CODES.get(code, '')} | {count} |")
        lines.append("")
    lines.append(f"关联表 `associations.csv` 共 {len(payload['associations'])} 条"
                 "（学员-技能点-资源，含 sources 与三类频次）。")
    lines.append("")
    lines.append("## 二、总体评价（内嵌真值对照）")
    lines.append("")
    lines.append("| 排序方案 | 遗漏技能点覆盖率@k | 覆盖率95%区间 | NDCG@k | NDCG95%区间 |")
    lines.append("| --- | ---: | --- | ---: | --- |")
    lines.append(
        f"| 本工作台（覆盖约束+个性化+热度惩罚） | {_fmt_pct(our_overall['coverage_mean'])} "
        f"| [{_fmt_pct(our_overall['coverage_ci_low'])}, {_fmt_pct(our_overall['coverage_ci_high'])}] "
        f"| {float(our_overall['ndcg_mean']):.4f} "
        f"| [{float(our_overall['ndcg_ci_low']):.4f}, {float(our_overall['ndcg_ci_high']):.4f}] |"
    )
    lines.append(
        f"| 旧热门推送基线（仅观看热度） | {_fmt_pct(base_overall['coverage_mean'])} "
        f"| [{_fmt_pct(base_overall['coverage_ci_low'])}, {_fmt_pct(base_overall['coverage_ci_high'])}] "
        f"| {float(base_overall['ndcg_mean']):.4f} "
        f"| [{float(base_overall['ndcg_ci_low']):.4f}, {float(base_overall['ndcg_ci_high']):.4f}] |"
    )
    lines.append("")
    lines.append("## 三、分层指标（冷启动 × 资源热度长尾）")
    lines.append("")
    lines.append("| 方案 | 作用域 | 学员层 | 热度层 | 样本数 | 覆盖率（95%自助区间） | NDCG@k（95%自助区间） |")
    lines.append("| --- | --- | --- | --- | ---: | --- | --- |")
    for row in stratified:
        lines.append(strat_row(row))
    lines.append("")
    lines.append("### 热度层触达（该层存在真值相关资源时，Top-k 命中该层资源的比例）")
    lines.append("")
    lines.append("| 热度层 | 样本总数 | 该层有相关资源样本 | 我方Top-k命中 | 我方触达率 | 95%区间 | 基线命中 | 基线触达率 |")
    lines.append("| --- | ---: | ---: | ---: | ---: | --- | ---: | ---: |")
    for row in tier_reach:
        ci = (f"[{_fmt_pct(row['our_reach_ci_low'])}, {_fmt_pct(row['our_reach_ci_high'])}]"
              if row["our_reach_ci_low"] != "" else "—")
        lines.append(
            f"| {row['heat_tier']} | {row['n_samples']} | {row['n_with_relevant_in_tier']} "
            f"| {row['our_topk_hit']} | {_fmt_pct(row['our_tier_reach'])} | {ci} "
            f"| {row['baseline_topk_hit']} | {_fmt_pct(row['baseline_tier_reach'])} |"
        )
    lines.append("")
    if student_metrics:
        lines.append("### 学员级指标（每位学员全部遗漏技能点的均值）")
        lines.append("")
        lines.append("| 学员 | 学员层 | 遗漏技能点数 | 我方覆盖率 | 我方关键步骤覆盖 | 我方NDCG | 基线覆盖率 | 基线NDCG |")
        lines.append("| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |")
        for row in student_metrics:
            lines.append(
                f"| `{row['student_id']}` | {row['segment']} | {row['n_omission_skills']} "
                f"| {_fmt_pct(row['our_coverage_mean'])} "
                f"| {_fmt_pct(row['our_critical_coverage_mean'])} "
                f"| {float(row['our_ndcg_mean']):.4f} "
                f"| {_fmt_pct(row['baseline_coverage_mean'])} "
                f"| {float(row['baseline_ndcg_mean']):.4f} |"
            )
        lines.append("")
    lines.append("## 四、薄弱技能点归因与优先补练队列（前 12 项）")
    lines.append("")
    lines.append("| 全局序 | 学员 | 技能点 | 学员层 | 薄弱得分 | 关键遗漏次数 | 旧热门缺口(步) | 学员内优先序 |")
    lines.append("| ---: | --- | --- | --- | ---: | ---: | ---: | ---: |")
    for row in queue[:12]:
        attr = next(a for a in attribution
                    if a["student_id"] == row["student_id"] and a["skill_id"] == row["skill_id"])
        lines.append(
            f"| {row['global_rank']} | `{row['student_id']}` | {row['skill_name']} "
            f"(`{row['skill_id']}`) | {row['segment']} | {row['weakness_score']:.3f} "
            f"| {row['critical_omission_records']} | {row['legacy_hot_gap_count']} "
            f"| #{attr['priority_order_in_student']} |"
        )
    lines.append("")
    lines.append("归因明细与完整理由见 `attribution.csv`；逐条推荐得分构成与依据见 "
                 "`candidate_scores.csv` 与 `recommendation_evidence.jsonl`。")
    lines.append("")
    lines.append("## 五、可复现核对")
    lines.append("")
    if comparison is None:
        lines.append("本次为单次运行；可使用 `python -m recwb.cli compare --a <历史运行> --b <本次运行>` "
                     "或 `python -m recwb.cli reproduce` 做逐项一致性核对。")
    elif comparison.get("identical"):
        lines.append(
            f"两次运行逐项一致：核对排序序列 {comparison['ranking_samples_compared']} 个样本、"
            f"分层指标 {comparison['stratified_rows_compared']} 行、"
            f"样本指标 {comparison['sample_metrics_rows_compared']} 行、"
            f"归因明细 {comparison['attribution_rows_compared']} 行；漂移条目 0。"
        )
    else:
        lines.append(f"发现漂移 {len(comparison.get('drift_entries', []))} 条，详见 "
                     "`comparison_report.json` 与 `detail_comparison.csv`。")
    lines.append("")
    lines.append("## 六、产物清单")
    lines.append("")
    for name in [
        "config.snapshot.json", "input_manifest.json", "validation_report.json", "quarantine.csv",
        "associations.csv", "split_manifest.csv", "masked_events.csv", "sample_manifest.csv",
        "candidate_scores.csv", "recommendation_evidence.jsonl", "sample_metrics.csv",
        "student_metrics.csv", "metrics_stratified.csv", "tier_reach.csv",
        "attribution.csv", "priority_queue.csv",
        "run_summary.json",
    ]:
        lines.append(f"- `{name}`")
    lines.append("")
    return "\n".join(lines)
