"""需求解析、同义词归一与行政层级距离测试。"""

from __future__ import annotations

import pytest

from recsys.demand_parser import parse_demand
from recsys.region import parse_region, region_distance, region_match_score


def test_region_hierarchy_distances():
    demand = parse_region("河北省/石家庄市/正定县")
    assert region_distance(demand, parse_region("河北省/石家庄市/正定县")) == 0
    assert region_distance(demand, parse_region("河北省/石家庄市/栾城区")) == 1
    assert region_distance(demand, parse_region("河北省/唐山市/丰润区")) == 2
    assert region_distance(demand, parse_region("山西省/大同市/平城区")) == 3
    assert region_distance(demand, (None, None, None)) == 4


def test_region_match_score_monotonic():
    scores = [region_match_score(d) for d in (0, 1, 2, 3)]
    assert scores == sorted(scores, reverse=True)


def test_demand_theme_alias_normalization():
    demand = parse_demand(
        "S1",
        "需要棉衣棉被御寒，给孩子做课业辅导，并照顾高血压糖尿病的慢病老人",
        explicit_region="河北省/石家庄市/正定县",
    )
    assert "heating" in demand.themes
    assert "child_companion" in demand.themes
    assert "chronic_care" in demand.themes
    assert "elderly_care" in demand.themes
    # 表面词证据保留，便于复核
    assert set(demand.theme_evidence["heating"]) >= {"棉衣", "棉被", "御寒"}


def test_demand_beneficiary_and_hard_constraints():
    demand = parse_demand(
        "S1",
        "面向儿童与老人的服务，地区为河北省/石家庄市/正定县",
        max_region_distance=2,
    )
    assert set(demand.beneficiary_categories) == {"children", "elderly"}
    assert demand.hard_constraints.max_region_distance == 2
    assert demand.hard_constraints.region == ("河北省", "石家庄市", "正定县")


def test_region_fallback_parsed_from_free_text():
    demand = parse_demand("S1", "服务点落在河北省/唐山市/丰润区，需要取暖物资")
    assert demand.region == ("河北省", "唐山市", "丰润区")
    assert demand.themes == ("heating",)


def test_legal_aid_alias_maps_to_canonical_theme():
    demand = parse_demand("S1", "居民需要法律援助与维权咨询")
    assert demand.themes == ("legal_aid",)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
