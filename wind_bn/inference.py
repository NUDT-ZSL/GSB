from __future__ import annotations

import math
from typing import Any

import numpy as np


def _binary_entropy(probability: float) -> float:
    probability = min(max(float(probability), 1.0e-15), 1.0 - 1.0e-15)
    return float(
        -probability * math.log2(probability)
        - (1.0 - probability) * math.log2(1.0 - probability)
    )


class BayesianNetwork:
    def __init__(self, model: dict[str, Any]):
        self.nodes = list(model["nodes"])
        self.parent_sets = {
            node: list(parents)
            for node, parents in model["parent_sets"].items()
        }
        self.cardinalities = {
            node: int(value) for node, value in model["cardinalities"].items()
        }
        self.state_labels = {
            node: list(values) for node, values in model["state_labels"].items()
        }
        self.factors = {
            node: self._build_cpt_factor(node, model["cpt"][node])
            for node in self.nodes
        }

    def _build_cpt_factor(
        self, node: str, cpt_table: dict[str, Any]
    ) -> tuple[tuple[str, ...], np.ndarray]:
        parents = list(cpt_table["parents"])
        scope = (node,) + tuple(parents)
        dimensions = [self.cardinalities[node]] + [
            self.cardinalities[parent] for parent in parents
        ]
        values = np.zeros(dimensions, dtype=float)
        for entry in cpt_table["entries"]:
            index = (slice(None),) + tuple(int(value) for value in entry["parent_indices"])
            values[index] = np.asarray(entry["smoothed_probabilities"], dtype=float)
            total = float(np.sum(values[index]))
            if total <= 0.0:
                raise ValueError(f"CPT row for {node} is not normalized")
            values[index] /= total
        return scope, values

    def _condition_on_evidence(
        self, factors: list[tuple[tuple[str, ...], np.ndarray]], evidence: dict[str, int]
    ) -> list[tuple[tuple[str, ...], np.ndarray]]:
        conditioned: list[tuple[tuple[str, ...], np.ndarray]] = []
        for scope, values in factors:
            index: list[Any] = []
            new_scope: list[str] = []
            for axis, variable in enumerate(scope):
                if variable in evidence:
                    index.append(int(evidence[variable]))
                else:
                    index.append(slice(None))
                    new_scope.append(variable)
            selected = values[tuple(index)] if index else values
            conditioned.append((tuple(new_scope), np.asarray(selected, dtype=float)))
        return conditioned

    @staticmethod
    def _multiply(
        left: tuple[tuple[str, ...], np.ndarray],
        right: tuple[tuple[str, ...], np.ndarray],
    ) -> tuple[tuple[str, ...], np.ndarray]:
        left_scope, left_values = left
        right_scope, right_values = right
        combined_scope = tuple(sorted(set(left_scope) | set(right_scope)))
        left_permutation = [
            left_scope.index(variable)
            for variable in combined_scope
            if variable in left_scope
        ]
        right_permutation = [
            right_scope.index(variable)
            for variable in combined_scope
            if variable in right_scope
        ]
        left_values = np.transpose(left_values, left_permutation)
        right_values = np.transpose(right_values, right_permutation)
        left_shape = [1] * len(combined_scope)
        right_shape = [1] * len(combined_scope)
        left_cursor = 0
        right_cursor = 0
        for axis, variable in enumerate(combined_scope):
            if variable in left_scope:
                left_shape[axis] = left_values.shape[left_cursor]
                left_cursor += 1
            if variable in right_scope:
                right_shape[axis] = right_values.shape[right_cursor]
                right_cursor += 1
        return (
            combined_scope,
            left_values.reshape(left_shape) * right_values.reshape(right_shape),
        )

    @staticmethod
    def _multiply_all(
        factors: list[tuple[tuple[str, ...], np.ndarray]],
    ) -> tuple[tuple[str, ...], np.ndarray]:
        result: tuple[tuple[str, ...], np.ndarray] = ((), np.asarray(1.0))
        for factor in factors:
            result = BayesianNetwork._multiply(result, factor)
        return result

    def _elimination_order(
        self,
        variables: list[str],
        factors: list[tuple[tuple[str, ...], np.ndarray]],
    ) -> list[str]:
        remaining = list(variables)
        ordered: list[str] = []
        while remaining:
            best_variable = None
            best_score = None
            for variable in remaining:
                neighbours = set()
                for scope, _ in factors:
                    if variable in scope:
                        neighbours.update(item for item in scope if item != variable)
                neighbours &= set(remaining)
                fill_edges = 0
                for left_index, left in enumerate(sorted(neighbours)):
                    for right in sorted(neighbours)[left_index + 1 :]:
                        connected = any(
                            left in scope and right in scope
                            for scope, _ in factors
                        )
                        if not connected:
                            fill_edges += 1
                score = (fill_edges, len(neighbours), remaining.index(variable))
                if best_score is None or score < best_score:
                    best_score = score
                    best_variable = variable
            assert best_variable is not None
            ordered.append(best_variable)
            remaining.remove(best_variable)
        return ordered

    def _eliminate(
        self,
        variable: str,
        factors: list[tuple[tuple[str, ...], np.ndarray]],
    ) -> list[tuple[tuple[str, ...], np.ndarray]]:
        involved = [factor for factor in factors if variable in factor[0]]
        untouched = [factor for factor in factors if variable not in factor[0]]
        if not involved:
            return untouched
        product = self._multiply_all(involved)
        scope, values = product
        axis = scope.index(variable)
        reduced_scope = tuple(item for item in scope if item != variable)
        reduced_values = np.sum(values, axis=axis)
        return untouched + [(reduced_scope, reduced_values)]

    def infer_joint(
        self, evidence: dict[str, int], query_nodes: list[str]
    ) -> dict[str, Any]:
        query_nodes = list(query_nodes)
        for variable, value in evidence.items():
            if variable not in self.nodes:
                raise KeyError(f"Unknown evidence variable {variable}")
            if not 0 <= int(value) < self.cardinalities[variable]:
                raise ValueError(
                    f"Evidence value {value} out of range for {variable}"
                )
        all_factors = list(self.factors.values())
        conditioned = self._condition_on_evidence(all_factors, evidence)
        variables = [
            node
            for node in self.nodes
            if node not in evidence and node not in query_nodes
        ]
        order = self._elimination_order(variables, conditioned)
        for variable in order:
            conditioned = self._eliminate(variable, conditioned)
        joint_scope, joint_values = self._multiply_all(conditioned)
        missing_queries = [
            node for node in query_nodes if node not in joint_scope
        ]
        if missing_queries:
            raise RuntimeError(
                f"Query variables disappeared during elimination: {missing_queries}"
            )
        joint_values = np.asarray(joint_values, dtype=float)
        total = float(np.sum(joint_values))
        if total <= 0.0:
            raise RuntimeError("All evidence is impossible under the learned CPT")
        joint_values /= total

        marginals: dict[str, np.ndarray] = {}
        for query in query_nodes:
            query_axis = joint_scope.index(query)
            if joint_values.ndim == 1:
                marginals[query] = np.asarray(joint_values, dtype=float)
            else:
                marginal_axes = tuple(
                    axis
                    for axis in range(joint_values.ndim)
                    if axis != query_axis
                )
                marginals[query] = np.sum(
                    joint_values, axis=marginal_axes
                )
            marginals[query] /= float(np.sum(marginals[query]))

        joint_by_query_values = {
            query: {
                self.state_labels[query][index]: float(
                    marginals[query][index]
                )
                for index in range(len(marginals[query]))
            }
            for query in query_nodes
        }
        return {
            "query_nodes": query_nodes,
            "joint_scope": list(joint_scope),
            "joint_probabilities": joint_values.tolist(),
            "marginals": {
                query: marginals[query].tolist() for query in query_nodes
            },
            "marginal_by_state_label": joint_by_query_values,
            "elimination_order": order,
        }


def _target_summary(
    posterior: dict[str, Any], target: str, state_labels: dict[str, list[str]]
) -> dict[str, Any]:
    probabilities = posterior["marginals"][target]
    predicted_index = int(np.argmax(probabilities))
    return {
        "probabilities": {
            state_labels[target][index]: float(probabilities[index])
            for index in range(len(probabilities))
        },
        "positive_probability": float(probabilities[1]),
        "predicted_state_index": predicted_index,
        "predicted_state": state_labels[target][predicted_index],
        "decision_boundary": 0.5,
    }


def _direction_from_delta(delta: float, threshold: float) -> str:
    if delta >= threshold:
        return "supports_positive_state"
    if delta <= -threshold:
        return "supports_negative_state"
    return "neutral"


def infer_blade_record(
    network: BayesianNetwork,
    blade_id: str,
    sample_index: int,
    evidence: dict[str, int],
    raw_values: dict[str, float | None],
    target_names: list[str],
    feature_names: list[str],
    feature_metadata: dict[str, dict[str, Any]],
    inference_config: dict[str, Any],
    model_version: str = "",
    injected_conflict: bool = False,
    conflict_type: str | None = None,
) -> dict[str, Any]:
    queries = list(target_names)
    full = network.infer_joint(evidence, queries)
    top_k = int(inference_config.get("top_k_contributors", 3))
    delta_threshold = float(
        inference_config.get("contradiction_min_abs_delta", 0.01)
    )
    boundary_band = float(inference_config.get("boundary_band", 0.10))

    evidence_entries: dict[str, Any] = {}
    for feature_name in feature_names:
        raw_value = raw_values.get(feature_name)
        if feature_name in evidence:
            code = int(evidence[feature_name])
            evidence_entries[feature_name] = {
                "observed": True,
                "raw_value": raw_value,
                "state_index": code,
                "state_label": network.state_labels[feature_name][code],
                "observation_type": feature_metadata[feature_name].get(
                    "observation_type"
                ),
            }
        else:
            evidence_entries[feature_name] = {
                "observed": False,
                "raw_value": raw_value,
                "state_index": None,
                "state_label": None,
                "observation_type": feature_metadata[feature_name].get(
                    "observation_type"
                ),
            }

    contribution_rankings: dict[str, list[dict[str, Any]]] = {}
    top3: dict[str, list[dict[str, Any]]] = {}
    opposing: dict[str, Any] = {}
    boundary_diagnostics: dict[str, Any] = {}
    overall_candidates: list[dict[str, Any]] = []
    full_positive = {
        target: float(full["marginals"][target][1]) for target in queries
    }
    for target in queries:
        rankings: list[dict[str, Any]] = []
        target_entropy = _binary_entropy(full_positive[target])
        for feature_name in sorted(evidence.keys()):
            if feature_name == target or feature_name not in feature_names:
                continue
            reduced_evidence = dict(evidence)
            reduced_evidence.pop(feature_name)
            reduced = network.infer_joint(reduced_evidence, [target])
            without_probability = float(reduced["marginals"][target][1])
            delta = full_positive[target] - without_probability
            entropy_increase = _binary_entropy(without_probability) - target_entropy
            code = int(evidence[feature_name])
            entry = {
                "variable": feature_name,
                "display_name": feature_metadata[feature_name].get(
                    "display_name", feature_name
                ),
                "raw_value": raw_values.get(feature_name),
                "value_state_index": code,
                "value_state_label": network.state_labels[feature_name][code],
                "posterior_without_evidence": without_probability,
                "posterior_with_evidence": full_positive[target],
                "delta": float(delta),
                "absolute_delta": float(abs(delta)),
                "direction": _direction_from_delta(delta, delta_threshold),
                "entropy_increase_after_removal": float(entropy_increase),
            }
            rankings.append(entry)
        rankings.sort(
            key=lambda item: (-item["absolute_delta"], item["variable"])
        )
        for rank, entry in enumerate(rankings, start=1):
            entry["rank"] = rank
        contribution_rankings[target] = rankings
        top3[target] = rankings[:top_k]

        positives = [
            item
            for item in rankings
            if item["delta"] >= delta_threshold
            and item["absolute_delta"] >= delta_threshold
        ]
        negatives = [
            item
            for item in rankings
            if item["delta"] <= -delta_threshold
            and item["absolute_delta"] >= delta_threshold
        ]
        if positives and negatives:
            positive = max(positives, key=lambda item: item["absolute_delta"])
            negative = max(negatives, key=lambda item: item["absolute_delta"])
            net = positive["delta"] + negative["delta"]
            opposing[target] = {
                "detected": True,
                "supporting_observation": positive,
                "opposing_observation": negative,
                "net_delta": float(net),
                "explanation": (
                    f"{positive['display_name']}={positive['value_state_label']} "
                    f"将后验抬高 {positive['delta']:+.6f}，而 "
                    f"{negative['display_name']}={negative['value_state_label']} "
                    f"将后验压低 {negative['delta']:+.6f}，两者部分抵消。"
                ),
            }
        else:
            opposing[target] = {
                "detected": False,
                "explanation": "没有发现同时达到贡献阈值的正、负方向证据。",
            }

        if abs(full_positive[target] - 0.5) <= boundary_band:
            uncertainty_items = sorted(
                rankings,
                key=lambda item: (
                    -item["entropy_increase_after_removal"],
                    -item["absolute_delta"],
                    item["variable"],
                ),
            )
            missing = [
                feature_name
                for feature_name in feature_names
                if feature_name not in evidence
            ]
            missing_requirements = [
                {
                    "observation_type": feature_metadata[feature_name].get(
                        "observation_type", feature_name
                    ),
                    "variable": feature_name,
                    "reason": "该证据在本次记录中缺失，补测可直接缩小后验不确定性。",
                }
                for feature_name in missing
            ]
            if uncertainty_items:
                dominant = uncertainty_items[0]
                dominant_meta = feature_metadata[dominant["variable"]]
                entropy_driven = (
                    dominant["entropy_increase_after_removal"] > 1.0e-12
                )
                if entropy_driven:
                    uncertainty_metric = "entropy_increase_after_removal"
                    dominant_reason = (
                        "移除该观测后目标熵增加最多，是当前判定边界附近"
                        "的主要不确定性来源；建议复测并确认其离散状态。"
                    )
                else:
                    uncertainty_metric = (
                        "largest_single_evidence_posterior_effect_fallback"
                    )
                    dominant_reason = (
                        "当前边界附近没有单一变量造成显著熵增，按单项移除后"
                        "的后验变化选出影响最大的观测；建议复测该变量并补充"
                        "缺失观测后再排序。"
                    )
                required_observations = [
                    {
                        "observation_type": dominant_meta.get(
                            "observation_type", dominant["display_name"]
                        ),
                        "variable": dominant["variable"],
                        "reason": dominant_reason,
                    }
                ] + missing_requirements
                boundary_diagnostics[target] = {
                    "near_decision_boundary": True,
                    "posterior_positive": full_positive[target],
                    "boundary_band": boundary_band,
                    "dominant_uncertainty_variable": dominant["variable"],
                    "dominant_uncertainty_display_name": dominant["display_name"],
                    "dominant_entropy_increase": dominant[
                        "entropy_increase_after_removal"
                    ],
                    "dominant_abs_delta": dominant["absolute_delta"],
                    "dominant_uncertainty_metric": uncertainty_metric,
                    "required_followup_observations": required_observations,
                }
            else:
                boundary_diagnostics[target] = {
                    "near_decision_boundary": True,
                    "posterior_positive": full_positive[target],
                    "boundary_band": boundary_band,
                    "dominant_uncertainty_variable": None,
                    "required_followup_observations": missing_requirements,
                }
        else:
            boundary_diagnostics[target] = {
                "near_decision_boundary": False,
                "posterior_positive": full_positive[target],
                "boundary_band": boundary_band,
            }

        for item in rankings:
            overall_candidates.append(
                {
                    "target": target,
                    "variable": item["variable"],
                    "display_name": item["display_name"],
                    "value_state_label": item["value_state_label"],
                    "delta": item["delta"],
                    "absolute_delta": item["absolute_delta"],
                    "direction": item["direction"],
                }
            )

    overall_candidates.sort(
        key=lambda item: (
            -item["absolute_delta"],
            item["target"],
            item["variable"],
        )
    )
    for rank, item in enumerate(overall_candidates, start=1):
        item["rank"] = rank

    damage = full_positive.get("damage")
    vibration = full_positive.get("abnormal_vibration")
    if damage is None or vibration is None:
        priority = "insufficient_targets"
    elif damage >= 0.5 and vibration >= 0.5:
        priority = "both_targets_above_boundary"
    elif damage >= 0.5:
        priority = "damage_first"
    elif vibration >= 0.5:
        priority = "abnormal_vibration_first"
    else:
        priority = "both_targets_below_boundary"

    return {
        "blade_id": blade_id,
        "sample_index": int(sample_index),
        "model_version": model_version,
        "injected_conflict": bool(injected_conflict),
        "conflict_type": conflict_type,
        "evidence": evidence_entries,
        "posterior": {
            target: _target_summary(
                {"marginals": full["marginals"]}, target, network.state_labels
            )
            for target in queries
        },
        "inference_engine": {
            "method": "variable_elimination",
            "elimination_order": full["elimination_order"],
        },
        "contributions": {
            "method": (
                "posterior_with_all_evidence minus posterior_after_removing_"
                "one_evidence_variable"
            ),
            "all_variables": contribution_rankings,
            "top3_by_target": top3,
            "top3_overall": overall_candidates[:top_k],
            "opposing_evidence": opposing,
        },
        "boundary_diagnostics": boundary_diagnostics,
        "maintenance_priority": {
            "decision": priority,
            "damage_positive_probability": damage,
            "abnormal_vibration_positive_probability": vibration,
        },
    }
