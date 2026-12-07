"""同一固定样本与配置重复执行后的逐项比对与复现报告。"""

from __future__ import annotations

import csv
import json
import shutil
from pathlib import Path
from typing import Any

from .persistence import write_csv, write_json


def _read_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8", newline="") as handle:
        return [dict(row) for row in csv.DictReader(handle)]


def _norm(value: str) -> Any:
    text = "" if value is None else str(value)
    try:
        return float(text)
    except ValueError:
        return text


def compare_runs(
    run_a: str | Path,
    run_b: str | Path,
    report_path: str | Path | None = None,
) -> dict[str, Any]:
    """按 学员×技能点 逐项比对排序序列、得分明细、样本指标、分层指标与归因。"""
    dir_a = Path(run_a)
    dir_b = Path(run_b)
    drift: list[dict[str, Any]] = []
    detail_rows: list[dict[str, Any]] = []

    # 1) 候选排序与得分构成：键 (sample_id, rank)
    cand_a = {(r["sample_id"], r["rank"]): r for r in _read_csv(dir_a / "candidate_scores.csv")}
    cand_b = {(r["sample_id"], r["rank"]): r for r in _read_csv(dir_b / "candidate_scores.csv")}
    sample_ids = sorted({key[0] for key in cand_a} | {key[0] for key in cand_b})
    ranking_compared = 0
    ranking_mismatch = 0
    numeric_compare_fields = [
        "assoc_strength", "difficulty", "proficiency", "prof_fit",
        "topic_contribution", "prof_contribution", "heat_count_cut", "heat_norm",
        "heat_penalty", "heat_contribution", "score", "coverage_priority",
        "step_hit_count", "critical_hit", "in_recommended", "heat_tier",
        "resource_id",
    ]
    for sample_id in sample_ids:
        ranks_a = sorted(int(k[1]) for k in cand_a if k[0] == sample_id)
        ranks_b = sorted(int(k[1]) for k in cand_b if k[0] == sample_id)
        seq_a = [cand_a[(sample_id, str(r))]["resource_id"] for r in ranks_a]
        seq_b = [cand_b[(sample_id, str(r))]["resource_id"] for r in ranks_b]
        ranking_compared += 1
        match = seq_a == seq_b and ranks_a == ranks_b
        detail_rows.append({
            "sample_id": sample_id,
            "ranking_match": "true" if match else "false",
            "sequence_a": ";".join(seq_a),
            "sequence_b": ";".join(seq_b),
        })
        if not match:
            ranking_mismatch += 1
            drift.append({"type": "ranking_sequence", "sample_id": sample_id,
                          "a": seq_a, "b": seq_b})
            continue
        for rank in ranks_a:
            row_a = cand_a[(sample_id, str(rank))]
            row_b = cand_b[(sample_id, str(rank))]
            for field in numeric_compare_fields:
                if _norm(row_a.get(field, "")) != _norm(row_b.get(field, "")):
                    drift.append({
                        "type": "score_component", "sample_id": sample_id, "rank": rank,
                        "field": field, "a": row_a.get(field), "b": row_b.get(field),
                    })

    # 2) 样本级指标
    metrics_a = {r["sample_id"]: r for r in _read_csv(dir_a / "sample_metrics.csv")}
    metrics_b = {r["sample_id"]: r for r in _read_csv(dir_b / "sample_metrics.csv")}
    metrics_compared = 0
    for sample_id in sorted(set(metrics_a) | set(metrics_b)):
        metrics_compared += 1
        row_a = metrics_a.get(sample_id)
        row_b = metrics_b.get(sample_id)
        if row_a is None or row_b is None:
            drift.append({"type": "sample_missing", "sample_id": sample_id})
            continue
        for field in row_a:
            if _norm(row_a.get(field)) != _norm(row_b.get(field)):
                drift.append({"type": "sample_metric", "sample_id": sample_id,
                              "field": field, "a": row_a.get(field), "b": row_b.get(field)})

    # 3) 分层指标
    strat_a = {(r["ranker"], r["scope"], r["segment"], r["heat_tier"]): r
               for r in _read_csv(dir_a / "metrics_stratified.csv")}
    strat_b = {(r["ranker"], r["scope"], r["segment"], r["heat_tier"]): r
               for r in _read_csv(dir_b / "metrics_stratified.csv")}
    strat_compared = 0
    for key in sorted(set(strat_a) | set(strat_b)):
        strat_compared += 1
        row_a = strat_a.get(key)
        row_b = strat_b.get(key)
        if row_a is None or row_b is None:
            drift.append({"type": "stratum_missing", "key": list(key)})
            continue
        for field in row_a:
            if _norm(row_a.get(field)) != _norm(row_b.get(field)):
                drift.append({"type": "stratified_metric", "key": list(key),
                              "field": field, "a": row_a.get(field), "b": row_b.get(field)})

    # 3b) 学员级汇总指标（按学员）
    student_a = {r["student_id"]: r for r in _read_csv(dir_a / "student_metrics.csv")}
    student_b = {r["student_id"]: r for r in _read_csv(dir_b / "student_metrics.csv")}
    student_compared = 0
    for student_id in sorted(set(student_a) | set(student_b)):
        student_compared += 1
        row_a = student_a.get(student_id)
        row_b = student_b.get(student_id)
        if row_a is None or row_b is None:
            drift.append({"type": "student_metric_missing", "student_id": student_id})
            continue
        for field in row_a:
            if _norm(row_a.get(field)) != _norm(row_b.get(field)):
                drift.append({"type": "student_metric", "student_id": student_id,
                              "field": field, "a": row_a.get(field), "b": row_b.get(field)})

    # 4) 归因明细（学员×技能点）
    attr_a = {(r["student_id"], r["skill_id"]): r for r in _read_csv(dir_a / "attribution.csv")}
    attr_b = {(r["student_id"], r["skill_id"]): r for r in _read_csv(dir_b / "attribution.csv")}
    attr_compared = 0
    for key in sorted(set(attr_a) | set(attr_b)):
        attr_compared += 1
        row_a = attr_a.get(key)
        row_b = attr_b.get(key)
        if row_a is None or row_b is None:
            drift.append({"type": "attribution_missing", "key": list(key)})
            continue
        for field in row_a:
            if _norm(row_a.get(field)) != _norm(row_b.get(field)):
                drift.append({"type": "attribution_detail", "key": list(key),
                              "field": field, "a": row_a.get(field), "b": row_b.get(field)})

    identical = not drift
    report = {
        "run_a": str(dir_a),
        "run_b": str(dir_b),
        "identical": identical,
        "ranking_samples_compared": ranking_compared,
        "ranking_sequence_mismatches": ranking_mismatch,
        "sample_metrics_rows_compared": metrics_compared,
        "stratified_rows_compared": strat_compared,
        "student_metrics_rows_compared": student_compared,
        "attribution_rows_compared": attr_compared,
        "drift_count": len(drift),
        "drift_entries": drift[:100],
        "drift_truncated": len(drift) > 100,
        "stability_policy": (
            "所有排序均使用显式键 (覆盖优先级降序, 得分降序, resource_id 升序)；"
            "字典遍历前按键排序；自助重采样使用固定种子的 default_rng。"
            "若出现漂移，本报告逐条列出并可据此纠正为确定性顺序。"
        ),
    }
    if report_path is not None:
        report_file = Path(report_path)
        write_json(report_file, report)
        write_csv(report_file.parent / "detail_comparison.csv", detail_rows,
                  ["sample_id", "ranking_match", "sequence_a", "sequence_b"])
    return report


def run_reproduce(data_dir: str | Path, config: Any, root: str | Path) -> dict[str, Any]:
    """在同一数据与配置下完整执行两次并核对一致性。"""
    from .pipeline import run_pipeline

    root_path = Path(root)
    root_path.mkdir(parents=True, exist_ok=True)
    run_a = root_path / "run_a"
    run_b = root_path / "run_b"
    for run_dir in (run_a, run_b):
        if run_dir.exists():
            shutil.rmtree(run_dir)
    result_a = run_pipeline(data_dir=data_dir, config=config, run_dir=run_a)
    result_b = run_pipeline(data_dir=data_dir, config=config, run_dir=run_b)
    comparison = compare_runs(run_a, run_b, root_path / "comparison_report.json")
    report = {
        "schema": "recwb.reproducibility/v1",
        "data_dir": str(Path(data_dir).resolve()),
        "config_hash": config.config_hash(),
        "config_snapshot": config.snapshot(),
        "run_a": str(run_a),
        "run_b": str(run_b),
        "pipeline_run_a_sample_count": len(result_a.samples),
        "pipeline_run_b_sample_count": len(result_b.samples),
        "comparison": comparison,
        "identical": comparison["identical"]
        and len(result_a.samples) == len(result_b.samples),
    }
    write_json(root_path / "reproducibility_report.json", report)
    return report
