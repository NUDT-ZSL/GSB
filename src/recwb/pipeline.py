"""评价工作台主流程：从样本目录到全部可复核产物。"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import persistence as persist
from .associations import build_association_table
from .attribution import build_attribution
from .config import Config
from .metrics import (
    aggregate_stratified,
    aggregate_student_metrics,
    aggregate_tier_reach,
    evaluate_samples,
)
from .parsing import load_json_optional, validate_dataset
from .recommend import build_recommendations
from .split import build_evaluation_samples, build_student_splits


@dataclass
class PipelineResult:
    run_dir: Path
    config: Config
    validated: dict[str, Any]
    associations: list[dict[str, Any]]
    splits: dict[str, dict[str, Any]]
    masked_events: list[dict[str, Any]]
    samples: list[dict[str, Any]]
    evidence: list[dict[str, Any]]
    heat_tiers: dict[str, str]
    full_counts: dict[str, int]
    sample_metrics: list[dict[str, Any]]
    stratified: list[dict[str, Any]]
    tier_reach: list[dict[str, Any]]
    student_metrics: list[dict[str, Any]]
    attribution: list[dict[str, Any]]
    priority_queue: list[dict[str, Any]]
    candidate_rows: list[dict[str, Any]]
    summary: dict[str, Any] = field(default_factory=dict)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _build_input_manifest(data_dir: Path, validation_report: dict[str, Any]) -> dict[str, Any]:
    files: list[dict[str, Any]] = []
    for path in sorted(p for p in data_dir.iterdir() if p.is_file()):
        files.append({
            "file": path.name,
            "bytes": path.stat().st_size,
            "sha256": _sha256_file(path),
            "csv_rows": validation_report["files"].get(path.name, {}).get("rows", ""),
        })
    meta = load_json_optional(data_dir, "dataset_meta.json") or {}
    return {
        "schema": "recwb.input_manifest/v1",
        "data_dir": str(data_dir.resolve()),
        "dataset_seed": meta.get("seed"),
        "injections": meta.get("injections", {}),
        "files": files,
    }


def _flatten_candidate_rows(evidence_list: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for evidence in evidence_list:
        sample = evidence["sample"]
        for row in evidence["ranking"]:
            rows.append({
                "sample_id": sample["sample_id"],
                "student_id": sample["student_id"],
                "skill_id": sample["skill_id"],
                "rank": row["rank"],
                "resource_id": row["resource_id"],
                "title": row["title"],
                "resource_type": row["resource_type"],
                "heat_tier": row["heat_tier"],
                "assoc_strength": row["assoc_strength"],
                "difficulty": row["difficulty"],
                "proficiency": row["proficiency"],
                "prof_fit": row["prof_fit"],
                "topic_contribution": row["topic_contribution"],
                "prof_contribution": row["prof_contribution"],
                "heat_count_cut": row["heat_count_cut"],
                "heat_norm": row["heat_norm"],
                "heat_penalty": row["heat_penalty"],
                "heat_contribution": row["heat_contribution"],
                "score": row["score"],
                "coverage_priority": row["coverage_priority"],
                "step_hit_count": row["step_hit_count"],
                "critical_hit": row["critical_hit"],
                "step_hits": row["step_hits"],
                "in_recommended": row["in_recommended"],
            })
    rows.sort(key=lambda r: (r["sample_id"], r["rank"]))
    return rows


def run_pipeline(
    data_dir: str | Path,
    config: Config | None = None,
    run_dir: str | Path | None = None,
) -> PipelineResult:
    """执行完整评价流程并把全部明细写入 run_dir。"""
    config = config or Config.load()
    data_path = Path(data_dir)
    out_dir = Path(run_dir) if run_dir is not None else Path("output") / "runs" / "latest"
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1) 解析、逐条校验与错误隔离
    validated = validate_dataset(data_path, config)
    truth = load_json_optional(data_path, "ground_truth.json")

    # 2) 学员-技能点-资源关联表
    associations = build_association_table(validated)

    # 3) 时间切分、屏蔽台账与按技能点留一样本
    splits, masked_events = build_student_splits(validated)
    samples = build_evaluation_samples(validated, splits)

    # 4) 覆盖约束下的个性化排序与得分构成
    evidence_list, heat_tiers, full_counts = build_recommendations(validated, samples, config)

    # 5) 指标与分层、自助区间（真值仅在此评价阶段使用）
    sample_metrics = evaluate_samples(
        validated, evidence_list, heat_tiers, full_counts, config, truth)
    stratified = aggregate_stratified(sample_metrics, config)
    tier_reach = aggregate_tier_reach(
        validated, evidence_list, sample_metrics, heat_tiers, config, truth)
    student_metrics = aggregate_student_metrics(sample_metrics)

    # 6) 薄弱归因与补练顺序
    attribution, priority_queue = build_attribution(
        validated, samples, evidence_list, sample_metrics, config)

    candidate_rows = _flatten_candidate_rows(evidence_list)

    # 7) 持久化
    persist.write_json(out_dir / "config.snapshot.json", config.snapshot())
    persist.write_json(out_dir / "input_manifest.json",
                       _build_input_manifest(data_path, validated["report"]))
    persist.write_json(out_dir / "validation_report.json", validated["report"])
    persist.write_csv(out_dir / "quarantine.csv", validated["quarantine"],
                      persist.QUARANTINE_FIELDS)
    persist.write_csv(out_dir / "associations.csv", associations,
                      persist.ASSOCIATION_FIELDS)
    split_rows = [{field: info.get(field, "") for field in persist.SPLIT_FIELDS}
                  for info in sorted(splits.values(), key=lambda item: item["student_id"])]
    persist.write_csv(out_dir / "split_manifest.csv", split_rows, persist.SPLIT_FIELDS)
    persist.write_csv(out_dir / "masked_events.csv", masked_events, persist.MASKED_FIELDS)
    sample_rows = []
    for sample in samples:
        row = dict(sample)
        row["target_steps_text"] = ";".join(sample["target_steps"])
        sample_rows.append({field: row.get(field, "") for field in persist.SAMPLE_FIELDS})
    persist.write_csv(out_dir / "sample_manifest.csv", sample_rows, persist.SAMPLE_FIELDS)
    persist.write_csv(out_dir / "candidate_scores.csv", candidate_rows,
                      persist.CANDIDATE_FIELDS)
    persist.write_jsonl(out_dir / "recommendation_evidence.jsonl", evidence_list)
    persist.write_csv(out_dir / "sample_metrics.csv", sample_metrics, persist.METRICS_FIELDS)
    persist.write_csv(out_dir / "student_metrics.csv", student_metrics,
                      persist.STUDENT_METRICS_FIELDS)
    persist.write_csv(out_dir / "metrics_stratified.csv", stratified,
                      persist.STRATIFIED_FIELDS)
    persist.write_csv(out_dir / "tier_reach.csv", tier_reach, persist.TIER_REACH_FIELDS)
    persist.write_csv(out_dir / "attribution.csv", attribution, persist.ATTRIBUTION_FIELDS)
    persist.write_csv(out_dir / "priority_queue.csv", priority_queue,
                      persist.PRIORITY_QUEUE_FIELDS)

    our_overall = next(r for r in stratified
                      if r["ranker"] == "our" and r["scope"] == "overall")
    base_overall = next(r for r in stratified
                        if r["ranker"] == "hot_baseline" and r["scope"] == "overall")
    summary = {
        "schema": "recwb.run_summary/v1",
        "status": "ok",
        "run_dir": str(out_dir.resolve()),
        "data_dir": str(data_path.resolve()),
        "config_hash": config.config_hash(),
        "counts": {
            "quarantine": len(validated["quarantine"]),
            "associations": len(associations),
            "students": len(splits),
            "samples": len(samples),
            "active_samples": sum(1 for s in samples if s["segment"] == "active"),
            "cold_start_samples": sum(1 for s in samples if s["segment"] == "cold_start"),
            "masked_events": len(masked_events),
            "candidate_rows": len(candidate_rows),
            "attribution_rows": len(attribution),
        },
        "overall_metrics": {
            "our": {
                "coverage_at_k": our_overall["coverage_mean"],
                "coverage_ci": [our_overall["coverage_ci_low"], our_overall["coverage_ci_high"]],
                "ndcg_at_k": our_overall["ndcg_mean"],
                "ndcg_ci": [our_overall["ndcg_ci_low"], our_overall["ndcg_ci_high"]],
            },
            "hot_baseline": {
                "coverage_at_k": base_overall["coverage_mean"],
                "coverage_ci": [base_overall["coverage_ci_low"], base_overall["coverage_ci_high"]],
                "ndcg_at_k": base_overall["ndcg_mean"],
                "ndcg_ci": [base_overall["ndcg_ci_low"], base_overall["ndcg_ci_high"]],
            },
        },
        "artifacts": [
            "config.snapshot.json", "input_manifest.json", "validation_report.json",
            "quarantine.csv", "associations.csv", "split_manifest.csv",
            "masked_events.csv", "sample_manifest.csv", "candidate_scores.csv",
            "recommendation_evidence.jsonl", "sample_metrics.csv",
            "student_metrics.csv", "metrics_stratified.csv", "tier_reach.csv",
            "attribution.csv",
            "priority_queue.csv", "report.md", "run_summary.json",
        ],
    }
    persist.write_json(out_dir / "run_summary.json", summary)

    report_payload = {
        "config": config,
        "validation_report": validated["report"],
        "associations": associations,
        "splits": splits,
        "samples": samples,
        "stratified": stratified,
        "tier_reach": tier_reach,
        "student_metrics": student_metrics,
        "attribution": attribution,
        "priority_queue": priority_queue,
        "comparison": None,
    }
    (out_dir / "report.md").write_text(
        persist.build_report_markdown(report_payload), encoding="utf-8")

    return PipelineResult(
        run_dir=out_dir, config=config, validated=validated,
        associations=associations, splits=splits, masked_events=masked_events,
        samples=samples, evidence=evidence_list, heat_tiers=heat_tiers,
        full_counts=full_counts, sample_metrics=sample_metrics,
        stratified=stratified, tier_reach=tier_reach,
        student_metrics=student_metrics, attribution=attribution,
        priority_queue=priority_queue, candidate_rows=candidate_rows, summary=summary,
    )
