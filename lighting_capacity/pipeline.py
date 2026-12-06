"""End-to-end analysis and persistent export."""

from __future__ import annotations

import csv
import copy
import json
from pathlib import Path
from typing import Any

from .audit import build_audit_view
from .constants import DIMENSIONS
from .decision import decide_capacity
from .fitting import fit_dimensions
from .generator import dimension_gap_minutes, generate_dataset
from .ingest import aggregate_reports
from .risk import assess_risk
from .utils import (
    load_json,
    parse_datetime,
    sha256_file,
    sha256_json,
    write_json,
)


def _load_dimension_gaps(
    data_dir: Path, config: dict[str, Any]
) -> dict[str, list[int]]:
    path = data_dir / "dimension_telemetry_gaps.json"
    if path.exists():
        return {
            key: [int(value) for value in values]
            for key, values in load_json(path).get("gaps", {}).items()
        }
    return dimension_gap_minutes(config)


def _write_csv(path: Path, rows: list[dict[str, Any]], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _write_curves_csv(path: Path, capacity: dict[str, Any]) -> None:
    rows: list[dict[str, Any]] = []
    for dimension in capacity["dimensions"]:
        for curve in dimension["curves"]:
            largest = curve["fit_residuals"]["largest_intervals"][0]
            rows.append(
                {
                    "curve_id": curve["curve_id"],
                    "dimension": curve["capacity_dimension"],
                    "metric": curve["metric"],
                    "knee_fit": curve["knee"]["fit_primary"],
                    "saturation_estimate": curve["knee"]["saturation_estimate"],
                    "ci_low": curve["knee"]["confidence_interval_95_profile"][0],
                    "ci_high": curve["knee"]["confidence_interval_95_profile"][1],
                    "linear_intercept": curve["segments"]["linear"]["intercept"],
                    "linear_slope": curve["segments"]["linear"]["slope"],
                    "exponential_amplitude": curve["segments"]["exponential"]["amplitude"],
                    "exponential_tau": curve["segments"]["exponential"]["tau"],
                    "continuity_gap": curve["continuity"]["absolute_gap"],
                    "rmse": curve["fit_residuals"]["rmse"],
                    "r2": curve["fit_residuals"]["r2"],
                    "top_residual_load_min": largest["load_min"],
                    "top_residual_load_max": largest["load_max"],
                    "top_residual_mean_abs": largest["mean_abs_residual"],
                }
            )
    fields = list(rows[0]) if rows else [
        "curve_id",
        "dimension",
        "metric",
        "knee_fit",
    ]
    _write_csv(path, rows, fields)


def _write_decisions_csv(path: Path, decision: dict[str, Any]) -> None:
    rows: list[dict[str, Any]] = []
    for item in decision["decisions"]:
        basis = item["basis"]
        rows.append(
            {
                "decision_id": item["decision_id"],
                "dimension": item["dimension"],
                "triggered": item["triggered"],
                "confidence": item["confidence"],
                "status": item["status"],
                "current_minute": basis["current_minute"],
                "current_load": basis["current_load"],
                "saturation_point": basis["saturation_point"],
                "headroom_pct": basis["headroom_pct"],
                "threshold_pct": basis["headroom_trigger_pct"],
                "suggested_replicas": item["suggested_replicas"],
                "primary_curve_id": basis["primary_curve_id"],
                "window_name": item["change_window"].get("window_name"),
                "reason": item["reason"],
            }
        )
    fields = list(rows[0]) if rows else ["decision_id", "dimension", "status"]
    _write_csv(path, rows, fields)


def _write_terminal_ledger(path: Path, validation: dict[str, Any]) -> None:
    rows = [
        {
            **item,
            "affected_minute_ranges": json.dumps(
                item["affected_minute_ranges"], ensure_ascii=False
            ),
            "affected_minutes": json.dumps(item["affected_minutes"]),
        }
        for item in validation["terminal_ledger"]
    ]
    fields = list(rows[0]) if rows else ["terminal_id"]
    _write_csv(path, rows, fields)


def _decision_traces(
    *,
    capacity: dict[str, Any],
    decisions: dict[str, Any],
    risk: dict[str, Any],
) -> list[dict[str, Any]]:
    capacity_by_dimension = {
        item["dimension"]: item for item in capacity["dimensions"]
    }
    risk_by_decision = {
        item["decision_id"]: item for item in risk["assessments"]
    }
    traces: list[dict[str, Any]] = []
    for decision in decisions["decisions"]:
        dimension_result = capacity_by_dimension[decision["dimension"]]
        primary_curve = next(
            curve
            for curve in dimension_result["curves"]
            if curve["curve_id"] == decision["basis"]["primary_curve_id"]
        )
        traces.append(
            {
                "decision_id": decision["decision_id"],
                "decision_time": decisions["current_time"],
                "dimension": decision["dimension"],
                "why_now": (
                    "trigger condition crossed"
                    if decision["triggered"]
                    else "trigger condition not crossed"
                ),
                "fitted_saturation_point": dimension_result["saturation_point"],
                "curve_evidence": {
                    "primary_curve_id": primary_curve["curve_id"],
                    "primary_curve_file": "capacity_curves.json",
                    "primary_curve_knee": primary_curve["knee"],
                    "primary_curve_residuals": primary_curve["fit_residuals"],
                    "secondary_curve_id": decision["basis"]["secondary_curve_id"],
                },
                "headroom_evidence": {
                    "current_minute": decision["basis"]["current_minute"],
                    "current_load": decision["basis"]["current_load"],
                    "load_unit": decision["basis"]["load_unit"],
                    "headroom_pct": decision["basis"]["headroom_pct"],
                    "threshold_pct": decision["basis"]["headroom_trigger_pct"],
                },
                "change_window_evidence": decision["change_window"],
                "decision_status": decision["status"],
                "suggested_replicas": decision["suggested_replicas"],
                "risk_id": risk_by_decision.get(decision["decision_id"], {}).get("risk_id"),
                "risk_level": risk_by_decision.get(decision["decision_id"], {}).get("level"),
                "record_files": [
                    "capacity_curves.json",
                    "saturation_points.json",
                    "decisions.json",
                    "risk_report.json",
                    "audit_view.json",
                ],
            }
        )
    return traces


def _summary_markdown(
    *,
    manifest: dict[str, Any],
    validation: dict[str, Any],
    capacity: dict[str, Any],
    decisions: dict[str, Any],
    risk: dict[str, Any],
    audit: dict[str, Any],
) -> str:
    lines = [
        f"# 城市照明消息服务容量评估 `{manifest['run_id']}`",
        "",
        f"- 生成样本：`{manifest['scenario']}`，seed `{manifest['seed']}`",
        f"- 决策时刻：`{decisions['current_time']}`",
        f"- 最新有效分钟：`{decisions['current_snapshot']['minute_start']}`",
        (
            f"- 装载校验：输入 {validation['summary']['input_rows']} 条，"
            f"保留 {validation['summary']['accepted_rows']} 条，"
            f"离线上报 {validation['summary']['excluded_offline']} 条，"
            f"越界拒绝 {validation['summary']['rejected_outliers']} 条，"
            f"重复合并 {validation['summary']['duplicate_rows_removed']} 条，"
            f"缺口 {validation['summary']['gap_minutes']} 分钟。"
        ),
        "",
        "## 容量与裁决",
        "",
        "| 维度 | 饱和点估计 | 95% 区间 | 当前负载 | 余量 | 置信 | 裁决 | 建议副本 | 风险 |",
        "|---|---:|---|---:|---:|---|---|---:|---|",
    ]
    risk_by_decision = {
        item["decision_id"]: item for item in risk["assessments"]
    }
    for dimension_result in capacity["dimensions"]:
        decision = next(
            item
            for item in decisions["decisions"]
            if item["dimension"] == dimension_result["dimension"]
        )
        point = dimension_result["saturation_point"]
        risk_item = risk_by_decision.get(decision["decision_id"], {})
        suggested = (
            decision["suggested_replicas"]
            if decision["suggested_replicas"] is not None
            else "—"
        )
        lines.append(
            "| {label} | {est} {unit} | [{low}, {high}] | {load} | {headroom}% | {conf} | "
            "{status} | {suggested} | {risk} |".format(
                label=dimension_result["label_zh"],
                est=point["estimate"],
                unit=dimension_result["load_unit"],
                low=point["confidence_interval_95"][0],
                high=point["confidence_interval_95"][1],
                load=decision["basis"]["current_load"],
                headroom=decision["basis"]["headroom_pct"],
                conf=dimension_result["confidence"]["label"],
                status=decision["status"],
                suggested=suggested,
                risk=risk_item.get("level", "not_applicable"),
            )
        )
    lines.extend(["", "## 否决与暂缓", ""])
    if (
        not decisions["threshold_vetoes"]
        and not decisions["window_vetoes"]
        and not decisions["low_confidence_withholds"]
    ):
        lines.append("- 本次没有因阈值、变更窗口或低置信而被否决/暂缓的方案。")
    for item in decisions["threshold_vetoes"]:
        lines.append(
            f"- 阈值否决 `{item['decision_id']}`：余量 {item['headroom_pct']}% "
            f"高于阈值 {item['threshold_pct']}%。"
        )
    for item in decisions["window_vetoes"]:
        lines.append(
            f"- 窗口否决 `{item['decision_id']}`：候选 {item['candidate_replicas']} 副本；"
            f"{item['window_reason']}。"
        )
    for item in decisions["low_confidence_withholds"]:
        lines.append(
            f"- 低置信暂缓 `{item['decision_id']}`：拐点附近缺口 "
            f"{', '.join(item['gap_minutes_near_knee'])}；不输出建议副本数。"
        )
    lines.extend(
        [
            "",
            "## 独立核对",
            "",
            f"- 最大饱和点绝对偏差：{audit['summary']['max_abs_saturation_deviation_pct']}%",
            f"- 触发裁决与真值阈值核对：{audit['summary']['trigger_matches']} 维一致，"
            f"{audit['summary']['trigger_mismatches']} 维不一致。",
            "",
            "## 可回查记录",
            "",
            "- `capacity_curves.json`：六条吞吐-指标曲线参数、连续值、残差与最大残差区间。",
            "- `saturation_points.json`：各维度饱和点、置信区间、缺口影响与置信分支。",
            "- `decisions.json`：逐维度阈值、当前负载、窗口、建议副本与否决清单。",
            "- `risk_report.json`：变更风险等级、风险来源与缺失输入。",
            "- `decision_trace.json`：逐裁决引用具体曲线和容量证据，可据此复述“为何此时触发”。",
            "- `audit_view.json`：以生成器真值和配置阈值为基准的偏差归属。",
            "",
        ]
    )
    return "\n".join(lines)


def analyze(
    *,
    config: dict[str, Any],
    config_path: Path,
    data_dir: Path,
    output_dir: Path,
    regenerate: bool = False,
) -> dict[str, Any]:
    del config_path
    data_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)
    dataset_manifest_path = data_dir / "dataset_manifest.json"
    config_fingerprint = sha256_json(config)
    should_generate = regenerate or not dataset_manifest_path.exists()
    if dataset_manifest_path.exists() and not should_generate:
        existing = load_json(dataset_manifest_path)
        should_generate = existing.get("fingerprints", {}).get("config") != config_fingerprint
    if should_generate:
        dataset_manifest = generate_dataset(config, data_dir)
    else:
        dataset_manifest = load_json(dataset_manifest_path)

    report_path = data_dir / "report_stream.csv"
    minute_series_path = data_dir / "minute_series.csv"
    ground_truth = load_json(data_dir / "ground_truth.json")
    incidents_path = data_dir / "incidents.json"
    incidents = load_json(incidents_path) if incidents_path.exists() else None
    dimension_gaps = _load_dimension_gaps(data_dir, config)
    runtime_config = copy.deepcopy(config)
    spec_path = data_dir / "instance_spec.json"
    if spec_path.exists():
        runtime_config["instance_spec"] = load_json(spec_path)

    validation = aggregate_reports(
        config,
        report_path,
        minute_series_path if minute_series_path.exists() else None,
    )
    capacity = fit_dimensions(
        validation["minute_series"],
        config=config,
        dimension_gaps=dimension_gaps,
        start=parse_datetime(config["window"]["start"]),
    )
    decisions = decide_capacity(
        config=runtime_config,
        capacity_result=capacity,
        series=validation["minute_series"],
    )
    risk = assess_risk(
        config=runtime_config, decision_result=decisions, incidents=incidents
    )
    audit = build_audit_view(
        config=runtime_config,
        ground_truth=ground_truth,
        capacity_result=capacity,
        decision_result=decisions,
    )
    traces = _decision_traces(capacity=capacity, decisions=decisions, risk=risk)

    outputs = {
        "validation": output_dir / "validation_report.json",
        "capacity": output_dir / "capacity_curves.json",
        "saturation": output_dir / "saturation_points.json",
        "decisions": output_dir / "decisions.json",
        "risk": output_dir / "risk_report.json",
        "audit": output_dir / "audit_view.json",
        "trace": output_dir / "decision_trace.json",
        "curves_csv": output_dir / "capacity_curves.csv",
        "decisions_csv": output_dir / "decisions.csv",
        "ledger_csv": output_dir / "terminal_ledger.csv",
        "summary": output_dir / "summary.md",
        "manifest": output_dir / "run_manifest.json",
    }

    saturation_points = {
        "schema_version": "1.0",
        "dimensions": {
            item["dimension"]: {
                "estimate": item["saturation_point"]["estimate"],
                "confidence_interval_95": item["saturation_point"][
                    "confidence_interval_95"
                ],
                "confidence_label": item["confidence"]["label"],
                "confidence_score": item["confidence"]["score"],
                "gap_minutes_near_knee": item["confidence"]["gap_minutes_near_knee"],
            }
            for item in capacity["dimensions"]
        },
        "method": capacity["fit_model"],
        "dimension_gaps": capacity["dimension_gaps"],
        "full_minute_gaps": capacity["full_minute_gaps"],
    }

    write_json(outputs["validation"], validation)
    write_json(outputs["capacity"], capacity)
    write_json(outputs["saturation"], saturation_points)
    write_json(outputs["decisions"], decisions)
    write_json(outputs["risk"], risk)
    write_json(outputs["audit"], audit)
    _write_curves_csv(outputs["curves_csv"], capacity)
    _write_decisions_csv(outputs["decisions_csv"], decisions)
    _write_terminal_ledger(outputs["ledger_csv"], validation)

    run_id = "run-" + sha256_json(
        {
            "schema_version": "1.0",
            "config": config_fingerprint,
            "dataset": dataset_manifest.get("fingerprints", {}),
            "decision_time": decisions["current_time"],
        }
    )[:16]
    trace_record = {
        "schema_version": "1.0",
        "run_id": run_id,
        "decision_time": decisions["current_time"],
        "traces": traces,
    }
    write_json(outputs["trace"], trace_record)

    manifest = {
        "schema_version": "1.0",
        "run_id": run_id,
        "scenario": dataset_manifest.get("scenario"),
        "seed": dataset_manifest.get("seed"),
        "decision_time": decisions["current_time"],
        "analysis_reference_time": config["window"]["current_time"],
        "input_files": {
            "report_stream": str(report_path),
            "minute_series": str(minute_series_path),
            "ground_truth": str(data_dir / "ground_truth.json"),
            "dimension_telemetry_gaps": str(
                data_dir / "dimension_telemetry_gaps.json"
            ),
            "config": str(data_dir / "config_snapshot.json"),
        },
        "input_fingerprints": {
            "config": config_fingerprint,
            "report_stream": sha256_file(report_path),
            "minute_series": sha256_file(minute_series_path),
            "ground_truth": sha256_file(data_dir / "ground_truth.json"),
        },
        "record_ids": {
            "curve_ids": [
                curve["curve_id"]
                for dimension in capacity["dimensions"]
                for curve in dimension["curves"]
            ],
            "saturation_ids": [
                f"saturation-{dimension.replace('_', '-')}"
                for dimension in DIMENSIONS
            ],
            "decision_ids": [
                decision["decision_id"] for decision in decisions["decisions"]
            ],
            "risk_ids": [
                assessment["risk_id"] for assessment in risk["assessments"]
            ],
            "trace_ids": [trace["decision_id"] for trace in traces],
        },
        "files": {
            key: str(path)
            for key, path in outputs.items()
            if key != "manifest"
        },
        "headline": {
            "approved_expansions": decisions["summary"]["approved_expansions"],
            "withheld_dimensions": decisions["summary"]["withheld_dimensions"],
            "recommended_replica_max": decisions["summary"]["recommended_replica_max"],
            "overall_risk": risk["overall_level"],
            "max_abs_saturation_deviation_pct": audit["summary"][
                "max_abs_saturation_deviation_pct"
            ],
        },
    }
    write_json(outputs["manifest"], manifest)
    outputs["summary"].write_text(
        _summary_markdown(
            manifest=manifest,
            validation=validation,
            capacity=capacity,
            decisions=decisions,
            risk=risk,
            audit=audit,
        ),
        encoding="utf-8",
    )
    return {
        "run_id": run_id,
        "output_dir": str(output_dir),
        "manifest": manifest,
        "validation": validation,
        "capacity": capacity,
        "decisions": decisions,
        "risk": risk,
        "audit": audit,
    }

