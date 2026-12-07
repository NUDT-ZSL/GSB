"""离线评价指标：遗漏技能点覆盖率、NDCG@k、热度/冷启动分层与自助重采样区间。

相关性等级来自生成器内嵌真值 ground_truth（评价预言机，与推荐特征严格分离）：
- rel=2：命中目标中的关键步骤（扭矩复紧），或覆盖全部目标遗漏步骤
- rel=1：技能点真值关联存在且命中至少一个目标遗漏步骤
- rel=0：仅技能点相关但未命中任何目标遗漏步骤
"""

from __future__ import annotations

import zlib
from typing import Any

import numpy as np


def truth_relevance(
    truth: dict[str, Any] | None,
    resource_id: str,
    skill_id: str,
    target_steps: list[str],
    critical_ids: set[str],
) -> tuple[int, list[str], bool, float]:
    if not truth:
        return 0, [], False, 0.0
    link = truth.get("true_links", {}).get(resource_id, {}).get("links", {}).get(skill_id)
    if link is None:
        return 0, [], False, 0.0
    covers = set(link.get("covers_steps", []))
    target = set(target_steps)
    hits = sorted(covers & target)
    critical_target = critical_ids & target
    critical_hit = bool(critical_target & covers)
    strength = float(link.get("strength", 0.0))
    if critical_hit or (bool(target) and set(hits) == target):
        rel = 2
    elif hits:
        rel = 1
    else:
        rel = 0
    return rel, hits, critical_hit, strength


def dcg_at_k(rels: list[int], k: int) -> float:
    total = 0.0
    for index, rel in enumerate(rels[:k]):
        total += (2.0 ** rel - 1.0) / np.log2(index + 2)
    return float(total)


def ndcg_at_k(
    ordered_ids: list[str],
    relevance: dict[str, int],
    ideal_ids: list[str],
    k: int,
) -> float:
    actual_rels = [relevance.get(rid, 0) for rid in ordered_ids]
    ideal_rels = [relevance.get(rid, 0) for rid in ideal_ids]
    idcg = dcg_at_k(ideal_rels, k)
    if idcg <= 0:
        return 0.0
    return dcg_at_k(actual_rels, k) / idcg


def bootstrap_ci(
    values: list[float] | np.ndarray,
    iterations: int,
    seed: int,
    ci: float = 0.95,
) -> tuple[float, float, float] | None:
    """对样本级指标做有放回自助重采样，返回 (均值, 下限, 上限)。"""
    arr = np.asarray(values, dtype=float)
    n = arr.size
    if n == 0:
        return None
    mean = float(arr.mean())
    if iterations <= 0 or n == 1:
        return mean, mean, mean
    rng = np.random.default_rng(seed)
    indices = rng.integers(0, n, size=(iterations, n))
    replicate_means = arr[indices].mean(axis=1)
    tail = (1.0 - ci) / 2.0 * 100.0
    low = float(np.percentile(replicate_means, tail))
    high = float(np.percentile(replicate_means, 100.0 - tail))
    return mean, low, high


def _stable_seed(base: int, *parts: str | int) -> int:
    digest = zlib.crc32("|".join(str(p) for p in parts).encode("utf-8"))
    return int(base) + digest % 1_000_000


def evaluate_samples(
    data: dict[str, Any],
    evidence_list: list[dict[str, Any]],
    heat_tiers: dict[str, str],
    full_counts: dict[str, int],
    config: Any,
    truth: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """逐样本计算我方约束排序与旧热门基线的覆盖率/NDCG，并标注分层。"""
    skills_by_id = {skill["skill_id"]: skill for skill in data["skills"]}
    metrics_rows: list[dict[str, Any]] = []

    for evidence in evidence_list:
        sample = evidence["sample"]
        skill_id = sample["skill_id"]
        skill = skills_by_id[skill_id]
        critical_ids = {step["step_id"] for step in skill["steps"] if step.get("critical")}
        target_steps = sample["target_steps"]

        ranked_rows = evidence["ranking"]
        our_ids = [row["resource_id"] for row in ranked_rows]

        relevance: dict[str, int] = {}
        strength_by_id: dict[str, float] = {}
        step_hit_flags: dict[str, bool] = {}
        critical_flags: dict[str, bool] = {}
        for row in ranked_rows:
            rid = row["resource_id"]
            rel, _hits, crit_hit, strength = truth_relevance(
                truth, rid, skill_id, target_steps, critical_ids)
            relevance[rid] = rel
            strength_by_id[rid] = strength
            step_hit_flags[rid] = rel >= 1
            critical_flags[rid] = crit_hit

        ideal_ids = sorted(
            our_ids,
            key=lambda rid: (-relevance.get(rid, 0), -strength_by_id.get(rid, 0.0), rid),
        )
        k = config.k
        our_ndcg = ndcg_at_k(our_ids, relevance, ideal_ids, k)
        our_topk = our_ids[:k]
        our_coverage = 1.0 if any(step_hit_flags.get(rid, False) for rid in our_topk) else 0.0
        our_critical = 1.0 if any(critical_flags.get(rid, False) for rid in our_topk) else 0.0
        full_target_set = set(target_steps)
        our_full = 0.0
        for rid in our_topk:
            link = (truth or {}).get("true_links", {}).get(rid, {}).get("links", {}).get(skill_id)
            if link and full_target_set and full_target_set.issubset(set(link.get("covers_steps", []))):
                our_full = 1.0
                break

        # 旧推荐基线：仅按全量观看热度降序（同热度 resource_id 升序）
        baseline_ids = sorted(
            our_ids,
            key=lambda rid: (-int(full_counts.get(rid, 0)), rid),
        )
        baseline_ndcg = ndcg_at_k(baseline_ids, relevance, ideal_ids, k)
        baseline_topk = baseline_ids[:k]
        baseline_coverage = 1.0 if any(step_hit_flags.get(rid, False) for rid in baseline_topk) else 0.0
        baseline_critical = 1.0 if any(critical_flags.get(rid, False) for rid in baseline_topk) else 0.0
        baseline_full = 0.0
        for rid in baseline_topk:
            link = (truth or {}).get("true_links", {}).get(rid, {}).get("links", {}).get(skill_id)
            if link and full_target_set and full_target_set.issubset(set(link.get("covers_steps", []))):
                baseline_full = 1.0
                break

        # 样本热度层：取真值下对该需求最优的目标资源所属热度层
        target_candidates = [
            rid for rid in our_ids
            if relevance.get(rid, 0) >= 1
        ]
        if target_candidates:
            target_resource_id = sorted(
                target_candidates,
                key=lambda rid: (-relevance.get(rid, 0), -strength_by_id.get(rid, 0.0), rid),
            )[0]
            target_tier = heat_tiers.get(target_resource_id, "unknown")
        else:
            target_resource_id = ""
            target_tier = "uncovered"

        top1_id = our_ids[0] if our_ids else ""
        metrics_rows.append({
            "sample_id": sample["sample_id"],
            "student_id": sample["student_id"],
            "skill_id": skill_id,
            "segment": sample["segment"],
            "track": sample["track"],
            "target_heat_tier": target_tier,
            "target_resource_id": target_resource_id,
            "n_candidates": len(our_ids),
            "k": k,
            "our_coverage_at_k": our_coverage,
            "our_critical_coverage_at_k": our_critical,
            "our_full_target_coverage_at_k": our_full,
            "our_ndcg_at_k": round(our_ndcg, 6),
            "our_topk_ids": ";".join(our_topk),
            "our_top1_resource_id": top1_id,
            "our_top1_heat_tier": heat_tiers.get(top1_id, "unknown"),
            "baseline_coverage_at_k": baseline_coverage,
            "baseline_critical_coverage_at_k": baseline_critical,
            "baseline_full_target_coverage_at_k": baseline_full,
            "baseline_ndcg_at_k": round(baseline_ndcg, 6),
            "baseline_topk_ids": ";".join(baseline_topk),
        })
    metrics_rows.sort(key=lambda row: row["sample_id"])
    return metrics_rows


STRATIFIED_FIELDS = [
    "ranker", "scope", "segment", "heat_tier", "n_samples",
    "coverage_mean", "coverage_ci_low", "coverage_ci_high",
    "ndcg_mean", "ndcg_ci_low", "ndcg_ci_high",
    "bootstrap_iterations", "bootstrap_seed",
]


def _group_keys(rows: list[dict[str, Any]]) -> list[tuple[str, str, str]]:
    segment_values = sorted({row["segment"] for row in rows})
    tier_values = sorted({row["target_heat_tier"] for row in rows})
    keys: list[tuple[str, str, str]] = [("overall", "ALL", "ALL")]
    keys.extend(("segment", seg, "ALL") for seg in segment_values)
    keys.extend(("heat_tier", "ALL", tier) for tier in tier_values)
    for seg in segment_values:
        for tier in tier_values:
            keys.append(("segment_heat", seg, tier))
    return keys


def aggregate_stratified(
    sample_metrics: list[dict[str, Any]],
    config: Any,
) -> list[dict[str, Any]]:
    """按学员冷启动分层 × 目标资源热度长尾分层聚合指标并给出自助区间。"""
    rows_out: list[dict[str, Any]] = []
    keys = _group_keys(sample_metrics)
    for ranker, cov_key, ndcg_key in (
        ("our", "our_coverage_at_k", "our_ndcg_at_k"),
        ("hot_baseline", "baseline_coverage_at_k", "baseline_ndcg_at_k"),
    ):
        for scope, segment, tier in keys:
            def in_group(row: dict[str, Any], scope: str = scope,
                         segment: str = segment, tier: str = tier) -> bool:
                if scope == "overall":
                    return True
                if scope == "segment":
                    return row["segment"] == segment
                if scope == "heat_tier":
                    return row["target_heat_tier"] == tier
                return row["segment"] == segment and row["target_heat_tier"] == tier

            group = [row for row in sample_metrics if in_group(row)]
            if not group:
                continue
            seed_cov = _stable_seed(config.bootstrap_seed, ranker, scope, segment, tier, "cov")
            seed_ndcg = _stable_seed(config.bootstrap_seed, ranker, scope, segment, tier, "ndcg")
            cov_ci = bootstrap_ci(
                [row[cov_key] for row in group],
                config.bootstrap_iterations, seed_cov, config.bootstrap_ci)
            ndcg_ci = bootstrap_ci(
                [row[ndcg_key] for row in group],
                config.bootstrap_iterations, seed_ndcg, config.bootstrap_ci)
            rows_out.append({
                "ranker": ranker,
                "scope": scope,
                "segment": segment,
                "heat_tier": tier,
                "n_samples": len(group),
                "coverage_mean": round(cov_ci[0], 6),
                "coverage_ci_low": round(cov_ci[1], 6),
                "coverage_ci_high": round(cov_ci[2], 6),
                "ndcg_mean": round(ndcg_ci[0], 6),
                "ndcg_ci_low": round(ndcg_ci[1], 6),
                "ndcg_ci_high": round(ndcg_ci[2], 6),
                "bootstrap_iterations": config.bootstrap_iterations,
                "bootstrap_seed": config.bootstrap_seed,
            })
    rows_out.sort(key=lambda row: (
        row["ranker"],
        ("overall", "segment", "heat_tier", "segment_heat").index(row["scope"]),
        row["segment"], row["heat_tier"],
    ))
    return rows_out


TIER_REACH_FIELDS = [
    "heat_tier", "n_samples", "n_with_relevant_in_tier",
    "our_topk_hit", "our_tier_reach", "our_reach_ci_low", "our_reach_ci_high",
    "baseline_topk_hit", "baseline_tier_reach",
]


STUDENT_METRICS_FIELDS = [
    "student_id", "segment", "n_omission_skills",
    "our_coverage_mean", "our_critical_coverage_mean",
    "our_full_target_coverage_mean", "our_ndcg_mean",
    "baseline_coverage_mean", "baseline_ndcg_mean",
]


def aggregate_student_metrics(
    sample_metrics: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """把学员×技能点样本指标汇总到学员级（该学员全部遗漏技能点的均值）。"""
    by_student: dict[str, list[dict[str, Any]]] = {}
    for row in sample_metrics:
        by_student.setdefault(row["student_id"], []).append(row)
    out: list[dict[str, Any]] = []
    for student_id in sorted(by_student):
        rows = by_student[student_id]
        segment = rows[0]["segment"]

        def mean(key: str) -> float:
            return round(float(np.mean([float(r[key]) for r in rows])), 6)

        out.append({
            "student_id": student_id,
            "segment": segment,
            "n_omission_skills": len(rows),
            "our_coverage_mean": mean("our_coverage_at_k"),
            "our_critical_coverage_mean": mean("our_critical_coverage_at_k"),
            "our_full_target_coverage_mean": mean("our_full_target_coverage_at_k"),
            "our_ndcg_mean": mean("our_ndcg_at_k"),
            "baseline_coverage_mean": mean("baseline_coverage_at_k"),
            "baseline_ndcg_mean": mean("baseline_ndcg_at_k"),
        })
    return out


def aggregate_tier_reach(
    data: dict[str, Any],
    evidence_list: list[dict[str, Any]],
    sample_metrics: list[dict[str, Any]],
    heat_tiers: dict[str, str],
    config: Any,
    truth: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """按资源热度层统计：存在该层真值相关资源的样本中，Top-k 是否命中该层资源。"""
    skills_by_id = {skill["skill_id"]: skill for skill in data["skills"]}
    metric_by_sample = {row["sample_id"]: row for row in sample_metrics}
    tier_values = sorted(set(heat_tiers.values()) | {"uncovered"})
    out: list[dict[str, Any]] = []
    for tier in tier_values:
        denominators: list[int] = []
        our_hits: list[float] = []
        base_hits = 0
        our_hit_count = 0
        for evidence in evidence_list:
            sample = evidence["sample"]
            skill = skills_by_id[sample["skill_id"]]
            critical_ids = {s["step_id"] for s in skill["steps"] if s.get("critical")}
            relevant_tier_rids = [
                row["resource_id"] for row in evidence["ranking"]
                if heat_tiers.get(row["resource_id"], "unknown") == tier
                and truth_relevance(truth, row["resource_id"], sample["skill_id"],
                                    sample["target_steps"], critical_ids)[0] >= 1
            ]
            if not relevant_tier_rids:
                continue
            denominators.append(1)
            sm = metric_by_sample[sample["sample_id"]]
            our_top = set(sm["our_topk_ids"].split(";")) if sm["our_topk_ids"] else set()
            base_top = set(sm["baseline_topk_ids"].split(";")) if sm["baseline_topk_ids"] else set()
            our_hit = 1 if our_top & set(relevant_tier_rids) else 0
            base_hit = 1 if base_top & set(relevant_tier_rids) else 0
            our_hits.append(float(our_hit))
            our_hit_count += our_hit
            base_hits += base_hit
        n_den = len(denominators)
        if n_den == 0:
            continue
        ci = bootstrap_ci(our_hits, config.bootstrap_iterations,
                           _stable_seed(config.bootstrap_seed, "tier-reach", tier),
                           config.bootstrap_ci)
        out.append({
            "heat_tier": tier,
            "n_samples": len(evidence_list),
            "n_with_relevant_in_tier": n_den,
            "our_topk_hit": our_hit_count,
            "our_tier_reach": round(our_hit_count / n_den, 6),
            "our_reach_ci_low": round(ci[1], 6) if ci else "",
            "our_reach_ci_high": round(ci[2], 6) if ci else "",
            "baseline_topk_hit": base_hits,
            "baseline_tier_reach": round(base_hits / n_den, 6),
        })
    out.sort(key=lambda row: {"hot": 0, "mid": 1, "long_tail": 2, "uncovered": 3}.get(
        row["heat_tier"], 9))
    return out
