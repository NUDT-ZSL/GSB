"""多路召回合并与冷启动曝光加分测试。"""

from __future__ import annotations

import pytest

from recsys.coldstart import compute_bonus
from recsys.config import get_config
from recsys.demand_parser import parse_demand
from recsys.recall import (
    ROUTE_EXACT,
    ROUTE_SYNONYM,
    apply_hard_constraints,
    recall,
)


def _parse(text, region="河北省/石家庄市/正定县"):
    return parse_demand("S1", text, explicit_region=region)


def test_recall_has_exact_and_synonym_routes(dataset):
    demand = _parse("需要慢性病照护与老人养老服务")
    candidates = recall(demand, dataset.resources)
    assert candidates
    all_routes = {route for candidate in candidates for route in candidate.route_names}
    assert ROUTE_EXACT in all_routes


def test_synonym_route_evidence_is_recorded(dataset):
    # elderly_care 与 chronic_care 互为同义扩展
    demand = _parse("需要养老照护志愿者")
    candidates = recall(demand, dataset.resources)
    synonym_hits = [
        candidate
        for candidate in candidates
        if any(evidence.route == ROUTE_SYNONYM for evidence in candidate.routes)
    ]
    assert synonym_hits
    sample = synonym_hits[0]
    evidence = sample.evidence_rows()
    assert all(row["route"] in {ROUTE_EXACT, ROUTE_SYNONYM} for row in evidence)
    assert any(row["demand_theme"] == "elderly_care" for row in evidence)


def test_multiroute_hits_are_merged_per_resource(dataset):
    demand = _parse("需要应急物资包与取暖棉衣")
    candidates = recall(demand, dataset.resources)
    ids = [candidate.resource_id for candidate in candidates]
    assert len(ids) == len(set(ids))
    multi_route = [candidate for candidate in candidates if len(candidate.route_names) > 1]
    assert multi_route


def test_hard_constraints_filter_region_and_beneficiary(dataset):
    demand = parse_demand(
        "S1",
        "河北省/石家庄市/正定县残疾人康复辅具需求",
        max_region_distance=0,
    )
    candidates = recall(demand, dataset.resources)
    for candidate in candidates:
        passed, distance = apply_hard_constraints(
            candidate.resource, demand.hard_constraints
        )
        assert passed and distance == 0


def test_coldstart_bonus_factors_and_cap(dataset):
    config = get_config()
    demand = _parse("需要取暖物资与儿童陪伴")
    candidates = recall(demand, dataset.resources)
    cold = [candidate for candidate in candidates if candidate.resource.is_cold_start]
    assert cold, "固定种子目录中应存在冷启动候选"

    for candidate in cold:
        bonus = compute_bonus(candidate, config)
        assert bonus.is_cold_start
        assert 0 <= bonus.capped_bonus <= config["coldstart_bonus_cap"]
        assert bonus.raw_bonus >= bonus.capped_bonus
        assert 0 <= bonus.active_theme_score <= 1
        assert 0 <= bonus.label_completeness_score <= 1
        assert 0 <= bonus.region_match_score <= 1


def test_non_coldstart_resources_get_zero_bonus(dataset):
    config = get_config()
    demand = _parse("需要取暖物资")
    candidates = recall(demand, dataset.resources)
    warm = [candidate for candidate in candidates if not candidate.resource.is_cold_start]
    assert warm
    for candidate in warm:
        assert compute_bonus(candidate, config).capped_bonus == 0.0


def test_bonus_never_exceeds_configured_cap(dataset):
    config = get_config({"coldstart_bonus_cap": 0.05})
    demand = _parse("需要取暖物资与儿童陪伴和慢性病照护")
    candidates = recall(demand, dataset.resources)
    for candidate in candidates:
        assert compute_bonus(candidate, config).capped_bonus <= 0.05


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
