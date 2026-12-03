from __future__ import annotations

from dataclasses import dataclass
from typing import Any
import sys

import numpy as np

from .config import (
    COOCCURRENCE_THRESHOLD,
    DOMINANT_INFLUENCE_THRESHOLD,
    FORBIDDEN_JOINT_SHIFT,
    LABEL_ORDER,
    SEED,
    WATER_CLASS,
)
from .models import ensemble_proba, fit_ensemble

WATER_INDEX = LABEL_ORDER.index(WATER_CLASS)
DECISION_THRESHOLD = 0.5


def _direction(delta: float) -> str:
    if delta > 1e-12:
        return "positive_presence_raises_water"
    if delta < -1e-12:
        return "negative_presence_suppresses_water"
    return "neutral"


def _truth_for_version(record: dict[str, Any], version: str) -> dict[str, Any]:
    truth = record.get("embedded_truth", {})
    if version == "v1":
        return {
            "oracle_delta": truth.get("oracle_v1_water_delta"),
            "expected_rank": truth.get("expected_v1_abs_rank"),
            "role": truth.get("attribution_role", ""),
        }
    return {
        "oracle_delta": truth.get("oracle_v2_water_delta"),
        "expected_rank": truth.get("expected_v2_abs_rank"),
        "role": truth.get("attribution_role", ""),
    }


@dataclass
class InfluenceResult:
    version: str
    target_page_id: str
    target_class: str
    convention: str
    dominant_threshold: float
    baseline_water_probability: float
    baseline_predicted_label: str
    records: list[dict[str, Any]]
    by_id: dict[str, dict[str, Any]]

    def to_report(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "target_page_id": self.target_page_id,
            "target_class": self.target_class,
            "sign_convention": self.convention,
            "dominant_rule": (
                f"abs(influence_delta) >= {self.dominant_threshold:.3f} probability points; "
                "rank is descending by absolute influence"
            ),
            "dominant_threshold": self.dominant_threshold,
            "baseline_water_probability": self.baseline_water_probability,
            "baseline_predicted_label": self.baseline_predicted_label,
            "influence_records": self.records,
        }


def compute_loo_influence(
    *,
    version: str,
    target_record: dict[str, Any],
    target_X: np.ndarray,
    train_records: list[dict[str, Any]],
    X_train: np.ndarray,
    y_train: list[str],
    weights: dict[str, float],
    full_fitted: dict[str, Any],
    seed: int = SEED,
    dominant_threshold: float = DOMINANT_INFLUENCE_THRESHOLD,
    verbose: bool = False,
) -> InfluenceResult:
    target_proba_full = ensemble_proba(full_fitted, target_X.reshape(1, -1), weights)[0]
    baseline_water = float(target_proba_full[WATER_INDEX])
    baseline_label = LABEL_ORDER[int(np.argmax(target_proba_full))]

    records: list[dict[str, Any]] = []
    n_samples = len(train_records)
    y_values = np.asarray(y_train)
    for leave_index, sample in enumerate(train_records):
        keep = np.ones(n_samples, dtype=bool)
        keep[leave_index] = False
        loo_fitted = fit_ensemble(X_train[keep], y_values[keep], seed=seed)
        loo_proba = ensemble_proba(loo_fitted, target_X.reshape(1, -1), weights)[0]
        p_water_loo = float(loo_proba[WATER_INDEX])
        influence_delta = baseline_water - p_water_loo
        loo_label = LABEL_ORDER[int(np.argmax(loo_proba))]
        truth = _truth_for_version(sample, version)
        record = {
            "sample_id": sample["page_id"],
            "source_id": sample["source_id"],
            "source_name": sample["source_name"],
            "sample_label": sample["label"],
            "version": version,
            "p_water_full": round(baseline_water, 8),
            "p_water_leave_one_out": round(p_water_loo, 8),
            "probability_change_after_removal": round(p_water_loo - baseline_water, 8),
            "influence_delta": round(influence_delta, 8),
            "abs_influence": round(abs(influence_delta), 8),
            "direction": _direction(influence_delta),
            "direction_cn": (
                "样本存在时抬高水渍概率（正向水渍证据）"
                if influence_delta > 1e-12
                else "样本存在时压低水渍概率（反向/正常证据）"
                if influence_delta < -1e-12
                else "近似中性"
            ),
            "is_dominant": bool(abs(influence_delta) >= dominant_threshold),
            "dominant_threshold": dominant_threshold,
            "loo_predicted_label": loo_label,
            "loo_flips_target_label": bool(loo_label != baseline_label),
            "constructed_single_removal_flip": bool(
                sample.get("roles", {}).get("constructed_single_removal_flip", False)
            ),
            "truth": truth,
        }
        records.append(record)
        if verbose and (leave_index + 1) % 10 == 0:
            print(
                f"[influence:{version}] {leave_index + 1}/{n_samples} LOO refits",
                file=sys.stderr,
                flush=True,
            )

    records.sort(key=lambda item: (-item["abs_influence"], item["sample_id"]))
    by_id: dict[str, dict[str, Any]] = {}
    for rank, record in enumerate(records, start=1):
        record["rank"] = rank
        by_id[record["sample_id"]] = record
    return InfluenceResult(
        version=version,
        target_page_id=target_record["page_id"],
        target_class=WATER_CLASS,
        convention=(
            "influence_delta = P(water | full version) - P(water | retrain without sample); "
            "positive means the sample raises the water-stain probability when present"
        ),
        dominant_threshold=dominant_threshold,
        baseline_water_probability=baseline_water,
        baseline_predicted_label=baseline_label,
        records=records,
        by_id=by_id,
    )


class _UnionFind:
    def __init__(self, items: list[str]) -> None:
        self.parent = {item: item for item in items}
        self.rank = {item: 0 for item in items}

    def find(self, item: str) -> str:
        while self.parent[item] != item:
            self.parent[item] = self.parent[self.parent[item]]
            item = self.parent[item]
        return item

    def union(self, left: str, right: str) -> None:
        root_left = self.find(left)
        root_right = self.find(right)
        if root_left == root_right:
            return
        if self.rank[root_left] < self.rank[root_right]:
            root_left, root_right = root_right, root_left
        self.parent[root_right] = root_left
        if self.rank[root_left] == self.rank[root_right]:
            self.rank[root_left] += 1


def compute_cooccurrence(
    *,
    version: str,
    target_X: np.ndarray,
    train_records: list[dict[str, Any]],
    X_train: np.ndarray,
    y_train: list[str],
    weights: dict[str, float],
    influence: InfluenceResult,
    seed: int = SEED,
    threshold: float = COOCCURRENCE_THRESHOLD,
    joint_shift_threshold: float = FORBIDDEN_JOINT_SHIFT,
    verbose: bool = False,
) -> dict[str, Any]:
    baseline = influence.baseline_water_probability
    individual = influence.by_id
    pair_records: list[dict[str, Any]] = []
    n_samples = len(train_records)
    y_values = np.asarray(y_train)
    pair_counter = 0

    for i in range(n_samples):
        left = train_records[i]
        left_id = left["page_id"]
        p_left_only = individual[left_id]["p_water_leave_one_out"]
        for j in range(i + 1, n_samples):
            right = train_records[j]
            right_id = right["page_id"]
            p_right_only = individual[right_id]["p_water_leave_one_out"]

            keep = np.ones(n_samples, dtype=bool)
            keep[i] = False
            keep[j] = False
            pair_fitted = fit_ensemble(X_train[keep], y_values[keep], seed=seed)
            pair_proba = ensemble_proba(pair_fitted, target_X.reshape(1, -1), weights)[0]
            p_pair = float(pair_proba[WATER_INDEX])

            change_i = p_left_only - baseline
            change_j = p_right_only - baseline
            joint_change = p_pair - baseline
            separate_sum = change_i + change_j
            interaction_delta = p_pair - p_left_only - p_right_only + baseline
            score = abs(interaction_delta)
            pair_flips_decision = (
                (baseline >= DECISION_THRESHOLD and p_pair < DECISION_THRESHOLD)
                or (baseline < DECISION_THRESHOLD and p_pair >= DECISION_THRESHOLD)
            )
            decision_critical = bool(
                pair_flips_decision or abs(joint_change) >= joint_shift_threshold
            )
            exceeds_threshold = bool(score >= threshold)
            # The co-occurrence threshold is the operational guardrail: pairs above it
            # have non-additive joint-removal interaction beyond the chosen tolerance.
            cannot_remove_together = exceeds_threshold
            pair_records.append(
                {
                    "version": version,
                    "sample_id_a": left_id,
                    "source_id_a": left["source_id"],
                    "source_name_a": left["source_name"],
                    "label_a": left["label"],
                    "sample_id_b": right_id,
                    "source_id_b": right["source_id"],
                    "source_name_b": right["source_name"],
                    "label_b": right["label"],
                    "p_water_full": round(baseline, 8),
                    "p_water_without_a": round(p_left_only, 8),
                    "p_water_without_b": round(p_right_only, 8),
                    "p_water_without_both": round(p_pair, 8),
                    "individual_change_a": round(change_i, 8),
                    "individual_change_b": round(change_j, 8),
                    "separate_removal_change_sum": round(separate_sum, 8),
                    "joint_removal_change": round(joint_change, 8),
                    "interaction_delta": round(interaction_delta, 8),
                    "cooccurrence_score": round(score, 8),
                    "exceeds_threshold": exceeds_threshold,
                    "pair_removal_flips_target": bool(pair_flips_decision),
                    "decision_critical": decision_critical,
                    "cannot_remove_together": cannot_remove_together,
                }
            )
            pair_counter += 1
            if verbose and pair_counter % 250 == 0:
                print(
                    f"[cooccurrence:{version}] {pair_counter} pairs refit",
                    file=sys.stderr,
                    flush=True,
                )

    pair_records.sort(key=lambda row: (-row["cooccurrence_score"], row["sample_id_a"], row["sample_id_b"]))
    for rank, row in enumerate(pair_records, start=1):
        row["pair_rank"] = rank

    high_pairs = [row for row in pair_records if row["exceeds_threshold"]]
    union_find = _UnionFind([record["page_id"] for record in train_records])
    for row in high_pairs:
        union_find.union(row["sample_id_a"], row["sample_id_b"])

    components: dict[str, list[str]] = {}
    for sample_id in [record["page_id"] for record in train_records]:
        root = union_find.find(sample_id)
        components.setdefault(root, []).append(sample_id)

    clusters = []
    cluster_number = 0
    for member_ids in sorted(components.values(), key=lambda items: (-len(items), items[:3])):
        member_set = set(member_ids)
        cluster_pairs = [
            row
            for row in high_pairs
            if row["sample_id_a"] in member_set and row["sample_id_b"] in member_set
        ]
        if not cluster_pairs:
            continue
        cluster_number += 1
        cluster_id = f"COCLUSTER-{version.upper()}-{cluster_number:03d}"
        metadata_by_id = {record["page_id"]: record for record in train_records}
        forbidden_pairs = [row for row in cluster_pairs if row["cannot_remove_together"]]
        decision_critical_pairs = [row for row in cluster_pairs if row["decision_critical"]]
        clusters.append(
            {
                "cluster_id": cluster_id,
                "version": version,
                "threshold": threshold,
                "member_count": len(member_ids),
                "member_ids": sorted(member_ids),
                "members": [
                    {
                        "sample_id": sample_id,
                        "source_id": metadata_by_id[sample_id]["source_id"],
                        "source_name": metadata_by_id[sample_id]["source_name"],
                        "label": metadata_by_id[sample_id]["label"],
                        "influence_abs_rank": influence.by_id[sample_id]["rank"],
                        "influence_delta": influence.by_id[sample_id]["influence_delta"],
                    }
                    for sample_id in sorted(member_ids)
                ],
                "high_cooccurrence_pairs": cluster_pairs,
                "forbidden_simultaneous_removal_pairs": forbidden_pairs,
                "high_pair_count": len(cluster_pairs),
                "forbidden_pair_count": len(forbidden_pairs),
                "decision_critical_pair_count": len(decision_critical_pairs),
                "max_cooccurrence_score": max(row["cooccurrence_score"] for row in cluster_pairs),
                "decision_critical_pairs": decision_critical_pairs,
            }
        )

    return {
        "version": version,
        "target_page_id": influence.target_page_id,
        "threshold": threshold,
        "threshold_policy": (
            "Fixed interaction-delta cutoff for this version's probability scale; "
            "pairs at/above cutoff form connected high-cooccurrence clusters."
        ),
        "metric_definition": (
            "interaction_delta = P(-i,-j) - P(-i) - P(-j) + P(full); "
            "cooccurrence_score = abs(interaction_delta)"
        ),
        "pair_count": len(pair_records),
        "high_pair_count": len(high_pairs),
        "cluster_count": len(clusters),
        "pairs": pair_records,
        "clusters": clusters,
    }
