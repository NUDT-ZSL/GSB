"""Acceptance checks against generator-embedded truth and conservation rules."""

from __future__ import annotations

from pathlib import Path

from .audit import audit_directory
from .incremental import run_all_scenarios
from .io_utils import load_dataset, read_json, write_json
from .pipeline import analyze_dataset


def run_verification(data_dir: str | Path, output_dir: str | Path | None = None) -> dict:
    data_path = Path(data_dir)
    checks: list[dict] = []

    def add_check(check_id: str, name: str, passed: bool, detail: object = None) -> None:
        checks.append(
            {
                "check_id": check_id,
                "name": name,
                "passed": bool(passed),
                "detail": detail,
            }
        )

    truth_path = data_path / "truth.json"
    add_check("truth_file_exists", "确定性真值文件存在", truth_path.exists(), str(truth_path))
    truth = read_json(truth_path) if truth_path.exists() else {}

    dataset = load_dataset(data_path / "input")
    result = analyze_dataset(dataset)
    audit = audit_directory(data_path, result)
    incremental = run_all_scenarios(data_path, dataset, result)

    add_check(
        "fixed_seed",
        "生成器使用固定种子",
        truth.get("fixed_seed") == result.get("seed") == 20261202,
        {"truth_seed": truth.get("fixed_seed"), "kernel_seed": result.get("seed")},
    )
    add_check(
        "required_inputs_present",
        "四类输入文件均已生成",
        all(
            (data_path / "input" / name).exists()
            for name in ("events.jsonl", "shards.json", "jobs.json", "nodes.json")
        ),
    )

    kernel_ranking_view = [
        {
            "shard_id": item["shard_id"],
            "rank": item["rank"],
            "access_count": item["access_count"],
            "origin_count": item["origin_count"],
            "hit_count": item["hit_count"],
            "origin_ratio_exact": item["origin_ratio_exact"],
        }
        for item in result["hot_ranking"]
    ]
    truth_ranking_view = [
        {
            "shard_id": item["shard_id"],
            "rank": item["rank"],
            "access_count": item["access_count"],
            "origin_count": item["origin_count"],
            "hit_count": item["hit_count"],
            "origin_ratio_exact": item["origin_ratio_exact"],
        }
        for item in truth.get("expected_hot_ranking", [])
    ]
    ranking_matches = kernel_ranking_view == truth_ranking_view
    first_rank_mismatch = None
    if not ranking_matches:
        for index, (actual, expected) in enumerate(zip(kernel_ranking_view, truth_ranking_view)):
            if actual != expected:
                first_rank_mismatch = {"rank_index": index + 1, "actual": actual, "expected": expected}
                break
    add_check(
        "hot_ranking_matches_embedded_truth",
        "逐分片热点排名与生成器真值一致",
        ranking_matches and len(kernel_ranking_view) == len(truth_ranking_view),
        {"compared_shards": len(kernel_ranking_view), "first_mismatch": first_rank_mismatch},
    )

    hot_ids = list(truth.get("hot_shard_ids", []))
    top_n = int(truth.get("hot_top_n", len(hot_ids)))
    kernel_top_ids = [item["shard_id"] for item in result["hot_ranking"][:top_n]]
    truth_top_ids = [item["shard_id"] for item in truth_ranking_view[:top_n]]
    add_check(
        "hot_concentration_top_n",
        "Top N 恰好覆盖内嵌热点分片集合且顺序一致",
        set(kernel_top_ids) == set(hot_ids) and kernel_top_ids == truth_top_ids,
        {"kernel_top": kernel_top_ids, "truth_hot_profile": hot_ids},
    )

    count_mismatches = []
    metrics_by_id = {item["shard_id"]: item for item in result["shard_metrics"]}
    for shard_id, expected in truth.get("expected_shard_counts", {}).items():
        actual = metrics_by_id.get(shard_id)
        if actual is None:
            count_mismatches.append({"shard_id": shard_id, "field": "missing", "expected": expected})
            continue
        for field in ("access_count", "origin_count", "hit_count", "marker_conflict_count"):
            if actual.get(field) != expected.get(field):
                count_mismatches.append(
                    {
                        "shard_id": shard_id,
                        "field": field,
                        "actual": actual.get(field),
                        "expected": expected.get(field),
                    }
                )
                break
    add_check(
        "per_shard_counts_match_truth",
        "逐分片访问/回源/标记冲突计数与真值一致",
        not count_mismatches,
        {"checked_shards": len(truth.get("expected_shard_counts", {})), "first_mismatches": count_mismatches[:5]},
    )

    failure_by_id = {item["event_id"]: item for item in result["failure_classifications"]}
    failure_mismatches = []
    for event_id, expected_class in truth.get("expected_failure_classifications", {}).items():
        actual = failure_by_id.get(event_id)
        actual_class = actual["classification"] if actual else None
        if actual_class != expected_class:
            failure_mismatches.append(
                {
                    "event_id": event_id,
                    "shard_id": truth.get("expected_shard_counts", {}).get(event_id, {}).get("shard_id"),
                    "expected": expected_class,
                    "actual": actual_class,
                }
            )
    add_check(
        "failure_classification_matches_truth",
        "全部内嵌失败事件的超时/失联归因与真值一致",
        not failure_mismatches
        and len(failure_by_id) == len(truth.get("expected_failure_classifications", {})),
        {
            "expected_failure_events": len(truth.get("expected_failure_classifications", {})),
            "kernel_failure_events": len(failure_by_id),
            "first_mismatches": failure_mismatches[:10],
        },
    )

    evidence_problems = []
    for event_id, expected_class in truth.get("expected_failure_classifications", {}).items():
        failure = failure_by_id.get(event_id)
        if not failure:
            continue
        evidence = failure["evidence"]
        if expected_class == "NODE_UNREACHABLE":
            if not evidence["consecutive_failure_support"] or evidence["cluster_size"] < 2:
                evidence_problems.append({"event_id": event_id, "problem": "missing_adjacent_cluster"})
        elif evidence["consecutive_failure_support"]:
            evidence_problems.append({"event_id": event_id, "problem": "timeout_has_outage_cluster"})
    add_check(
        "failure_evidence_rules",
        "失联均有连续邻接失败证据，超时均无失联簇支撑",
        not evidence_problems,
        {"problems": evidence_problems[:10]},
    )

    expected_issues = truth.get("expected_attribution_issue_count")
    actual_issues = result["summary"]["attribution_issue_count"]
    issue_code_counts = result["summary"]["issue_code_counts"]
    expected_code_counts = truth.get("expected_issue_counts", {})
    add_check(
        "attribution_issues_and_locators",
        "缺失作业/缺失节点/重复登记清单数量与类型符合样本真值",
        actual_issues == expected_issues
        and all(issue_code_counts.get(code, 0) == count for code, count in expected_code_counts.items())
        and all(
            issue.get("source_seq") is not None and issue.get("shard_id") is not None
            for issue in result["attribution_issues"]
        ),
        {
            "expected_count": expected_issues,
            "actual_count": actual_issues,
            "expected_code_counts": expected_code_counts,
            "actual_code_counts": issue_code_counts,
        },
    )

    add_check(
        "marker_conflict_count",
        "标记冲突事件数与生成器扫描真值一致",
        result["summary"]["marker_conflict_count"]
        == truth.get("expected_marker_conflict_count"),
        {
            "actual": result["summary"]["marker_conflict_count"],
            "expected": truth.get("expected_marker_conflict_count"),
        },
    )

    add_check(
        "account_conservation",
        "主流程归属守恒检查全部通过",
        result["conservation"]["passed"],
        result["conservation"]["checks"],
    )
    add_check(
        "independent_audit",
        "独立归属与聚合复算和主流程逐分片一致",
        audit["passed"],
        {"conclusion": audit["conclusion"], "comparison": audit["comparison_to_main"]},
    )
    add_check(
        "incremental_vs_full",
        "新增事件/容量修正/作业改派的局部重算均与全量逐分片一致",
        incremental["all_scenarios_match"],
        [
            {
                "scenario_id": scenario["scenario_id"],
                "all_match": scenario["all_match"],
                "divergent_shard_count": scenario["shard_comparison"]["divergent_shard_count"],
                "first_divergent_shard_id": scenario["shard_comparison"][
                    "first_divergent_shard_id"
                ],
                "first_difference": scenario["shard_comparison"]["first_difference"],
            }
            for scenario in incremental["scenarios"]
        ],
    )

    passed = all(check["passed"] for check in checks)
    report = {
        "schema_version": "1.0.0",
        "passed": passed,
        "data_dir": str(data_path),
        "check_count": len(checks),
        "passed_check_count": sum(1 for check in checks if check["passed"]),
        "checks": checks,
        "headline_counts": result["summary"],
        "audit_conclusion": audit["conclusion"],
        "incremental_summary": {
            "all_scenarios_match": incremental["all_scenarios_match"],
            "scenarios": [
                {
                    "scenario_id": item["scenario_id"],
                    "affected_shard_count": len(item["affected_shard_ids"]),
                    "compared_shard_count": item["shard_comparison"]["compared_shard_count"],
                    "divergent_shard_count": item["shard_comparison"]["divergent_shard_count"],
                }
                for item in incremental["scenarios"]
            ],
        },
    }
    if output_dir is not None:
        write_json(Path(output_dir) / "verification.json", report)
    return report
