from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from .io import write_csv_rows, write_json


def sanitize(value: Any) -> Any:
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(key): sanitize(child) for key, child in value.items()}
    if isinstance(value, (list, tuple)):
        return [sanitize(child) for child in value]
    return value


def _fmt(value: Any, suffix: str = "") -> str:
    if value is None:
        return "不可达/未定义"
    if isinstance(value, float):
        return f"{value:.3f}{suffix}"
    return f"{value}{suffix}"


def summary_markdown(ledger: dict[str, Any]) -> str:
    validation = ledger["validation"]
    demand = ledger["demand_estimation"]
    simulation = ledger["simulation"]
    staffing = ledger["minimum_staffing"]
    gaps = ledger["gap_register"]
    sensitivity = ledger["sensitivity"]
    reference = ledger["reference_validation"]
    lines = [
        "# 酒店旺季容量账目摘要",
        "",
        f"- 运行指纹：`{ledger['run_fingerprint']}`",
        f"- 请求记录：{validation['request_records']} 条，接受 {validation['accepted_requests']}，拒绝 {validation['rejected_records']}",
        f"- 班次记录：{validation['shift_records']} 条，有效 {validation['valid_shifts']}",
        f"- 输入校验：{'通过' if validation['valid'] else '存在拒绝项，详见 rejections.csv'}",
        "",
        "## 方法判定",
    ]
    for category, data in demand["categories"].items():
        lines.append(
            f"- {data['display_name']}（{category}）："
            f"{data['method_decision']}；"
            f"到达检验 p={_fmt(data['interarrival_minutes']['ks_exponential']['p_value'])}，"
            f"服务检验 p={_fmt(data['service_time']['ks_exponential']['p_value'])}"
        )
    lines.extend(["", "## 当前配置等待时延（高峰窗口，离散事件仿真）"])
    for category, metrics in simulation["categories"].items():
        lines.append(
            f"- {category}：请求 {metrics['requests']}，均值 {_fmt(metrics['mean_wait_minutes'], ' 分钟')}，"
            f"P50 {_fmt(metrics['wait_quantiles_minutes']['p50'], ' 分钟')}，"
            f"P90 {_fmt(metrics['wait_quantiles_minutes']['p90'], ' 分钟')}，"
            f"P95 {_fmt(metrics['wait_quantiles_minutes']['p95'], ' 分钟')}，"
            f"SLA {_fmt(metrics['sla_attainment'], '')} / 目标 {metrics['sla_target']:.0%}"
        )
    lines.extend(["", "## Erlang C 交叉近似"])
    if not ledger["analytic"]["categories"]:
        lines.append("- 没有类别同时通过两项指数性检验，因此不生成解析结果。")
    for category, metrics in ledger["analytic"]["categories"].items():
        lines.append(
            f"- {category}：等待概率 {_fmt(metrics['wait_probability'])}，"
            f"P95 {_fmt(metrics['wait_quantiles_minutes']['p95'], ' 分钟')}，"
            f"SLA {_fmt(metrics['sla_attainment'])}，"
            f"所需有效坐席 {_fmt(metrics['required_effective_servers'])}"
        )
    for item in ledger["analytic"]["not_applicable"]:
        lines.append(f"- {item['category']}：不适用（{item['reason']}）")
    lines.extend(["", "## 最小增配"])
    if staffing["status"] == "feasible":
        additions = [
            f"{shift_id}+{value}"
            for shift_id, value in staffing["recommended_additions_per_shift"].items()
            if value
        ]
        lines.append(
            f"- 最小总增配：{staffing['minimum_total_additions']} 人；"
            f"建议：{', '.join(additions) if additions else '无需增配'}"
        )
        lines.append(
            f"- 推荐总人数：{staffing['current_total_headcount']} -> "
            f"{staffing['recommended_total_headcount']}"
        )
    elif staffing["status"] == "unreachable_within_cap":
        lines.append(
            f"- 在上限 {staffing['max_total_additions']} 人内不可达；"
            f"仍不达标类别：{staffing['unreachable_categories']}"
        )
    else:
        lines.append(
            "- 精确搜索预算耗尽，尚未证明上限内不可达；"
            f"当前不达标类别：{staffing['unreachable_categories']}"
        )
    lines.extend(["", "## 缺口排序"])
    top = gaps.get("largest_gap_bucket")
    if top:
        lines.append(
            f"- 最大缺口：{top['category']} @ {top['bucket_start']}，"
            f"超标 {top['wait_violation_count']}/{top['arrivals']}，"
            f"方向性坐席差 {_fmt(top['required_vs_existing_agent_gap'])}，"
            f"涉及班次 {', '.join(top['involved_shifts'])}，优先级 {top['priority']}"
        )
    else:
        lines.append("- 高峰窗口没有可统计的类别×时段缺口。")
    lines.extend(["", "## 到达率敏感性"])
    lines.append(f"- 热点类别：{', '.join(sensitivity['hot_categories']) or '无'}")
    sensitive = sensitivity.get("most_sensitive_categories") or [
        sensitivity.get("most_sensitive_category")
    ]
    lines.append(
        f"- 对到达率波动最敏感：{', '.join(item for item in sensitive if item)}"
        + ("（席位需求变化同幅）" if len(sensitive) > 1 else "")
    )
    for category, knee in sensitivity["knees"].items():
        lines.append(f"- {category}：{knee['statement']}")
    lines.extend(["", "## 独立参考校验"])
    lines.append(
        f"- 参考仿真与主仿真：{'一致' if reference['passed'] else '存在差异，详见 reference_validation.json'}"
    )
    lines.append(
        f"- 等待分位阈值：{reference['wait_tolerance_minutes']} 分钟；"
        f"最小坐席一致性：{'通过' if reference['minimum_staffing_comparison']['passed'] else '失败'}"
    )
    return "\n".join(lines) + "\n"


def write_reports(output_dir: str | Path, ledger: dict[str, Any]) -> dict[str, str]:
    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True)
    clean = sanitize(ledger)
    paths = {
        "ledger": str(root / "capacity_ledger.json"),
        "rejections": str(root / "rejections.csv"),
        "wait_metrics": str(root / "wait_metrics.csv"),
        "analytic_metrics": str(root / "analytic_metrics.csv"),
        "staffing": str(root / "staffing_recommendations.csv"),
        "gaps": str(root / "gap_register.csv"),
        "sensitivity": str(root / "sensitivity_curve.csv"),
        "reference": str(root / "reference_validation.json"),
        "summary": str(root / "summary.md"),
    }
    write_json(paths["ledger"], clean)
    write_json(paths["reference"], clean["reference_validation"])

    rejection_rows = []
    for item in clean["rejections"]:
        rejection_rows.append(
            {
                "source": item["source"],
                "record_id": item["record_id"],
                "source_index": item["source_index"],
                "reason_code": item["reason_code"],
                "reason": item["reason"],
                "record": item["record"],
            }
        )
    write_csv_rows(paths["rejections"], rejection_rows)

    wait_rows = []
    for category, metrics in clean["simulation"]["categories"].items():
        wait_rows.append(
            {
                "category": category,
                "requests": metrics["requests"],
                "unresolved_requests": metrics["unresolved_requests"],
                "mean_wait_minutes": metrics["mean_wait_minutes"],
                "max_wait_minutes": metrics["max_wait_minutes"],
                "p50_wait_minutes": metrics["wait_quantiles_minutes"]["p50"],
                "p90_wait_minutes": metrics["wait_quantiles_minutes"]["p90"],
                "p95_wait_minutes": metrics["wait_quantiles_minutes"]["p95"],
                "sla_wait_minutes": metrics["sla_wait_minutes"],
                "sla_target": metrics["sla_target"],
                "sla_attainment": metrics["sla_attainment"],
                "sla_met": metrics["sla_met"],
            }
        )
    write_csv_rows(paths["wait_metrics"], wait_rows)

    analytic_rows = []
    for category, metrics in clean["analytic"]["categories"].items():
        analytic_rows.append(
            {
                "category": category,
                "arrival_rate_per_hour": metrics["arrival_rate_per_hour"],
                "mean_service_minutes": metrics["mean_service_minutes"],
                "offered_load_erlangs": metrics["offered_load_erlangs"],
                "effective_servers": metrics["effective_servers"],
                "wait_probability": metrics["wait_probability"],
                "mean_wait_minutes": metrics["mean_wait_minutes"],
                "p50_wait_minutes": metrics["wait_quantiles_minutes"]["p50"],
                "p90_wait_minutes": metrics["wait_quantiles_minutes"]["p90"],
                "p95_wait_minutes": metrics["wait_quantiles_minutes"]["p95"],
                "sla_attainment": metrics["sla_attainment"],
                "required_effective_servers": metrics["required_effective_servers"],
                "required_total_seat_equivalent": metrics[
                    "required_total_seat_equivalent"
                ],
            }
        )
    write_csv_rows(paths["analytic_metrics"], analytic_rows)

    staffing_rows = clean["minimum_staffing"]["recommended_shifts"]
    write_csv_rows(paths["staffing"], staffing_rows)
    write_csv_rows(paths["gaps"], clean["gap_register"]["rows"])

    sensitivity_rows = []
    for category, rows in clean["sensitivity"]["curves"].items():
        for row in rows:
            sensitivity_rows.append(
                {
                    "category": category,
                    "rate_multiplier": row["rate_multiplier"],
                    "realized_arrival_rate_per_hour": row[
                        "realized_arrival_rate_per_hour"
                    ],
                    "status": row["status"],
                    "required_additional_seats": row["required_additional_seats"],
                    "recommended_total_headcount": row[
                        "recommended_total_headcount"
                    ],
                    "all_targets_met": row["all_targets_met"],
                    "sla_attainment_by_category": row[
                        "sla_attainment_by_category"
                    ],
                }
            )
    write_csv_rows(paths["sensitivity"], sensitivity_rows)
    (root / "summary.md").write_text(
        summary_markdown(clean), encoding="utf-8"
    )
    return paths
