"""合并完成后的正式版本提升裁决。"""

from __future__ import annotations

from typing import Dict, List, Optional, Set

from .model import DependencyGraph, MergedArtifact, PromotionVerdict
from .versioning import Version


def _rules_by_category(rules_config: dict) -> Dict[str, dict]:
    return {rule["category"]: rule for rule in rules_config["promotion_rules"]}


def adjudicate_promotions(
    graph: DependencyGraph,
    merged_artifacts: List[MergedArtifact],
    merged_set: Set[str],
    rules_config: dict,
) -> List[PromotionVerdict]:
    """逐制品核对三项提升条件并生成提升账目。

    条件一：所有声明依赖该制品的批次均已在本次合并中完成并实际消费；
    条件二：不存在未解决的版本冲突；
    条件三：最终版本达到提升规则对该制品类别的最低版本要求。
    """
    category_rules = _rules_by_category(rules_config)
    verdicts: List[PromotionVerdict] = []

    for artifact in merged_artifacts:
        unmet: List[str] = []

        declared_consumers = sorted(
            batch_id
            for batch_id, manifest in graph.batches.items()
            if any(dep.artifact == artifact.name for dep in manifest.depends_on)
        )
        all_merged = all(batch_id in merged_set for batch_id in declared_consumers)
        consumed = set(artifact.consumers)
        missing_consumers = sorted(
            batch_id for batch_id in declared_consumers if batch_id not in consumed
        )
        if not all_merged or missing_consumers:
            unmet.append(
                f"存在未在本次合并中消费该制品的声明依赖批次：{missing_consumers or declared_consumers}"
            )

        has_conflict = artifact.conflict
        if has_conflict:
            unmet.append(f"存在未解决的版本冲突：{artifact.conflict_detail}")

        rule: Optional[dict] = category_rules.get(artifact.category)
        min_required: Optional[str] = None
        if rule is None:
            unmet.append(f"制品类别 {artifact.category} 未配置提升规则")
        else:
            min_required = rule["min_version"]
            if Version.parse(artifact.final_version) < Version.parse(min_required):
                unmet.append(
                    f"最终版本 {artifact.final_version} 低于类别 {artifact.category} "
                    f"最低提升版本 {min_required}"
                )

        promoted = not unmet
        verdicts.append(
            PromotionVerdict(
                artifact=artifact.name,
                category=artifact.category,
                promoted=promoted,
                rule_id=rule["rule_id"] if promoted and rule else None,
                final_version=artifact.final_version,
                unmet_conditions=tuple(unmet),
                min_required_version=min_required,
                all_consumers_merged=all_merged and not missing_consumers,
                has_conflict=has_conflict,
            )
        )

    verdicts.sort(key=lambda item: item.artifact)
    return verdicts
