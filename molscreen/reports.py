from __future__ import annotations

from pathlib import Path
from typing import Any

from .errors import BusinessError, RECOMMENDATIONS
from .io_utils import write_json, write_text


def enrich_errors(errors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    enriched = []
    for item in errors:
        enriched.append(
            {
                **item,
                "recommendation": item.get("recommendation")
                or RECOMMENDATIONS.get(item.get("error_code", ""), "检查输入并人工复核。"),
            }
        )
    return enriched


def format_metrics(metrics: dict[str, Any]) -> str:
    if not metrics or metrics.get("n") in (None, 0):
        return "无有效样本"
    r2 = metrics.get("r2")
    r2_text = f"{r2:.4f}" if r2 is not None else "N/A"
    return (
        f"n={metrics['n']}, RMSE={metrics['rmse']:.4f}, "
        f"MAE={metrics['mae']:.4f}, R²={r2_text}"
    )


def screen_report_text(report: dict[str, Any]) -> str:
    normalisation = report["normalization"]
    candidates = normalisation["candidate_library"]
    labels = normalisation["labeled_set"]
    evaluation = report["model_evaluation"]
    predictions = report["candidate_predictions"]
    ranking = report["ranking"]
    uncertainty = predictions["uncertainty_distribution"]

    lines = [
        "分子候选虚拟筛选报告",
        "=" * 72,
        f"运行状态: {report['status']}",
        f"运行编号: {report['run_id']}",
        f"生成时间(UTC): {report['generated_at']}",
        f"数据指纹: {report['data_fingerprint']}",
        f"目标性质: {report['model']['target_name']} ({ranking['direction']})",
        "",
        "1. 结构规范化",
        f"  候选库: 读取 {candidates['total_read']}，成功 {candidates['success_count']}，"
        f"跳过 {candidates['skipped_count']}，唯一规范分子 {candidates['unique_normalized_molecule_count']}",
        f"  标注集: 读取 {labels['total_read']}，成功 {labels['success_count']}，"
        f"跳过 {labels['skipped_count']}",
        f"  候选重复组: {candidates['duplicate_group_count']}；"
        f"去盐行 {candidates['transforms']['salt_fragments_removed_rows']}；"
        f"互变异构改写 {candidates['transforms']['tautomer_changed_rows']}",
        f"  规范化错误码: {candidates['error_counts'] or '无'}",
        "",
        "2. 模型评估",
        f"  validation: {format_metrics(evaluation.get('validation', {}))}",
        f"  holdout:    {format_metrics(evaluation.get('holdout', {}))}",
        f"  集成成员: {report['model']['ensemble']['n_members']}；"
        f"OOB 残差标准差: {report['model']['ensemble']['oob_residual_std']:.4f}",
        "",
        "3. 候选预测与不确定性",
        f"  输入 {predictions['total_input']}；有效预测 {predictions['predicted_count']}；"
        f"跳过 {predictions['skipped_count']}；高风险 {predictions['high_risk_count']}",
        f"  不确定性: 中位数 {uncertainty['median']:.4f}，P90 {uncertainty['p90']:.4f}，"
        f"最大值 {uncertainty['max']:.4f}",
        "",
        "4. 筛选排序（综合分 = 方向化预测值 - 不确定性惩罚）",
        f"  方向={ranking['direction']}，阈值={ranking['threshold']}，"
        f"名额={ranking['top_k']}，惩罚系数={ranking['uncertainty_penalty']}",
        "  排名  分子ID                         预测值      不确定性    综合分      结果",
    ]
    for row in ranking["items"]:
        lines.append(
            f"  {row['rank']:>4}  {str(row['record_id'])[:30]:<30} "
            f"{row['prediction']:>10.4f}  {row['uncertainty']:>10.4f}  "
            f"{row['priority_score']:>10.4f}  {row['decision']}"
        )
    lines.extend(
        [
            "",
            "5. 入选名单",
            "  " + (", ".join(ranking["selected_ids"]) if ranking["selected_ids"] else "无"),
            "",
            "6. 排除/入选理由",
        ]
    )
    for row in ranking["items"]:
        lines.append(
            f"  [{row['decision_code']}] {row['record_id']}: {row['decision_reason']}"
        )
    if report.get("errors"):
        lines.extend(["", "7. 逐行错误"])
        for error in report["errors"]:
            lines.append(
                f"  [{error['error_code']}] {error['record_id']} "
                f"({error['stage']}): {error['message']}；建议: {error['recommendation']}"
            )
    if report.get("warnings"):
        lines.extend(["", "8. 警告摘要", f"  共 {len(report['warnings'])} 条；详见 JSON 报告。"])
    if report.get("recommendations"):
        lines.extend(["", "9. 处理建议"])
        for recommendation in report["recommendations"]:
            lines.append(f"  - {recommendation}")
    return "\n".join(lines)


def validation_report_text(report: dict[str, Any]) -> str:
    metrics = report["metrics"]
    ranking_eval = report["ranking_evaluation"]
    lines = [
        "独立校验报告（不重新训练，不使用校验随机种子）",
        "=" * 72,
        f"运行状态: {report['status']}",
        f"数据指纹: {report['data_fingerprint']}",
        f"模型指纹: {report['model']['sha256']}",
        f"目标性质: {report['model']['target_name']} ({report['model']['target_direction']})",
        f"预测误差: {format_metrics(metrics)}",
        f"高活性阈值: {report['activity_definition']['threshold']} "
        f"({report['activity_definition']['mode']})；真实高活性数: "
        f"{report['activity_definition']['high_activity_count']}",
        f"Top-K 命中率: {ranking_eval['ranking_hit_rate']}；"
        f"命中数 {ranking_eval['hit_count']} / Top-K {ranking_eval['top_k_effective']}；"
        f"真实高活性召回 {ranking_eval['recall_at_k']}",
        f"预测值与真实值 Spearman 相关: {ranking_eval['spearman_correlation']}",
        "",
        "逐分子结果:",
        "  排名  分子ID                         预测值      真实值      绝对误差    高活性",
    ]
    for row in report["molecules"]:
        lines.append(
            f"  {row['rank']:>4}  {str(row['record_id'])[:30]:<30} "
            f"{row['prediction']:>10.4f}  {row['actual']:>10.4f}  "
            f"{row['absolute_error']:>10.4f}  {str(row['high_activity']):>6}"
        )
    lines.extend(
        [
            "",
            f"Top-K 分子: {', '.join(ranking_eval['top_k_ids']) or '无'}",
            f"真实高活性分子: {', '.join(ranking_eval['true_high_activity_ids']) or '无'}",
        ]
    )
    if report.get("errors"):
        lines.extend(["", "错误:"])
        for error in report["errors"]:
            lines.append(
                f"  [{error['error_code']}] {error['record_id']}: {error['message']}"
            )
    return "\n".join(lines)


def write_failure_report(
    output_dir: str | Path,
    error: BusinessError,
    data_fingerprint: str | None = None,
    context: dict[str, Any] | None = None,
    report_type: str = "screening_run",
) -> dict[str, Any]:
    output = Path(output_dir)
    payload = {
        "schema_version": "1.0",
        "report_type": report_type,
        "status": "error",
        "data_fingerprint": data_fingerprint,
        "error_code": error.code,
        "error": error.to_dict(),
        "context": context or {},
    }
    write_json(output / "report.json", payload)
    write_json(output / "error_report.json", payload)
    if report_type == "independent_validation":
        write_json(output / "validation_report.json", payload)
        write_text(
            output / "validation_report.txt",
            "\n".join(
                [
                    "独立校验失败",
                    f"错误码: {error.code}",
                    f"信息: {error.message}",
                    f"处理建议: {error.recommendation}",
                ]
            ),
        )
    write_text(
        output / "error_report.txt",
        "\n".join(
            [
                "筛选运行失败",
                f"错误码: {error.code}",
                f"信息: {error.message}",
                f"处理建议: {error.recommendation}",
                f"数据指纹: {data_fingerprint}",
                f"详情: {error.details}",
            ]
        ),
    )
    write_text(
        output / "report.txt",
        "\n".join(
            [
                "筛选运行失败",
                f"错误码: {error.code}",
                f"信息: {error.message}",
                f"处理建议: {error.recommendation}",
            ]
        ),
    )
    return payload

