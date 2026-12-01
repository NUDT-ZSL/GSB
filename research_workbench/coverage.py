from __future__ import annotations

from typing import Mapping, Sequence

import numpy as np

from .models import Entry


REPRESENTATIVE_WEIGHTS = {
    "skill_coverage": 0.50,
    "outcome_type_coverage": 0.30,
    "cluster_average_similarity": 0.20,
}
REPRESENTATIVE_TIE_BREAK_RULE = "综合得分降序；完全并列时按条目标识升序。"


def _ratio_covered(
    owned: frozenset[str],
    query: frozenset[str],
) -> float:
    if not query:
        return 0.0
    return len(owned & query) / len(query)


def _cluster_average_similarity(
    entry_id: str,
    cluster_ids: Sequence[str],
    index_by_id: Mapping[str, int],
    matrix: np.ndarray,
) -> float:
    others = [other_id for other_id in cluster_ids if other_id != entry_id]
    if not others:
        return 1.0
    return float(
        sum(
            matrix[index_by_id[entry_id], index_by_id[other_id]]
            for other_id in others
        )
        / len(others)
    )


def select_cluster_representative(
    cluster_ids: Sequence[str],
    entries_by_id: Mapping[str, Entry],
    index_by_id: Mapping[str, int],
    matrix: np.ndarray,
    query_skill_families: frozenset[str],
    query_outcome_types: frozenset[str],
) -> tuple[str, dict[str, object]]:
    candidates: list[dict[str, object]] = []
    score_values: dict[str, tuple[float, float, float, float]] = {}
    for entry_id in cluster_ids:
        entry = entries_by_id[entry_id]
        skill_coverage = _ratio_covered(
            entry.skill_family_set, query_skill_families
        )
        type_coverage = _ratio_covered(
            entry.outcome_type_set, query_outcome_types
        )
        average_similarity = _cluster_average_similarity(
            entry_id, cluster_ids, index_by_id, matrix
        )
        combined_score = (
            REPRESENTATIVE_WEIGHTS["skill_coverage"] * skill_coverage
            + REPRESENTATIVE_WEIGHTS["outcome_type_coverage"] * type_coverage
            + REPRESENTATIVE_WEIGHTS["cluster_average_similarity"]
            * average_similarity
        )
        score_values[entry_id] = (
            skill_coverage,
            type_coverage,
            average_similarity,
            combined_score,
        )

    ordered_ids = sorted(cluster_ids, key=lambda item_id: (-score_values[item_id][3], item_id))
    for rank, entry_id in enumerate(ordered_ids, start=1):
        skill_coverage, type_coverage, average_similarity, combined_score = (
            score_values[entry_id]
        )
        candidates.append(
            {
                "rank": rank,
                "entry_id": entry_id,
                "scores": {
                    "skill_coverage": skill_coverage,
                    "outcome_type_coverage": type_coverage,
                    "cluster_average_similarity": average_similarity,
                },
                "combined_score": combined_score,
                "ties_resolved_by": (
                    REPRESENTATIVE_TIE_BREAK_RULE
                    if rank > 1
                    and abs(
                        combined_score
                        - score_values[ordered_ids[rank - 2]][3]
                    )
                    <= 1e-12
                    else None
                ),
            }
        )

    representative_id = ordered_ids[0]
    representative_scores = candidates[0]["scores"]
    basis = {
        "weights": dict(REPRESENTATIVE_WEIGHTS),
        "tie_break_rule": REPRESENTATIVE_TIE_BREAK_RULE,
        "query_skill_family_count": len(query_skill_families),
        "query_outcome_type_count": len(query_outcome_types),
        "selected_entry_id": representative_id,
        "selected_scores": representative_scores,
        "selected_combined_score": candidates[0]["combined_score"],
        "candidates": candidates,
    }
    return representative_id, basis


def _coverage_description(
    item_only_skills: Sequence[str],
    item_only_types: Sequence[str],
    representative_only_skills: Sequence[str],
    representative_only_types: Sequence[str],
    coverage_gap_skills: Sequence[str],
) -> str:
    def values(items: Sequence[str]) -> str:
        return "、".join(items) if items else "无"

    parts = [
        f"该条目拥有而代表缺少的技能词族：{values(item_only_skills)}",
        f"该条目拥有而代表缺少的成果类型：{values(item_only_types)}",
        f"代表拥有而该条目缺少的技能词族：{values(representative_only_skills)}",
        f"代表拥有而该条目缺少的成果类型：{values(representative_only_types)}",
    ]
    if coverage_gap_skills:
        parts.append(
            f"覆盖缺口：该条目独有的技能词族 {values(list(coverage_gap_skills))} "
            "在簇内其他条目中均未出现"
        )
    return "；".join(parts) + "。"


def analyze_cluster_coverage(
    cluster_ids: Sequence[str],
    representative_id: str,
    entries_by_id: Mapping[str, Entry],
    index_by_id: Mapping[str, int],
    matrix: np.ndarray,
) -> tuple[list[dict[str, object]], int, int]:
    representative = entries_by_id[representative_id]
    representative_skills = representative.skill_family_set
    representative_types = representative.outcome_type_set
    other_members = [entry_id for entry_id in cluster_ids if entry_id != representative_id]
    others_by_entry = {
        entry_id: entries_by_id[entry_id].skill_family_set
        for entry_id in other_members
    }

    differences: list[dict[str, object]] = []
    coverage_gap_entry_count = 0
    coverage_gap_skill_family_count = 0
    for entry_id in other_members:
        entry = entries_by_id[entry_id]
        item_only_skills = entry.skill_family_set - representative_skills
        item_only_types = entry.outcome_type_set - representative_types
        representative_only_skills = representative_skills - entry.skill_family_set
        representative_only_types = representative_types - entry.outcome_type_set

        other_skills_union = frozenset().union(
            *(others_by_entry[other_id] for other_id in other_members if other_id != entry_id)
        )
        unique_to_item = entry.skill_family_set - other_skills_union
        coverage_gap = bool(unique_to_item)
        if coverage_gap:
            coverage_gap_entry_count += 1
            coverage_gap_skill_family_count += len(unique_to_item)

        differences.append(
            {
                "entry_id": entry_id,
                "similarity_to_representative": float(
                    matrix[index_by_id[entry_id], index_by_id[representative_id]]
                ),
                "item_has_representative_lacks": {
                    "skill_family_ids": sorted(item_only_skills),
                    "outcome_types": sorted(item_only_types),
                },
                "representative_has_item_lacks": {
                    "skill_family_ids": sorted(representative_only_skills),
                    "outcome_types": sorted(representative_only_types),
                },
                "coverage_gap": coverage_gap,
                "coverage_gap_skill_family_ids": sorted(unique_to_item),
                "description": _coverage_description(
                    sorted(item_only_skills),
                    sorted(item_only_types),
                    sorted(representative_only_skills),
                    sorted(representative_only_types),
                    sorted(unique_to_item),
                ),
            }
        )
    differences.sort(
        key=lambda item: (
            -float(item["similarity_to_representative"]),
            str(item["entry_id"]),
        )
    )
    return differences, coverage_gap_entry_count, coverage_gap_skill_family_count
