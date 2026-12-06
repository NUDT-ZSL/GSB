"""Deterministic evidence-based test recommendation engine."""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Iterable, Mapping, Sequence

from .features import (
    FEATURE_LABELS,
    FEATURE_NAMES,
    curve_is_complete,
    extract_features,
    normalize_features,
    round_feature_results,
)


class BatchNotFoundError(Exception):
    code = "E_BATCH_MISSING"


class CurveIncompleteError(Exception):
    code = "E_CURVE_INCOMPLETE"

    def __init__(self, reasons: Sequence[str]) -> None:
        super().__init__("curve incomplete")
        self.reasons = list(reasons)


class RecommendationEngine:
    def __init__(self, repository: Any, config: Mapping[str, Any]) -> None:
        self.repository = repository
        self.config = dict(config)
        self.chemistry_profiles = dict(config.get("chemistry_profiles", {}))
        self.scoring = dict(config.get("scoring", {}))
        self.station_costs = dict(config.get("station_costs", {}))
        self.low_confidence_threshold = float(config.get("low_confidence_threshold", 0.42))
        self.max_adopted_cases = int(config.get("max_adopted_cases", 3))

    def config_fingerprint(self) -> str:
        relevant = {
            "condition_ambient_tolerance_c": self.config.get("condition_ambient_tolerance_c", 8.0),
            "condition_c_rate_tolerance": self.config.get("condition_c_rate_tolerance", 0.25),
            "chemistry_profiles": self.chemistry_profiles,
            "low_confidence_threshold": self.low_confidence_threshold,
            "max_adopted_cases": self.max_adopted_cases,
            "scoring": self.scoring,
            "station_costs": self.station_costs,
        }
        payload = {
            "config": relevant,
            "sample_digest": self.repository.sample_digest(),
        }
        text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def recommend(self, batch_id: str) -> dict[str, Any]:
        batch = self.repository.get_batch(batch_id)
        if batch is None:
            raise BatchNotFoundError(batch_id)

        curve_summary = batch.get("curve_summary") or {}
        is_complete, reasons = curve_is_complete(curve_summary)
        if not bool(batch.get("curve_complete")) or not is_complete:
            if not reasons:
                reasons = ["curve_summary_incomplete"]
            raise CurveIncompleteError(reasons)

        extracted = extract_features(
            str(batch.get("chemistry", "")),
            curve_summary,
            self.chemistry_profiles,
        )
        normalizers = self.repository.get_normalizers()
        normalized = normalize_features(
            str(batch.get("chemistry", "")),
            extracted["features"],
            normalizers,
        )

        history = self.repository.get_history_cases()
        same_chemistry_cases = [
            case for case in history if str(case.get("chemistry")) == str(batch.get("chemistry"))
        ]
        test_items = self.repository.get_test_items()
        rules = self.repository.get_rules()
        failure_modes = self.repository.get_failure_modes()
        mode_labels = {
            str(mode["failure_mode_id"]): str(mode["failure_mode_label"])
            for mode in failure_modes
        }

        cycle_range = extracted.get("cycle_range")
        if not cycle_range:
            cycle_range = [1, max(1, int(batch.get("cycle_count") or 1))]

        base_response: dict[str, Any] = {
            "batch_id": str(batch.get("batch_id")),
            "chemistry": str(batch.get("chemistry")),
            "feature_vector": self._feature_vector(
                extracted,
                normalized,
                normalizers.get(str(batch.get("chemistry"))) or {},
            ),
            "ranking_policy": {
                "formula": (
                    "similarity_weight*similarity + urgency_weight*urgency "
                    "- cost_weight*cost_penalty"
                ),
                "weights": {
                    "similarity": float(self.scoring.get("similarity_weight", 0.55)),
                    "urgency": float(self.scoring.get("urgency_weight", 0.25)),
                    "cost": float(self.scoring.get("cost_weight", 0.20)),
                },
                "tie_breaker": "test_item_id ascending",
                "low_confidence_threshold": self.low_confidence_threshold,
            },
            "acceptance_reference": {
                "participates_in_ranking": False,
                "known_failure_mode": batch.get("known_failure_mode"),
                "expected_test_items": batch.get("expected_test_items", []),
                "source": batch.get("label_source"),
            },
            "recommendations": [],
            "excluded_candidates": [],
            "recommendation_count": 0,
            "excluded_candidate_count": 0,
            "suggested_observations": [],
            "no_same_chemistry_basis": False,
        }

        suggestions = self._observation_suggestions(extracted, normalizers, batch)
        base_response["suggested_observations"] = suggestions

        if not same_chemistry_cases:
            base_response["basis_status"] = "NO_SAME_CHEMISTRY_EVIDENCE"
            base_response["no_same_chemistry_basis"] = True
            base_response["basis_message"] = (
                f"历史台账中没有化学体系 {batch.get('chemistry')} 的案例；"
                "未返回静默空列表，请补充同体系历史案例后再评估。"
            )
            base_response["same_chemistry_case_count"] = 0
            base_response["excluded_case_count"] = 0
            return base_response

        base_response["same_chemistry_case_count"] = len(same_chemistry_cases)
        base_response["basis_status"] = "MATCHED_SAME_CHEMISTRY"
        base_response["basis_message"] = "已找到同化学体系历史案例并完成规则审计。"

        candidates: list[dict[str, Any]] = []
        excluded: list[dict[str, Any]] = []
        test_item_map = {str(item["test_item_id"]): item for item in test_items}
        rules_by_item: dict[str, list[dict[str, Any]]] = {}
        for rule in rules:
            rules_by_item.setdefault(str(rule["test_item_id"]), []).append(rule)

        for test_item_id in sorted(test_item_map):
            item = test_item_map[test_item_id]
            item_cases = [
                case for case in same_chemistry_cases if str(case.get("test_item_id")) == test_item_id
            ]
            if not item_cases:
                continue

            item_rules = sorted(rules_by_item.get(test_item_id, []), key=lambda item: item["rule_id"])
            exclusion_hits: list[dict[str, Any]] = []
            for rule in item_rules:
                chemistry_ok = self._rule_chemistry_ok(rule, str(batch.get("chemistry")))
                cycle_ok = self._ranges_overlap(
                    cycle_range,
                    rule.get("applicable_cycle_range") or [0, 99999],
                )
                if not chemistry_ok:
                    exclusion_hits.append(
                        {
                            "rule_id": str(rule["rule_id"]),
                            "rule_type": str(rule.get("rule_type", "association")),
                            "reason_code": "CHEMISTRY_MISMATCH",
                            "reason": (
                                f"批次化学体系 {batch.get('chemistry')} 不在规则允许列表 "
                                f"{rule.get('allowed_chemistries')} 中。"
                            ),
                            "description": rule.get("description", ""),
                        }
                    )
                if not cycle_ok:
                    exclusion_hits.append(
                        {
                            "rule_id": str(rule["rule_id"]),
                            "rule_type": str(rule.get("rule_type", "association")),
                            "reason_code": "CYCLE_RANGE_NO_OVERLAP",
                            "reason": (
                                f"批次循环区间 {cycle_range} 与规则适用区间 "
                                f"{rule.get('applicable_cycle_range')} 不相交。"
                            ),
                            "description": rule.get("description", ""),
                        }
                    )

            case_evidences = [
                self._case_evidence(
                    batch,
                    normalized,
                    cycle_range,
                    case,
                    normalizers,
                    mode_labels,
                )
                for case in item_cases
            ]
            case_evidences = self._select_condition_compatible(batch, case_evidences)
            case_evidences.sort(key=lambda evidence: (-evidence["similarity"], evidence["case_id"]))
            adopted = case_evidences[: self.max_adopted_cases]
            candidate_similarity = (
                sum(float(evidence["similarity"]) for evidence in adopted) / len(adopted)
                if adopted
                else 0.0
            )

            if exclusion_hits:
                excluded.append(
                    {
                        "test_item_id": test_item_id,
                        "test_item_name": str(item["test_item_name"]),
                        "station_type": str(item["station_type"]),
                        "supporting_case_ids": [evidence["case_id"] for evidence in adopted],
                        "candidate_similarity": _round(candidate_similarity),
                        "exclusion_rule_ids": sorted(
                            {hit["rule_id"] for hit in exclusion_hits}
                        ),
                        "exclusion_rules": exclusion_hits,
                        "matched_features": self._merge_matched_features(adopted),
                    }
                )
                continue

            urgency_detail = self._urgency(batch, normalized["normalized"])
            cost_penalty = self._cost_penalty(item)
            score = self._score(candidate_similarity, urgency_detail["urgency_score"], cost_penalty)
            low_confidence = score["total"] < self.low_confidence_threshold
            recommendation_suggestions = list(suggestions)
            if low_confidence:
                recommendation_suggestions.append(
                    {
                        "feature_name": None,
                        "feature_label": "证据强度",
                        "reason": "EVIDENCE_BELOW_THRESHOLD",
                        "action": (
                            "补充相近工况的同体系历史案例、复核循环区间标注，"
                            "或增加异常特征观测后重新评估置信度。"
                        ),
                    }
                )

            evidence_chain = self._evidence_chain(adopted, mode_labels)
            candidates.append(
                {
                    "test_item_id": test_item_id,
                    "test_item_name": str(item["test_item_name"]),
                    "station_type": str(item["station_type"]),
                    "estimated_hours": _round(float(item.get("estimated_hours", 0.0))),
                    "evidence_score": score["total"],
                    "score_breakdown": score,
                    "low_confidence": low_confidence,
                    "supporting_case_ids": [evidence["case_id"] for evidence in adopted],
                    "matched_features": evidence_chain["matched_features"],
                    "failure_modes": evidence_chain["failure_modes"],
                    "evidence_chain": evidence_chain,
                    "suggested_observations": recommendation_suggestions,
                }
            )

        candidates.sort(key=lambda item: (-item["evidence_score"], item["test_item_id"]))
        for index, candidate in enumerate(candidates, start=1):
            candidate["rank"] = index

        if not candidates:
            base_response["basis_status"] = "NO_ELIGIBLE_TEST_AFTER_RULES"
            base_response["basis_message"] = (
                "找到同体系历史案例，但所有候选均被关联规则排除；请查看 excluded_candidates 中的规则编号。"
            )

        base_response["recommendations"] = candidates
        base_response["excluded_candidates"] = excluded
        base_response["excluded_case_count"] = len(excluded)
        base_response["recommendation_count"] = len(candidates)
        base_response["excluded_candidate_count"] = len(excluded)
        return base_response

    def _feature_vector(
        self,
        extracted: Mapping[str, Any],
        normalized: Mapping[str, Any],
        chemistry_normalizers: Mapping[str, Any],
    ) -> dict[str, Any]:
        values: dict[str, Any] = {}
        for name in FEATURE_NAMES:
            raw = extracted["features"].get(name)
            normal = normalized["normalized"].get(name)
            values[name] = {
                "feature_name": name,
                "feature_label": FEATURE_LABELS[name],
                "raw_value": None if raw is None else _round(float(raw)),
                "normalized_value": None if normal is None else _round(float(normal)),
            }

        return {
            "feature_names": list(FEATURE_NAMES),
            "values": values,
            "cycle_range": extracted.get("cycle_range"),
            "availability": extracted.get("availability", {}),
            "normalization": {
                "scope": "per chemistry",
                "statistics": "median and interquartile range",
                "chemistry_parameters": {
                    name: {
                        "median": None
                        if chemistry_normalizers.get(name, {}).get("median") is None
                        else _round(float(chemistry_normalizers[name]["median"])),
                        "iqr": None
                        if chemistry_normalizers.get(name, {}).get("iqr") is None
                        else _round(float(chemistry_normalizers[name]["iqr"])),
                        "scale": None
                        if chemistry_normalizers.get(name, {}).get("scale") is None
                        else _round(float(chemistry_normalizers[name]["scale"])),
                        "fallback": chemistry_normalizers.get(name, {}).get("fallback"),
                        "sample_count": chemistry_normalizers.get(name, {}).get("sample_count", 0),
                    }
                    for name in FEATURE_NAMES
                },
            },
        }

    def _rule_chemistry_ok(self, rule: Mapping[str, Any], chemistry: str) -> bool:
        allowed = [str(value) for value in rule.get("allowed_chemistries", ["*"])]
        return "*" in allowed or chemistry in allowed

    @staticmethod
    def _ranges_overlap(left: Sequence[int], right: Sequence[int]) -> bool:
        if len(left) < 2 or len(right) < 2:
            return False
        return max(int(left[0]), int(right[0])) <= min(int(left[1]), int(right[1]))

    @staticmethod
    def _cycle_overlap_score(left: Sequence[int], right: Sequence[int]) -> float:
        if len(left) < 2 or len(right) < 2:
            return 0.0
        start = max(int(left[0]), int(right[0]))
        end = min(int(left[1]), int(right[1]))
        if end < start:
            return 0.0
        intersection = end - start + 1
        union = max(int(left[1]), int(right[1])) - min(int(left[0]), int(right[0])) + 1
        return 0.0 if union <= 0 else intersection / float(union)

    def _condition_similarity(
        self,
        batch: Mapping[str, Any],
        case: Mapping[str, Any],
    ) -> float:
        conditions = case.get("conditions", {})
        try:
            batch_rate = float(batch.get("c_rate", 0.0))
            case_rate = float(conditions.get("c_rate", batch_rate))
            rate_scale = max(0.1, float(self.config.get("condition_c_rate_tolerance", 0.25)))
            rate_component = max(0.0, 1.0 - abs(batch_rate - case_rate) / (rate_scale * 4.0))
        except (TypeError, ValueError):
            rate_component = 0.0

        try:
            batch_temp = float(batch.get("ambient_temp_c", 0.0))
            case_temp = float(conditions.get("ambient_temp_c", batch_temp))
            temp_scale = max(
                1.0, float(self.config.get("condition_ambient_tolerance_c", 8.0)) * 2.0
            )
            temp_component = max(0.0, 1.0 - abs(batch_temp - case_temp) / temp_scale)
        except (TypeError, ValueError):
            temp_component = 0.0

        return 0.5 * rate_component + 0.5 * temp_component

    def _select_condition_compatible(
        self,
        batch: Mapping[str, Any],
        evidences: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        if not evidences:
            return []
        rate_tolerance = float(self.config.get("condition_c_rate_tolerance", 0.25))
        ambient_tolerance = float(self.config.get("condition_ambient_tolerance_c", 8.0))
        try:
            batch_rate = float(batch.get("c_rate", 0.0))
            batch_temp = float(batch.get("ambient_temp_c", 0.0))
        except (TypeError, ValueError):
            return evidences

        compatible = []
        for evidence in evidences:
            conditions = evidence["conditions"]
            try:
                case_rate = float(conditions.get("c_rate", batch_rate))
                case_temp = float(conditions.get("ambient_temp_c", batch_temp))
            except (TypeError, ValueError):
                continue
            if abs(case_rate - batch_rate) <= rate_tolerance and abs(case_temp - batch_temp) <= ambient_tolerance:
                compatible.append(evidence)
        return compatible or evidences

    def _case_evidence(
        self,
        batch: Mapping[str, Any],
        batch_normalized: Mapping[str, Any],
        batch_cycle_range: Sequence[int],
        case: Mapping[str, Any],
        normalizers: Mapping[str, Any],
        mode_labels: Mapping[str, str],
    ) -> dict[str, Any]:
        batch_values = batch_normalized.get("normalized", {})
        batch_raw_values = batch_normalized.get("values", {})
        case_normalized = normalize_features(
            str(case.get("chemistry", "")),
            case.get("features", {}),
            normalizers,
        )
        matched_features: list[dict[str, Any]] = []
        squared_differences: list[float] = []
        for name in FEATURE_NAMES:
            batch_value = batch_values.get(name)
            case_value = case_normalized["normalized"].get(name)
            if batch_value is None or case_value is None:
                continue
            difference = float(batch_value) - float(case_value)
            squared_differences.append(difference * difference)
            matched_features.append(
                {
                    "feature_name": name,
                    "feature_label": FEATURE_LABELS[name],
                    "batch_normalized_value": _round(float(batch_value)),
                    "case_normalized_value": _round(float(case_value)),
                    "batch_raw_value": None
                    if batch_raw_values.get(name, {}).get("raw") is None
                    else _round(float(batch_raw_values[name]["raw"])),
                    "case_raw_value": None
                    if case_normalized["values"].get(name, {}).get("raw") is None
                    else _round(float(case_normalized["values"][name]["raw"])),
                }
            )

        if squared_differences:
            distance = math.sqrt(sum(squared_differences) / len(squared_differences))
            feature_similarity = 1.0 / (1.0 + distance)
        else:
            distance = None
            feature_similarity = 0.0

        case_cycle_range = case.get("cycle_range") or [0, 0]
        cycle_overlap = self._cycle_overlap_score(batch_cycle_range, case_cycle_range)
        feature_weight = float(self.scoring.get("feature_distance_weight", 0.72))
        overlap_weight = float(self.scoring.get("cycle_overlap_weight", 0.28))
        similarity = feature_weight * feature_similarity + overlap_weight * cycle_overlap
        condition_similarity = self._condition_similarity(batch, case)

        failure_mode_id = str(case.get("failure_mode_id", ""))
        return {
            "case_id": str(case.get("case_id")),
            "test_item_id": str(case.get("test_item_id")),
            "failure_mode_id": failure_mode_id,
            "failure_mode_label": mode_labels.get(failure_mode_id, failure_mode_id),
            "cycle_range": [int(case_cycle_range[0]), int(case_cycle_range[1])],
            "cycle_overlap": _round(cycle_overlap),
            "feature_distance": None if distance is None else _round(distance),
            "feature_similarity": _round(feature_similarity),
            "condition_similarity": _round(condition_similarity),
            "similarity": _round(similarity),
            "conditions": case.get("conditions", {}),
            "observed_anomalies": case.get("observed_anomalies", []),
            "summary": case.get("summary", ""),
            "matched_features": matched_features,
        }

    def _merge_matched_features(self, evidences: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
        merged: dict[str, dict[str, Any]] = {}
        for evidence in evidences:
            for feature in evidence.get("matched_features", []):
                name = str(feature["feature_name"])
                entry = merged.setdefault(
                    name,
                    {
                        "feature_name": name,
                        "feature_label": FEATURE_LABELS.get(name, name),
                        "normalized_value": feature.get("batch_normalized_value"),
                        "raw_value": feature.get("batch_raw_value"),
                        "case_ids": [],
                        "case_normalized_values": [],
                    },
                )
                entry["case_ids"].append(str(evidence["case_id"]))
                entry["case_normalized_values"].append(feature.get("case_normalized_value"))
        result = []
        for name in FEATURE_NAMES:
            if name in merged:
                entry = merged[name]
                entry["case_ids"] = sorted(set(entry["case_ids"]))
                result.append(entry)
        return result

    def _evidence_chain(
        self,
        adopted: Sequence[Mapping[str, Any]],
        mode_labels: Mapping[str, str],
    ) -> dict[str, Any]:
        failure_modes: dict[str, dict[str, Any]] = {}
        for evidence in adopted:
            mode_id = str(evidence["failure_mode_id"])
            entry = failure_modes.setdefault(
                mode_id,
                {
                    "failure_mode_id": mode_id,
                    "failure_mode_label": mode_labels.get(mode_id, mode_id),
                    "case_ids": [],
                },
            )
            entry["case_ids"].append(str(evidence["case_id"]))

        for entry in failure_modes.values():
            entry["case_ids"] = sorted(set(entry["case_ids"]))

        cases = []
        for evidence in adopted:
            cases.append(
                {
                    "case_id": evidence["case_id"],
                    "test_item_id": evidence["test_item_id"],
                    "failure_mode_id": evidence["failure_mode_id"],
                    "failure_mode_label": evidence["failure_mode_label"],
                    "cycle_range": evidence["cycle_range"],
                    "cycle_overlap": evidence["cycle_overlap"],
                    "feature_distance": evidence["feature_distance"],
                    "feature_similarity": evidence["feature_similarity"],
                    "condition_similarity": evidence["condition_similarity"],
                    "similarity_score": evidence["similarity"],
                    "matched_features": evidence["matched_features"],
                    "observed_anomalies": evidence["observed_anomalies"],
                    "conditions": evidence["conditions"],
                    "summary": evidence["summary"],
                }
            )

        return {
            "adopted_case_ids": [str(evidence["case_id"]) for evidence in adopted],
            "matched_features": self._merge_matched_features(adopted),
            "failure_modes": sorted(failure_modes.values(), key=lambda item: item["failure_mode_id"]),
            "cases": cases,
        }

    def _urgency(
        self,
        batch: Mapping[str, Any],
        batch_normalized: Mapping[str, Any],
    ) -> dict[str, Any]:
        cap_weight = float(self.scoring.get("urgency_capacity_weight", 0.45))
        feature_weight = float(self.scoring.get("urgency_feature_weight", 0.35))
        cycle_weight = float(self.scoring.get("urgency_cycle_weight", 0.20))
        cap_reference = float(self.scoring.get("urgency_capacity_reference_pct", 95.0))
        cap_floor = float(self.scoring.get("urgency_capacity_floor_pct", 70.0))
        cap_cap = float(self.scoring.get("feature_urgency_cap", 3.0))

        try:
            retention = float(batch.get("capacity_retention_pct", cap_reference))
            capacity_component = _clamp((cap_reference - retention) / max(1.0, cap_reference - cap_floor), 0.0, 1.0)
        except (TypeError, ValueError):
            capacity_component = 0.0

        risks = []
        for name in FEATURE_NAMES:
            value = batch_normalized.get(name)
            if value is None:
                continue
            numeric = float(value)
            if name == "platform_voltage_offset_mv":
                risks.append(_clamp(-numeric, 0.0, cap_cap))
            else:
                risks.append(_clamp(numeric, 0.0, cap_cap))
        feature_component = sum(risks) / len(risks) / cap_cap if risks else 0.0

        try:
            cycle_component = _clamp(float(batch.get("cycle_count", 0)) / 1000.0, 0.0, 1.0)
        except (TypeError, ValueError):
            cycle_component = 0.0

        urgency = (
            cap_weight * capacity_component
            + feature_weight * feature_component
            + cycle_weight * cycle_component
        )
        return {
            "urgency_score": _round(_clamp(urgency, 0.0, 1.0)),
            "components": {
                "capacity_fade": _round(capacity_component),
                "abnormal_features": _round(feature_component),
                "cycle_exposure": _round(cycle_component),
            },
            "component_weights": {
                "capacity_fade": cap_weight,
                "abnormal_features": feature_weight,
                "cycle_exposure": cycle_weight,
            },
            "capacity_retention_pct": batch.get("capacity_retention_pct"),
            "cycle_count": batch.get("cycle_count"),
        }

    def _cost_penalty(self, test_item: Mapping[str, Any]) -> float:
        station_type = str(test_item.get("station_type", "cycle"))
        station_cost = float(self.station_costs.get(station_type, 0.7))
        resource_cost = float(test_item.get("resource_cost", 0.5))
        return _round(_clamp(station_cost * resource_cost, 0.0, 1.0))

    def _score(self, similarity: float, urgency: float, cost_penalty: float) -> dict[str, Any]:
        similarity_weight = float(self.scoring.get("similarity_weight", 0.55))
        urgency_weight = float(self.scoring.get("urgency_weight", 0.25))
        cost_weight = float(self.scoring.get("cost_weight", 0.20))
        similarity_contribution = similarity_weight * similarity
        urgency_contribution = urgency_weight * urgency
        cost_contribution = -cost_weight * cost_penalty
        total = similarity_contribution + urgency_contribution + cost_contribution
        return {
            "similarity_score": _round(similarity),
            "urgency_score": _round(urgency),
            "cost_penalty": _round(cost_penalty),
            "weights": {
                "similarity": similarity_weight,
                "urgency": urgency_weight,
                "cost": cost_weight,
            },
            "weighted_contributions": {
                "similarity": _round(similarity_contribution),
                "urgency": _round(urgency_contribution),
                "cost_penalty": _round(cost_contribution),
            },
            "total": _round(total),
        }

    def _observation_suggestions(
        self,
        extracted: Mapping[str, Any],
        normalizers: Mapping[str, Any],
        batch: Mapping[str, Any],
    ) -> list[dict[str, Any]]:
        actions = {
            "missing_temperature_observations": "补充循环内温度时序记录，以计算温升速率。",
            "temperature_axis_incomplete": "补充完整的温度采样轴，以稳定拟合温升速率。",
            "insufficient_cycles_for_platform_stability": "补充至至少3个循环的平台区电压摘要，以稳定判定平台电压偏移。",
            "insufficient_cycles_for_resistance_slope": "增加循环采样点至至少2个，以拟合内阻上升速率。",
            "cycle_axis_not_varying": "复核循环编号，当前循环轴无法用于拟合内阻趋势。",
            "platform_region_missing": "补充放电中段SOC 20%-80%的电压点，以提取平台电压。",
            "no_analysable_voltage_curves": "补充每循环至少5点的充放电电压曲线，以检测异常尖峰。",
            "missing_chemistry_reference_platform": "补充该化学体系的参考平台电压。",
        }
        suggestions: list[dict[str, Any]] = []
        for name in FEATURE_NAMES:
            availability = extracted.get("availability", {}).get(name, {})
            if availability.get("available"):
                continue
            reason = str(availability.get("reason", "FEATURE_UNAVAILABLE"))
            suggestions.append(
                {
                    "feature_name": name,
                    "feature_label": FEATURE_LABELS[name],
                    "reason": reason,
                    "action": actions.get(reason, f"补充 {FEATURE_LABELS[name]} 原始观测。"),
                }
            )

        chemistry = str(batch.get("chemistry", ""))
        chemistry_normalizers = normalizers.get(chemistry, {})
        if chemistry_normalizers:
            weak = [
                name
                for name in FEATURE_NAMES
                if chemistry_normalizers.get(name, {}).get("fallback") in
                ("median_absolute_deviation", "standard_deviation", "unit_scale")
            ]
            if weak:
                suggestions.append(
                    {
                        "feature_name": None,
                        "feature_label": "同体系归一化基线",
                        "reason": "NORMALIZER_DEGENERATE_IQR",
                        "action": (
                            "补充更多同化学体系历史案例，使以下特征的四分位距可用："
                            + "、".join(FEATURE_LABELS[name] for name in weak)
                        ),
                    }
                )
        return suggestions


def _round(value: float, digits: int = 6) -> float:
    result = round(float(value), digits)
    return 0.0 if result == -0.0 else result


def _clamp(value: float, minimum: float, maximum: float) -> float:
    return max(minimum, min(maximum, value))
