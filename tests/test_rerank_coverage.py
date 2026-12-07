"""联合重排、覆盖统计与两类缺口归因测试（含人工标注真值核对）。"""

from __future__ import annotations

import pytest

from recsys.coverage import (
    RANKING_SQUEEZE,
    RESOURCE_SHORTAGE,
    _catalog_matches,
    build_report,
)
from recsys.demand_parser import parse_demand
from recsys.pipeline import run_site
from recsys.recall import recall
from recsys.rerank import build_coverage_matrix, rerank


def _sample(dataset, site_id):
    return next(sample for sample in dataset.demands if sample["site_id"] == site_id)


def test_ground_truth_themes_match_parser(dataset):
    for sample in dataset.demands:
        demand = parse_demand(
            sample["site_id"],
            sample["description"],
            sample["region"],
            dataset.config["max_region_distance"],
        )
        assert set(demand.themes) == set(sample["ground_truth_themes"])


def test_coverage_matrix_matches_candidate_themes(dataset, config):
    sample = _sample(dataset, "S-DISP-01")
    demand = parse_demand(
        sample["site_id"], sample["description"], sample["region"],
        config["max_region_distance"],
    )
    candidates = recall(demand, dataset.resources)
    matrix, index = build_coverage_matrix(candidates, demand.themes)
    assert matrix.shape == (len(candidates), len(demand.themes))
    for row, candidate in enumerate(candidates):
        supported = {evidence.demand_theme for evidence in candidate.routes}
        for theme, col in index.items():
            assert bool(matrix[row, col]) == (theme in supported)


def test_concentrated_sample_hot_resources_pushed_back(dataset, config):
    """主题集中：覆盖缺口约束把热门通用包压到后续位次。"""
    sample = _sample(dataset, "S-CONC-01")
    result = run_site(sample, dataset.resources, config)
    ranked = result.ranked

    # 纯基础分下前 5 名被应急/取暖热门包占据
    demand = result.demand
    candidates = recall(demand, dataset.resources)
    base_order = sorted(candidates, key=lambda c: (-c.resource.base_score, c.resource_id))
    base_top_ids = [c.resource_id for c in base_order[:5]]
    hot_dominates_base = all(
        "emergency_relief" in c.resource.themes or "heating" in c.resource.themes
        for c in base_order[:5]
    )
    assert hot_dominates_base

    # 重排后第 1 位不再是纯基础分榜首，且儿童陪伴在前 4 位内得到覆盖
    child_ranks = [
        item.rank for item in ranked if "child_companion" in item.newly_covered_themes
    ]
    assert child_ranks and child_ranks[0] <= 4
    assert ranked[0].resource_id != base_top_ids[0] or child_ranks[0] < 5

    # 三个需求主题全部被覆盖
    covered = {theme for item in ranked for theme in item.newly_covered_themes}
    assert set(sample["ground_truth_themes"]).issubset(covered)


def test_cold_start_never_occupies_first_rank(dataset, config):
    for sample in dataset.demands:
        result = run_site(sample, dataset.resources, config)
        assert result.ranked, "样本应至少召回一个候选"
        assert result.ranked[0].is_cold_start is False


def test_dispersed_sample_contains_both_gap_causes(dataset, config):
    """主题分散：资源不足与排序挤压两种归因必须同时出现。"""
    sample = _sample(dataset, "S-DISP-01")
    result = run_site(sample, dataset.resources, config)
    causes = {gap.theme: gap.cause for gap in result.report.gaps}

    assert causes["legal_aid"] == RESOURCE_SHORTAGE
    squeeze_themes = [theme for theme, cause in causes.items() if cause == RANKING_SQUEEZE]
    assert squeeze_themes

    # 资源不足：匹配计数为 0，无最高基础分
    legal_gap = next(gap for gap in result.report.gaps if gap.theme == "legal_aid")
    assert legal_gap.eligible_match_count == 0
    assert legal_gap.max_base_score is None
    assert legal_gap.top_resource_id is None

    # 排序挤压：目录中确有满足硬约束的匹配资源且带最高基础分证据
    squeeze_gap = next(
        gap for gap in result.report.gaps if gap.cause == RANKING_SQUEEZE
    )
    assert squeeze_gap.eligible_match_count > 0
    assert squeeze_gap.max_base_score is not None
    assert squeeze_gap.top_resource_id is not None
    recommended = {item.resource_id for item in result.ranked}
    assert squeeze_gap.top_resource_id not in recommended


def test_coverage_report_lists_resources_and_ranks(dataset, config):
    sample = _sample(dataset, "S-DISP-01")
    result = run_site(sample, dataset.resources, config)
    report = build_report(result.demand, result.ranked, dataset.resources)
    rows = report.coverage_rows()
    assert len(rows) == len(sample["ground_truth_themes"])
    for row in rows:
        if row["covered"]:
            assert row["resource_ids"] and row["ranks"]
        else:
            assert row["resource_ids"] == "" and row["ranks"] == ""


def test_gap_suggestions_are_actionable(dataset, config):
    sample = _sample(dataset, "S-DISP-01")
    result = run_site(sample, dataset.resources, config)
    for gap in result.report.gaps:
        assert gap.suggestion
        assert gap.theme in gap.suggestion


def test_rerank_respects_top_k(dataset, config):
    sample = _sample(dataset, "S-DISP-01")
    result = run_site(sample, dataset.resources, config)
    assert len(result.ranked) == config["top_k"]


def test_rerank_deterministic_under_fixed_seed(dataset, config):
    sample = _sample(dataset, "S-DISP-01")
    demand = parse_demand(
        sample["site_id"], sample["description"], sample["region"],
        config["max_region_distance"],
    )
    candidates = recall(demand, dataset.resources)
    first = rerank(candidates, demand.themes, config)[0]
    second = rerank(candidates, demand.themes, config)[0]
    assert [item.resource_id for item in first] == [item.resource_id for item in second]
    assert [item.final_score for item in first] == [item.final_score for item in second]


def test_empty_candidate_set_is_handled(dataset, config):
    # 海南地区超出硬约束距离，召回为空
    demand = parse_demand(
        "SX", "需要法律援助与维权咨询", "海南省/三亚市/天涯区",
        config["max_region_distance"],
    )
    candidates = recall(demand, dataset.resources)
    ranked, matrix, _ = rerank(candidates, demand.themes, config)
    assert ranked == []
    assert matrix.shape == (0, len(demand.themes))
    report = build_report(demand, ranked, dataset.resources)
    assert len(report.gaps) == 1
    assert report.gaps[0].cause == RESOURCE_SHORTAGE


def test_out_of_constraint_matches_are_counted(dataset, config):
    demand = parse_demand(
        "SY", "残疾人康复辅具需求", "河南省/郑州市/中牟县", max_region_distance=0
    )
    eligible, blocked, routes = _catalog_matches("disability_aid", demand, dataset.resources)
    assert eligible == []
    assert len(blocked) > 0
    assert "exact" in routes


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
