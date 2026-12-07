"""端到端离线推荐流水线编排。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .coldstart import ColdStartBonus
from .config import get_config
from .coverage import CoverageReport, build_report
from .data_gen import GeneratedData, Resource, load_dataset, write_dataset
from .demand_parser import ParsedDemand, parse_demand
from .recall import Candidate, recall
from .rerank import RankedItem, rerank
from .storage import RecommendationStore


@dataclass
class SiteRecommendation:
    demand: ParsedDemand
    candidates: list[Candidate]
    ranked: list[RankedItem]
    report: CoverageReport
    bonuses: dict[str, ColdStartBonus]
    site_batch_no: int | None = None

    def recommendation_ids(self) -> list[str]:
        return [item.resource_id for item in self.ranked]


def run_site(
    demand_sample: dict,
    resources: list[Resource],
    config: dict | None = None,
) -> SiteRecommendation:
    """对单个服务点需求执行 解析 → 召回 → 重排 → 覆盖归因。"""
    cfg = get_config(config)
    demand = parse_demand(
        site_id=demand_sample["site_id"],
        text=demand_sample["description"],
        explicit_region=demand_sample.get("region"),
        max_region_distance=cfg["max_region_distance"],
    )
    candidates = recall(demand, resources)
    ranked, _, bonuses = rerank(candidates, demand.themes, cfg)
    report = build_report(demand, ranked, resources)
    return SiteRecommendation(
        demand=demand,
        candidates=candidates,
        ranked=ranked,
        report=report,
        bonuses=bonuses,
    )


def run_pipeline(
    data_dir: str | Path,
    db_path: str | Path,
    config_overrides: dict | None = None,
    regenerate: bool = False,
    seed: int | None = None,
) -> tuple[GeneratedData, list[SiteRecommendation], RecommendationStore]:
    """运行全部需求样本并持久化；可选先按固定种子重新生成数据。"""
    data_dir = Path(data_dir)
    if regenerate:
        dataset = write_dataset(data_dir) if seed is None else write_dataset(data_dir, seed=seed)
    else:
        dataset = load_dataset(data_dir)

    cfg = get_config({**dataset.config, **(config_overrides or {})})
    store = RecommendationStore(db_path)
    results: list[SiteRecommendation] = []

    for sample in dataset.demands:
        result = run_site(sample, dataset.resources, cfg)
        result.site_batch_no = store.persist(
            demand_text=sample["description"],
            config=cfg,
            ranked=result.ranked,
            report=result.report,
            candidates=result.candidates,
        )
        results.append(result)

    return dataset, results, store


def run_site_for_batch(
    demand_sample: dict,
    resources: list[Resource],
    config: dict,
    store: RecommendationStore,
) -> SiteRecommendation:
    """同一服务点再次运行，产生新批次而不覆盖历史。"""
    result = run_site(demand_sample, resources, config)
    result.site_batch_no = store.persist(
        demand_text=demand_sample["description"],
        config=config,
        ranked=result.ranked,
        report=result.report,
        candidates=result.candidates,
    )
    return result
