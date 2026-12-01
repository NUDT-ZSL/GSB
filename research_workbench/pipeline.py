from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict
from pathlib import Path
from typing import Any, Iterable, Mapping

import numpy as np

from .clustering import (
    TIE_BREAK_RULE,
    build_dendrogram,
    cut_at_threshold,
    scan_thresholds,
)
from .coverage import (
    REPRESENTATIVE_TIE_BREAK_RULE,
    REPRESENTATIVE_WEIGHTS,
    analyze_cluster_coverage,
    select_cluster_representative,
)
from .models import Entry
from .normalization import (
    TRADITIONAL_TO_SIMPLIFIED,
    SkillLexicon,
    normalize_skill_phrase,
    normalize_text,
    title_fragments,
)
from .similarity import (
    NEUTRAL_COMPONENT_SIMILARITY,
    NEUTRAL_TYPE_WEIGHT,
    SKILL_BASE_WEIGHT,
    TITLE_BASE_WEIGHT,
    TYPE_FUSION_WEIGHT,
    jaccard,
    normalize_type_weights,
    similarity_matrix,
)


def _string_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, Iterable):
        return [str(item) for item in value if item is not None]
    return [str(value)]


def _normalize_label(value: str) -> str:
    fragments = title_fragments(value)
    return " ".join(fragments)


def _read_entries(
    raw_entries: list[Mapping[str, Any]],
    lexicon: SkillLexicon,
) -> tuple[list[Entry], list[Entry]]:
    entries: list[Entry] = []
    manual_queue: list[Entry] = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(raw_entries, start=1):
        entry_id = str(raw.get("id") or raw.get("entry_id") or f"E{index:04d}")
        if entry_id in seen_ids:
            raise ValueError(f"duplicate entry id: {entry_id}")
        seen_ids.add(entry_id)

        title = str(raw.get("title", ""))
        abstract = str(raw.get("abstract", ""))
        raw_skills = tuple(
            _string_list(
                raw.get("skills", raw.get("skill_keywords", raw.get("skill_terms", [])))
            )
        )
        raw_outcome_types = _string_list(
            raw.get("outcome_types", raw.get("result_types", raw.get("types", [])))
        )
        outcome_types = tuple(
            sorted(
                {
                    normalized
                    for value in raw_outcome_types
                    if (normalized := _normalize_label(value))
                }
            )
        )
        skill_families = lexicon.map_terms(raw_skills)
        fragments = tuple(title_fragments(title))
        known_keys = {
            "id",
            "entry_id",
            "title",
            "abstract",
            "skills",
            "skill_keywords",
            "skill_terms",
            "outcome_types",
            "result_types",
            "types",
            "source",
        }
        extra = {key: value for key, value in raw.items() if key not in known_keys}
        entry = Entry(
            entry_id=entry_id,
            title=title,
            abstract=abstract,
            raw_skills=raw_skills,
            outcome_types=outcome_types,
            skill_families=skill_families,
            title_fragments=fragments,
            source=str(raw.get("source", "")),
            extra=extra,
        )
        entries.append(entry)
        if not entry.skill_families and not entry.outcome_types:
            manual_queue.append(entry)
    return entries, manual_queue


def _query_parts(data: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    query_intent = dict(data.get("query_intent", data.get("query", {})) or {})
    raw_weights = query_intent.get(
        "outcome_type_weights",
        data.get("outcome_type_weights", data.get("type_weights", {})),
    )
    if not isinstance(raw_weights, Mapping):
        raise ValueError("outcome_type_weights must be an object")
    normalized_keys: dict[str, float] = {}
    for raw_key, raw_value in raw_weights.items():
        normalized_key = _normalize_label(str(raw_key))
        if not normalized_key:
            continue
        normalized_keys[normalized_key] = max(
            normalized_keys.get(normalized_key, 0.0), float(raw_value)
        )
    raw_converted, normalized_weights = normalize_type_weights(normalized_keys)
    return query_intent, {
        "raw_to_normalized_outcome_type": {
            str(raw_key): _normalize_label(str(raw_key))
            for raw_key in raw_weights
        },
        "raw_weights": raw_converted,
        "normalized_weights": normalized_weights,
    }


def _threshold_config(data: Mapping[str, Any]) -> tuple[float, float, dict[str, Any]]:
    clustering_config = dict(data.get("clustering", {}) or {})
    threshold = float(
        clustering_config.get(
            "similarity_threshold",
            data.get("similarity_threshold", 0.50),
        )
    )
    if not math.isfinite(threshold) or not 0.0 <= threshold <= 1.0:
        raise ValueError("similarity_threshold must be within [0, 1]")
    duplicate_threshold = float(
        clustering_config.get(
            "title_duplicate_threshold",
            data.get("title_duplicate_threshold", threshold),
        )
    )
    if not math.isfinite(duplicate_threshold) or not 0.0 <= duplicate_threshold <= 1.0:
        raise ValueError("title_duplicate_threshold must be within [0, 1]")

    scan_config = dict(clustering_config.get("threshold_scan", {}) or {})
    if scan_config.get("points"):
        points = sorted({float(point) for point in scan_config["points"]})
        scan_rule = {"mode": "points", "points": points}
    else:
        start = float(scan_config.get("start", max(0.0, threshold - 0.20)))
        stop = float(scan_config.get("stop", min(1.0, threshold + 0.20)))
        step = float(scan_config.get("step", 0.05))
        if step <= 0.0:
            raise ValueError("threshold_scan.step must be positive")
        if start > stop:
            raise ValueError("threshold_scan.start must not exceed stop")
        count = int(math.floor((stop - start) / step + 1e-9))
        points = [round(start + index * step, 10) for index in range(count + 1)]
        if points and points[-1] < stop - 1e-9:
            points.append(round(stop, 10))
        scan_rule = {
            "mode": "range",
            "start": start,
            "stop": stop,
            "step": step,
            "points": points,
        }
    return threshold, duplicate_threshold, scan_rule


def _entry_json(entry: Entry) -> dict[str, Any]:
    return {
        "id": entry.entry_id,
        "title": entry.title,
        "abstract": entry.abstract,
        "source": entry.source,
        "raw_skills": list(entry.raw_skills),
        "skill_family_ids": list(entry.skill_families),
        "outcome_types": list(entry.outcome_types),
        "normalized_title_fragments": list(entry.title_fragments),
        "normalized_title": " ".join(entry.title_fragments),
        "skill_families_missing": not entry.skill_families,
        "outcome_types_missing": not entry.outcome_types,
        **({"extra": entry.extra} if entry.extra else {}),
    }


def _merge_json(merge: Any) -> dict[str, Any]:
    return {
        "iteration": merge.iteration,
        "left_cluster_id": merge.left_cluster_id,
        "right_cluster_id": merge.right_cluster_id,
        "merged_cluster_id": merge.merged_cluster_id,
        "left_members": list(merge.left_members),
        "right_members": list(merge.right_members),
        "merged_members": list(merge.merged_members),
        "complete_linkage_similarity": merge.complete_linkage_similarity,
        "runner_up_similarity": merge.runner_up_similarity,
        "tied_pair_count": merge.tied_pair_count,
        "tie_break_applied": merge.tie_break_applied,
        "tie_break_rule": merge.tie_break_rule,
        "tied_candidates": [
            {
                "left_members": list(left_members),
                "right_members": list(right_members),
                "complete_linkage_similarity": similarity,
            }
            for left_members, right_members, similarity in merge.tied_candidates
        ],
    }


def _round_floats(value: Any, digits: int = 8) -> Any:
    if isinstance(value, float):
        rounded = round(value, digits)
        return 0.0 if rounded == -0.0 else rounded
    if isinstance(value, dict):
        return {key: _round_floats(item, digits) for key, item in value.items()}
    if isinstance(value, list):
        return [_round_floats(item, digits) for item in value]
    return value


def run_workbench(input_path: str | Path, output_path: str | Path) -> dict[str, Any]:
    input_path = Path(input_path)
    output_path = Path(output_path)
    raw_bytes = input_path.read_bytes()
    data = json.loads(raw_bytes.decode("utf-8"))
    raw_entries = data.get("entries")
    if not isinstance(raw_entries, list):
        raise ValueError("input JSON must contain an entries array")

    query_intent, type_info = _query_parts(data)
    lexicon = SkillLexicon.from_query(query_intent)
    entries, manual_entries = _read_entries(raw_entries, lexicon)
    entries_by_id = {entry.entry_id: entry for entry in entries}

    threshold, duplicate_threshold, scan_rule = _threshold_config(data)
    query_skill_families = lexicon.query_family_ids
    normalized_type_weights: dict[str, float] = type_info["normalized_weights"]
    query_outcome_types = frozenset(normalized_type_weights)

    eligible_entries = [
        entry
        for entry in entries
        if entry.entry_id not in {manual.entry_id for manual in manual_entries}
    ]
    eligible_entries.sort(key=lambda entry: entry.entry_id)
    eligible_ids = [entry.entry_id for entry in eligible_entries]
    index_by_id = {entry_id: index for index, entry_id in enumerate(eligible_ids)}

    matrix = similarity_matrix(eligible_entries, normalized_type_weights)
    dendrogram = (
        build_dendrogram(eligible_ids, matrix)
        if eligible_ids
        else None
    )
    if dendrogram is not None:
        cut = cut_at_threshold(dendrogram, matrix, threshold)
        sensitivity = scan_thresholds(dendrogram, matrix, scan_rule["points"])
        raw_clusters = cut.clusters
    else:
        cut = None
        sensitivity = {
            "observations": [],
            "candidate_cluster_counts": [],
            "multiple_cluster_counts_observed": False,
        }
        raw_clusters = ()

    selected_clusters: list[dict[str, Any]] = []
    for cluster_ids in raw_clusters:
        representative_id, basis = select_cluster_representative(
            cluster_ids,
            entries_by_id,
            index_by_id,
            matrix,
            query_skill_families,
            query_outcome_types,
        )
        differences, gap_count, gap_family_count = analyze_cluster_coverage(
            cluster_ids,
            representative_id,
            entries_by_id,
            index_by_id,
            matrix,
        )
        representative = entries_by_id[representative_id]
        loser_ids = sorted(
            (entry_id for entry_id in cluster_ids if entry_id != representative_id),
            key=lambda entry_id: (
                -float(matrix[index_by_id[entry_id], index_by_id[representative_id]]),
                entry_id,
            ),
        )
        serialized_entries: list[dict[str, Any]] = [
            {
                **_entry_json(representative),
                "role": "representative",
                "similarity_to_representative": 1.0,
            }
        ]
        for entry_id in loser_ids:
            serialized_entries.append(
                {
                    **_entry_json(entries_by_id[entry_id]),
                    "role": "member",
                    "similarity_to_representative": float(
                        matrix[index_by_id[entry_id], index_by_id[representative_id]]
                    ),
                }
            )
        selected_clusters.append(
            {
                "representative_id": representative_id,
                "entry_count": len(cluster_ids),
                "member_ids": list(cluster_ids),
                "representative": serialized_entries[0],
                "representative_basis": basis,
                "entries": serialized_entries,
                "coverage_differences": differences,
                "coverage_gap_count": gap_count,
                "coverage_gap_skill_family_count": gap_family_count,
                "coverage_gap_entry_ids": [
                    item["entry_id"]
                    for item in differences
                    if item["coverage_gap"]
                ],
            }
        )

    selected_clusters.sort(
        key=lambda cluster: (
            str(cluster["representative_id"]),
            tuple(cluster["member_ids"]),
        )
    )
    for number, cluster in enumerate(selected_clusters, start=1):
        cluster["cluster_id"] = f"cluster_{number:03d}"

    entry_to_cluster = {
        entry_id: cluster["cluster_id"]
        for cluster in selected_clusters
        for entry_id in cluster["member_ids"]
    }

    suspected_duplicates: list[dict[str, Any]] = []
    for left_pos, left_id in enumerate(eligible_ids):
        left = entries_by_id[left_id]
        for right_id in eligible_ids[left_pos + 1 :]:
            right = entries_by_id[right_id]
            title_similarity = jaccard(
                left.title_fragment_set, right.title_fragment_set
            )
            if title_similarity + 1e-12 < duplicate_threshold:
                continue
            suspected_duplicates.append(
                {
                    "left_id": left_id,
                    "right_id": right_id,
                    "title_similarity": title_similarity,
                    "threshold": duplicate_threshold,
                    "left_cluster_id": entry_to_cluster.get(left_id),
                    "right_cluster_id": entry_to_cluster.get(right_id),
                    "same_cluster": entry_to_cluster.get(left_id)
                    == entry_to_cluster.get(right_id),
                }
            )
    suspected_duplicates.sort(
        key=lambda item: (
            -float(item["title_similarity"]),
            str(item["left_id"]),
            str(item["right_id"]),
        )
    )
    duplicate_entry_ids = sorted(
        {
            entry_id
            for item in suspected_duplicates
            for entry_id in (item["left_id"], item["right_id"])
        }
    )

    manual_queue_json = []
    manual_entry_ids = {entry.entry_id for entry in manual_entries}
    for entry in sorted(manual_entries, key=lambda item: item.entry_id):
        manual_queue_json.append(
            {
                **_entry_json(entry),
                "reasons": [
                    "技能词全部缺失",
                    "成果类型全部缺失",
                ],
                "action": "待人工补录后重新聚类",
            }
        )

    total_cluster_members = sum(cluster["entry_count"] for cluster in selected_clusters)
    cluster_summaries = [
        {
            "cluster_id": cluster["cluster_id"],
            "entry_count": cluster["entry_count"],
            "representative_id": cluster["representative_id"],
            "coverage_gap_count": cluster["coverage_gap_count"],
            "coverage_gap_entry_ids": cluster["coverage_gap_entry_ids"],
            "member_ids": cluster["member_ids"],
        }
        for cluster in selected_clusters
    ]
    coverage_gap_entry_ids = sorted(
        {
            entry_id
            for cluster in selected_clusters
            for entry_id in cluster["coverage_gap_entry_ids"]
        }
    )
    covered_query_skill_families = sorted(
        set().union(
            *(entries_by_id[entry_id].skill_family_set for entry_id in eligible_ids)
        )
        & set(query_skill_families)
        if eligible_ids
        else set()
    )
    uncovered_query_skill_families = sorted(
        set(query_skill_families) - set(covered_query_skill_families)
    )
    differentiation_warning = (
        "区分度不足" if len(selected_clusters) == 1 else None
    )
    summary = {
        "cluster_count": len(selected_clusters),
        "cluster_member_sum": total_cluster_members,
        "clustered_entry_count": len(eligible_ids),
        "cluster_member_sum_matches_partition": total_cluster_members
        == len(eligible_ids),
        "clusters": cluster_summaries,
        "coverage_gap_count": len(coverage_gap_entry_ids),
        "coverage_gap_entry_ids": coverage_gap_entry_ids,
        "coverage_gap_skill_family_count": sum(
            cluster["coverage_gap_skill_family_count"]
            for cluster in selected_clusters
        ),
        "manual_completion_count": len(manual_entries),
        "manual_completion_entry_ids": sorted(
            entry.entry_id for entry in manual_entries
        ),
        "neutral_skill_entry_count": sum(
            1 for entry_id in eligible_ids if not entries_by_id[entry_id].skill_families
        ),
        "neutral_outcome_type_entry_count": sum(
            1 for entry_id in eligible_ids if not entries_by_id[entry_id].outcome_types
        ),
        "suspected_duplicate_count": len(duplicate_entry_ids),
        "suspected_duplicate_entry_ids": duplicate_entry_ids,
        "suspected_duplicate_pair_count": len(suspected_duplicates),
        "query_skill_family_count": len(query_skill_families),
        "covered_query_skill_family_count": len(covered_query_skill_families),
        "covered_query_skill_family_ids": covered_query_skill_families,
        "uncovered_query_skill_family_ids": uncovered_query_skill_families,
        "differentiation_warning": differentiation_warning,
        "alerts": [differentiation_warning] if differentiation_warning else [],
    }

    stop_decision: dict[str, Any]
    if dendrogram is None:
        stop_decision = {
            "merged": False,
            "reason": "无可参与聚类的条目",
        }
    elif cut.next_merge is None:
        stop_decision = {
            "merged": False,
            "reason": "所有条目已合并为单一簇",
            "threshold": threshold,
        }
    else:
        stop_decision = {
            "merged": False,
            "reason": "下一候选簇的完全连接相似度低于阈值",
            "threshold": threshold,
            "candidate_complete_linkage_similarity": cut.next_merge.complete_linkage_similarity,
            "candidate_clusters": [
                list(cut.next_merge.left_members),
                list(cut.next_merge.right_members),
            ],
        }

    output = {
        "schema_version": "1.0",
        "input_sha256": hashlib.sha256(raw_bytes).hexdigest(),
        "reproducible": True,
        "parameters": {
            "similarity_threshold": threshold,
            "title_duplicate_threshold": duplicate_threshold,
            "similarity_formula": {
                "title_base_weight": TITLE_BASE_WEIGHT,
                "skill_base_weight": SKILL_BASE_WEIGHT,
                "title_component": "规范化标题片元 Jaccard",
                "skill_component": "技能词族 Jaccard",
                "base_similarity": "0.5 * title_jaccard + 0.5 * skill_jaccard",
                "type_fusion_weight": TYPE_FUSION_WEIGHT,
                "shared_type_weight": "两目共有成果类型查询权重的均值",
                "neutral_component_similarity": NEUTRAL_COMPONENT_SIMILARITY,
                "neutral_type_weight": NEUTRAL_TYPE_WEIGHT,
                "final_similarity": (
                    "0.8 * base_similarity + 0.2 * shared_type_weight"
                ),
                "missing_policy": (
                    "仅缺技能词或仅缺成果类型时以中性分参与；"
                    "两类字段同时为空才进入待补录队列"
                ),
            },
            "representative_weights": dict(REPRESENTATIVE_WEIGHTS),
            "representative_tie_break_rule": REPRESENTATIVE_TIE_BREAK_RULE,
            "complete_linkage_tie_break_rule": TIE_BREAK_RULE,
            "threshold_scan_rule": scan_rule,
        },
        "normalization": {
            "unicode_form": "NFKC",
            "case_handling": "casefold",
            "traditional_to_simplified": dict(
                sorted(TRADITIONAL_TO_SIMPLIFIED.items())
            ),
            "title_fragment_rule": (
                "NFKC、繁转简、casefold 后按空白/标点/符号切分；"
                "相邻 CJK 与拉丁字母亦在脚本边界切分"
            ),
            "skill_family_mapping": {
                "families": lexicon.family_descriptions,
                "raw_to_family": dict(sorted(lexicon.raw_to_family.items())),
                "unmapped_terms": dict(sorted(lexicon.unknown_terms.items())),
                "superset_policy": "命中的最长规范词/别名包含关系归入对应上位词族",
            },
            "outcome_type_mapping": type_info,
            "entries": [
                {
                    **_entry_json(entry),
                    "eligible_for_clustering": entry.entry_id in entry_to_cluster,
                    "manual_completion_required": entry.entry_id
                    in manual_entry_ids,
                }
                for entry in sorted(entries, key=lambda item: item.entry_id)
            ],
        },
        "clusters": selected_clusters,
        "manual_completion_queue": manual_queue_json,
        "suspected_duplicates": suspected_duplicates,
        "threshold_sensitivity": sensitivity,
        "algorithm_trace": {
            "tie_break_rule": TIE_BREAK_RULE,
            "dendrogram_merges": (
                [_merge_json(merge) for merge in dendrogram.merges]
                if dendrogram is not None
                else []
            ),
            "executed_merge_count": cut.executed_merge_count if cut is not None else 0,
            "stop_decision": stop_decision,
        },
        "coverage_summary": summary,
    }
    output = _round_floats(output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(output, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return output
