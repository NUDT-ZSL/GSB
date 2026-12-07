"""题面“验收”三条的可执行核对：

1. 用生成器内嵌真值关联核对覆盖率与 NDCG，并与热门基线对比；
2. 人工构造单资源覆盖案例，核对排序与分层指标；
3. 人工构造冷启动学员，核对默认样本、排序与冷启动分层指标；
4. 生成器参数注入退化样本钩子；
5. 同一固定样本与配置双跑，逐项核对排序序列与分层指标。
"""

from __future__ import annotations

import csv
import json
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .config import Config
from .generator import DEFAULT_SEED, generate_dataset, write_dataset
from .pipeline import run_pipeline
from .repro import compare_runs


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field, "") for field in fieldnames})


def _read_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8", newline="") as handle:
        return [dict(row) for row in csv.DictReader(handle)]


def _manual_registry() -> dict[str, Any]:
    return {
        "schema": "recwb.skill_registry/v1",
        "seed": 1,
        "generated_at": "2026-12-08T08:00:00",
        "window_start": "2026-09-01T00:00:00",
        "window_end": "2026-12-01T00:00:00",
        "critical_step_id": "TQ-RECHECK",
        "skills": [{
            "skill_id": "SK-ONE",
            "name": "单资源覆盖测试技能",
            "steps": [
                {"step_id": "ST-ONE-A", "name": "普通装配步骤", "critical": False},
                {"step_id": "TQ-RECHECK", "name": "扭矩复紧", "critical": True},
            ],
        }],
    }


def _write_manual_case(root: Path, kind: str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    registry = _manual_registry()
    (root / "skill_registry.json").write_text(
        json.dumps(registry, ensure_ascii=False, indent=2), encoding="utf-8")
    (root / "dataset_meta.json").write_text(json.dumps({
        "schema": "recwb.dataset_meta/v1", "seed": 1,
        "generated_at": "2026-12-08T08:00:00",
        "window_start": registry["window_start"], "window_end": registry["window_end"],
        "injections": {"manual_case": kind}, "counts": {"manual": True},
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    if kind == "single":
        truth = {
            "schema": "recwb.ground_truth/v1", "seed": 1,
            "critical_step_id": "TQ-RECHECK",
            "true_links": {
                "RES-SOLE": {"title": "唯一命中扭矩复紧的资源",
                             "links": {"SK-ONE": {"strength": 1.0,
                                                  "covers_steps": ["ST-ONE-A", "TQ-RECHECK"]}}},
                "RES-HOTX": {"title": "高热度但不含复紧步骤",
                             "links": {"SK-ONE": {"strength": 0.9,
                                                  "covers_steps": ["ST-ONE-A"]}}},
            },
        }
        catalog = [
            {"resource_id": "RES-SOLE", "title": "唯一命中扭矩复紧的资源", "resource_type": "doc",
             "difficulty": "0.40", "duration_min": "10", "skill_tags": "SK-ONE",
             "skill_weights": "1.00", "covers_steps": "ST-ONE-A;TQ-RECHECK",
             "quality_score": "0.95"},
            {"resource_id": "RES-HOTX", "title": "高热度但不含复紧步骤", "resource_type": "video",
             "difficulty": "0.20", "duration_min": "30", "skill_tags": "SK-ONE",
             "skill_weights": "0.90", "covers_steps": "ST-ONE-A", "quality_score": "0.90"},
        ]
        practices = [
            {"record_id": "PR-S1", "student_id": "STU-SINGLE", "skill_id": "SK-ONE",
             "timestamp": "2026-10-08T09:00:00", "completed_steps": "ST-ONE-A",
             "missing_steps": "TQ-RECHECK", "duration_min": "20",
             "instructor_id": "INST-01", "workstation": "WS-01"},
            {"record_id": "PR-S2", "student_id": "STU-SINGLE", "skill_id": "SK-ONE",
             "timestamp": "2026-10-20T09:00:00", "completed_steps": "ST-ONE-A",
             "missing_steps": "TQ-RECHECK", "duration_min": "22",
             "instructor_id": "INST-01", "workstation": "WS-01"},
        ]
        exposures = []
        base = datetime(2026, 9, 5, 8, 0, 0)
        for index in range(60):
            ts = base + timedelta(hours=index * 10)
            exposures.append({
                "event_id": f"EV-S{index + 1:03d}", "resource_id": "RES-HOTX",
                "student_id": "STU-SINGLE", "timestamp": ts.strftime("%Y-%m-%dT%H:%M:%S"),
                "event_type": "view", "watch_seconds": "120",
            })
    else:  # cold
        truth = {
            "schema": "recwb.ground_truth/v1", "seed": 1,
            "critical_step_id": "TQ-RECHECK",
            "true_links": {
                "RES-COLD-TQ": {"title": "冷启动学员的复紧补足资源",
                                "links": {"SK-ONE": {"strength": 1.0,
                                                     "covers_steps": ["ST-ONE-A", "TQ-RECHECK"]}}},
                "RES-COLD-HOT": {"title": "冷启动学员看过的热门视频",
                                 "links": {"SK-ONE": {"strength": 0.9,
                                                      "covers_steps": ["ST-ONE-A"]}}},
            },
        }
        catalog = [
            {"resource_id": "RES-COLD-TQ", "title": "冷启动学员的复紧补足资源",
             "resource_type": "video", "difficulty": "0.45", "duration_min": "12",
             "skill_tags": "SK-ONE", "skill_weights": "1.00",
             "covers_steps": "ST-ONE-A;TQ-RECHECK", "quality_score": "0.94"},
            {"resource_id": "RES-COLD-HOT", "title": "冷启动学员看过的热门视频",
             "resource_type": "video", "difficulty": "0.20", "duration_min": "28",
             "skill_tags": "SK-ONE", "skill_weights": "0.90",
             "covers_steps": "ST-ONE-A", "quality_score": "0.90"},
        ]
        practices = []
        exposures = []
        base = datetime(2026, 9, 10, 8, 0, 0)
        for index in range(40):
            ts = base + timedelta(days=index * 2, hours=2)
            exposures.append({
                "event_id": f"EV-C{index + 1:03d}", "resource_id": "RES-COLD-HOT",
                "student_id": "STU-COLD", "timestamp": ts.strftime("%Y-%m-%dT%H:%M:%S"),
                "event_type": "view", "watch_seconds": "90",
            })

    (root / "ground_truth.json").write_text(
        json.dumps(truth, ensure_ascii=False, indent=2), encoding="utf-8")
    _write_csv(root / "resource_catalog.csv", [
        "resource_id", "title", "resource_type", "difficulty", "duration_min",
        "skill_tags", "skill_weights", "covers_steps", "quality_score"], catalog)
    _write_csv(root / "practice_records.csv", [
        "record_id", "student_id", "skill_id", "timestamp", "completed_steps",
        "missing_steps", "duration_min", "instructor_id", "workstation"], practices)
    _write_csv(root / "exposure_logs.csv", [
        "event_id", "resource_id", "student_id", "timestamp", "event_type", "watch_seconds"],
        exposures)
    return root


def run_acceptance(output_report: str | Path | None = None) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    work_root = Path(tempfile.mkdtemp(prefix="recwb-accept-"))

    def check(name: str, passed: bool, detail: Any = "") -> None:
        checks.append({"name": name, "passed": bool(passed), "detail": str(detail)})

    # ---- 场景一：默认固定种子样本 + 内嵌真值核对 + 双跑一致性 --------------
    sample_dir = work_root / "sample_seed_default"
    bundle = generate_dataset(DEFAULT_SEED)
    write_dataset(bundle, sample_dir)
    run_a = work_root / "run_main_a"
    run_b = work_root / "run_main_b"
    config_default = Config()
    result_a = run_pipeline(sample_dir, config=config_default, run_dir=run_a)
    run_pipeline(sample_dir, config=config_default, run_dir=run_b)
    comparison = compare_runs(run_a, run_b)

    stratified = _read_csv(run_a / "metrics_stratified.csv")
    sample_metrics = _read_csv(run_a / "sample_metrics.csv")
    quarantine = _read_csv(run_a / "quarantine.csv")
    codes = {row["code"] for row in quarantine}
    our_overall = next(r for r in stratified if r["ranker"] == "our" and r["scope"] == "overall")
    base_overall = next(r for r in stratified
                        if r["ranker"] == "hot_baseline" and r["scope"] == "overall")
    cold_segment = [r for r in stratified
                    if r["ranker"] == "our" and r["scope"] == "segment"
                    and r["segment"] == "cold_start"]

    check("生成器样本规模合理（样本>=40）", len(result_a.samples) >= 40,
          f"samples={len(result_a.samples)}")
    check("真值核对：我方遗漏技能点覆盖率@5=1.000",
          float(our_overall["coverage_mean"]) == 1.0,
          f"coverage={our_overall['coverage_mean']}")
    check("真值核对：我方 NDCG@5>=0.85",
          float(our_overall["ndcg_mean"]) >= 0.85,
          f"ndcg={our_overall['ndcg_mean']}")
    check("覆盖约束优于旧热门推送基线",
          float(our_overall["coverage_mean"]) > float(base_overall["coverage_mean"]),
          f"our={our_overall['coverage_mean']} baseline={base_overall['coverage_mean']}")
    check("NDCG 优于旧热门推送基线",
          float(our_overall["ndcg_mean"]) > float(base_overall["ndcg_mean"]),
          f"our={our_overall['ndcg_mean']} baseline={base_overall['ndcg_mean']}")
    check("冷启动分层样本数=16（4学员×4关键步骤技能）",
          len(cold_segment) == 1 and int(cold_segment[0]["n_samples"]) == 16,
          f"cold rows={[(r['n_samples']) for r in cold_segment]}")
    check("热度长尾分层存在 long_tail 单元",
          any(r["scope"] == "heat_tier" and r["heat_tier"] == "long_tail"
              for r in stratified if r["ranker"] == "our"),
          sorted({r["heat_tier"] for r in stratified}))
    check("错误码隔离覆盖 E2001(未知技能) 与 E1004(时间倒序)",
          {"E2001", "E1004"} <= codes, f"codes={sorted(codes)}")
    check("样本清单标注屏蔽事件条数且存在非零屏蔽",
          any(int(s["masked_total"]) > 0 for s in _read_csv(run_a / "sample_manifest.csv")),
          f"masked_total_sum={sum(int(s['masked_total']) for s in _read_csv(run_a / 'sample_manifest.csv'))}")
    check("重复执行：排序序列与分层/归因明细逐项一致",
          comparison["identical"],
          f"drift={comparison['drift_count']} "
          f"ranking_samples={comparison['ranking_samples_compared']}")

    # ---- 场景二：人工构造单资源覆盖（k=1） -------------------------------
    single_dir = _write_manual_case(work_root / "case_single", "single")
    single_cfg = Config().with_overrides(k=1, recommend_size=1, bootstrap_iterations=200)
    run_single = work_root / "run_single"
    run_pipeline(single_dir, config=single_cfg, run_dir=run_single)
    cand_single = _read_csv(run_single / "candidate_scores.csv")
    top_single = next(r for r in cand_single
                      if r["sample_id"] == "SMP-STU-SINGLE-SK-ONE" and r["rank"] == "1")
    metric_single = _read_csv(run_single / "sample_metrics.csv")[0]
    strat_single = _read_csv(run_single / "metrics_stratified.csv")
    single_tail = next((r for r in strat_single
                        if r["ranker"] == "our" and r["scope"] == "heat_tier"
                        and r["heat_tier"] == "long_tail"), None)
    check("单资源覆盖：首位排序为唯一命中复紧步骤的 RES-SOLE",
          top_single["resource_id"] == "RES-SOLE",
          f"rank1={top_single['resource_id']} priority={top_single['coverage_priority']}")
    check("单资源覆盖：coverage@1=1 且 NDCG@1=1",
          float(metric_single["our_coverage_at_k"]) == 1.0
          and float(metric_single["our_ndcg_at_k"]) == 1.0,
          f"cov={metric_single['our_coverage_at_k']} ndcg={metric_single['our_ndcg_at_k']}")
    check("单资源覆盖：得分构成与覆盖约束数值可追溯",
          float(top_single["topic_contribution"]) == round(single_cfg.w_topic * 1.0, 6)
          and float(top_single["heat_penalty"]) == 0.0
          and top_single["coverage_priority"] == "2"
          and top_single["critical_hit"] == "true",
          f"topic={top_single['topic_contribution']} heat_pen={top_single['heat_penalty']}")
    check("单资源覆盖：long_tail 热度分层指标为覆盖率1/NDCG1",
          single_tail is not None and float(single_tail["coverage_mean"]) == 1.0
          and float(single_tail["ndcg_mean"]) == 1.0,
          single_tail)

    # ---- 场景三：人工构造冷启动学员 --------------------------------------
    cold_dir = _write_manual_case(work_root / "case_cold", "cold")
    run_cold = work_root / "run_cold"
    run_pipeline(cold_dir, config=Config().with_overrides(bootstrap_iterations=200),
                 run_dir=run_cold)
    manifest_cold = _read_csv(run_cold / "sample_manifest.csv")
    strat_cold = _read_csv(run_cold / "metrics_stratified.csv")
    cand_cold = _read_csv(run_cold / "candidate_scores.csv")
    assoc_cold = _read_csv(run_cold / "associations.csv")
    cold_seg = [r for r in strat_cold
                if r["ranker"] == "our" and r["scope"] == "segment"
                and r["segment"] == "cold_start"]
    cold_rank1 = next(r for r in cand_cold
                      if r["sample_id"] == "SMP-STU-COLD-SK-ONE" and r["rank"] == "1")
    check("冷启动：生成 cold_default 评价样本",
          any(r["student_id"] == "STU-COLD" and r["track"] == "cold_default"
              for r in manifest_cold),
          [r["sample_id"] for r in manifest_cold])
    check("冷启动：排序首位为命中关键步骤的 RES-COLD-TQ",
          cold_rank1["resource_id"] == "RES-COLD-TQ",
          f"rank1={cold_rank1['resource_id']}")
    check("冷启动：cold_start 分层覆盖率=NDCG=1 且自助区间退化确定",
          len(cold_seg) == 1 and float(cold_seg[0]["coverage_mean"]) == 1.0
          and float(cold_seg[0]["ndcg_mean"]) == 1.0
          and float(cold_seg[0]["coverage_ci_low"]) == 1.0,
          cold_seg[0] if cold_seg else None)
    check("冷启动：曝光证据进入学员-技能-资源关联表",
          any(r["student_id"] == "STU-COLD" and r["resource_id"] == "RES-COLD-HOT"
              and "exposure_log" in r["sources"] for r in assoc_cold),
          [(r["student_id"], r["resource_id"], r["sources"]) for r in assoc_cold])

    # ---- 场景四：生成器参数注入退化样本（不改源码） -----------------------
    inject_dir = work_root / "case_injection"
    injected = generate_dataset(seed=7, injections={
        "cold_students": 1, "single_resource_skill": "SK-BOLT-M08", "bad_records": True})
    write_dataset(injected, inject_dir)
    catalog_inj = _read_csv(inject_dir / "resource_catalog.csv")
    tagged = [r for r in catalog_inj
              if "SK-BOLT-M08" in r["skill_tags"].split(";")
              and r["resource_id"] != "RES-BAD-TAG"]
    run_inj = work_root / "run_injection"
    result_inj = run_pipeline(inject_dir,
                               config=Config().with_overrides(bootstrap_iterations=200),
                               run_dir=run_inj)
    inj_cand = _read_csv(run_inj / "candidate_scores.csv")
    inj_manifest = _read_csv(run_inj / "sample_manifest.csv")
    inj_metrics = {row["sample_id"]: row
                   for row in _read_csv(run_inj / "sample_metrics.csv")}
    b08_samples = [row for row in inj_manifest if row["skill_id"] == "SK-BOLT-M08"]
    b08_cand_rows = [row for row in inj_cand if row["skill_id"] == "SK-BOLT-M08"]
    sole_only = (
        bool(b08_samples)
        and all(row["resource_id"] == "RES-TAIL-B08-RECHECK" for row in b08_cand_rows)
        and all(
            sum(1 for row in b08_cand_rows if row["sample_id"] == sample["sample_id"]) == 1
            for sample in b08_samples
        )
    )
    critical_targets = [
        sample for sample in b08_samples
        if "TQ-RECHECK" in sample["target_steps_text"].split(";")
    ]
    critical_served = all(
        float(inj_metrics[sample["sample_id"]]["our_coverage_at_k"]) == 1.0
        for sample in critical_targets
    )
    check("注入钩子：SK-BOLT-M08 被压缩为唯一资源 RES-TAIL-B08-RECHECK",
          len(tagged) == 1 and tagged[0]["resource_id"] == "RES-TAIL-B08-RECHECK",
          [(r["resource_id"], r["skill_tags"]) for r in tagged])
    check("注入退化样本：被注入技能点的每个样本仅排序该唯一资源",
          sole_only, f"b08_samples={len(b08_samples)} candidate_rows={len(b08_cand_rows)}")
    check("注入退化样本：唯一资源命中扭矩复紧目标时覆盖率=1",
          bool(critical_targets) and critical_served,
          f"critical_target_samples={len(critical_targets)}")
    check("注入退化样本：整条流程可运行且产出样本",
          len(result_inj.samples) > 0 and len(result_inj.attribution) > 0,
          f"samples={len(result_inj.samples)} attribution={len(result_inj.attribution)}")

    all_passed = all(check_item["passed"] for check_item in checks)
    report = {
        "schema": "recwb.acceptance/v1",
        "all_passed": all_passed,
        "total_checks": len(checks),
        "passed_checks": sum(1 for c in checks if c["passed"]),
        "checks": checks,
        "work_dir": str(work_root),
        "default_sample_metrics": {
            "our_coverage": our_overall["coverage_mean"],
            "our_ndcg": our_overall["ndcg_mean"],
            "baseline_coverage": base_overall["coverage_mean"],
            "baseline_ndcg": base_overall["ndcg_mean"],
            "ranking_samples": comparison["ranking_samples_compared"],
            "drift_count": comparison["drift_count"],
        },
    }
    if output_report is not None:
        output_path = Path(output_report)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                               encoding="utf-8")
    return report
