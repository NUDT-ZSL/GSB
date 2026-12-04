"""End-to-end pipeline, persistence, and independent verification."""

from __future__ import annotations

import csv
import hashlib
import json
import os
from pathlib import Path
from typing import Any

import numpy as np

from .config import validate_config
from .constants import STATE_LABELS
from .decision import (
    decide_zone,
    demand_level_for_state,
)
from .generator import dataset_to_json_bytes, generate_dataset
from .hmm import fit_zone_hmm
from .preprocessing import FILL_NEIGHBOR, preprocess_dataset
from .reference import reference_forward_backward
from .scheduling import build_schedule
from .transitions import detect_transitions


def _dump_json_bytes(value: Any) -> bytes:
    text = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        indent=2,
        allow_nan=False,
    )
    return (text + "\n").encode("utf-8")


def _write_json(path: Path, value: Any) -> str:
    payload = _dump_json_bytes(value)
    path.write_bytes(payload)
    return hashlib.sha256(payload).hexdigest()


def _write_csv(path: Path, rows: list[dict[str, Any]], fields: list[str]) -> str:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=fields,
            extrasaction="ignore",
            lineterminator="\n",
        )
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    payload = path.read_bytes()
    return hashlib.sha256(payload).hexdigest()


def _reference_comparison(
    zone: dict[str, Any],
    preprocessed_zone: dict[str, Any],
    hmm_result: dict[str, Any],
    decisions: dict[str, Any],
    config: dict[str, Any],
    dates: list[str],
) -> dict[str, Any]:
    matrix = np.asarray(
        preprocessed_zone["normalized_observation_matrix"], dtype=float
    )
    observations = matrix[:, 0]
    final_params = hmm_result["final_parameters"]
    from .hmm import HMMParameters

    params = HMMParameters.from_dict(final_params)
    variance_scale = np.asarray(hmm_result["variance_scale"], dtype=float)
    reference = reference_forward_backward(
        observations, params, variance_scale
    )
    main_posterior = np.asarray(hmm_result["state_posterior"], dtype=float)
    reference_posterior = np.asarray(reference["posterior"], dtype=float)
    difference = np.abs(main_posterior - reference_posterior)
    daily_max_abs_difference = [
        float(value) for value in difference.max(axis=1)
    ]
    max_abs = float(difference.max())
    mean_abs = float(difference.mean())
    loglik_difference = abs(
        float(hmm_result["log_likelihood"])
        - float(reference["log_likelihood"])
    )

    lower = float(zone["soil"]["lower_threshold"])
    upper = float(zone["soil"]["upper_threshold"])
    means_physical = np.asarray(
        final_params["emission_means_physical"], dtype=float
    )
    floor = float(config.get("confidence_floor", 0.58))
    mismatch_dates: list[str] = []
    reference_decisions: list[dict[str, Any]] = []
    for t, row in enumerate(reference_posterior):
        expected = float(np.dot(row, means_physical))
        if expected < lower:
            provisional = "HIGH"
        elif expected > upper:
            provisional = "LOW"
        else:
            provisional = "MEDIUM"
        confidence = float(row.max())
        level = "REVIEW" if confidence < floor else provisional
        main_level = decisions["daily"][t]["level"]
        if level != main_level:
            mismatch_dates.append(dates[t])
        reference_decisions.append(
            {
                "date": dates[t],
                "level": level,
                "provisional_level": provisional,
                "confidence": confidence,
                "expected_moisture_physical": expected,
            }
        )
    tolerance = 1e-8
    return {
        "zone_id": zone["zone_id"],
        "reference_implementation": "scalar-log-space-reference-v1",
        "posterior_max_abs_difference": max_abs,
        "posterior_mean_abs_difference": mean_abs,
        "daily_max_abs_posterior_difference": daily_max_abs_difference,
        "log_likelihood_abs_difference": loglik_difference,
        "decision_mismatch_dates": mismatch_dates,
        "decision_mismatch_count": len(mismatch_dates),
        "posterior_tolerance": tolerance,
        "passed": bool(
            max_abs <= tolerance
            and loglik_difference <= tolerance
            and len(mismatch_dates) == 0
        ),
        "reference_daily_decisions": reference_decisions,
    }


def _zone_metrics(
    zone_payload: dict[str, Any],
    zone: dict[str, Any],
    decisions: dict[str, Any],
    hmm_result: dict[str, Any],
    config: dict[str, Any],
) -> dict[str, Any]:
    truth_states = np.asarray(
        zone_payload["truth"]["state_index"], dtype=int
    )
    posterior = np.asarray(hmm_result["state_posterior"], dtype=float)
    map_state = np.asarray(hmm_result["map_state_index"], dtype=int)
    truth_posterior = posterior[np.arange(len(truth_states)), truth_states]
    floor = float(config.get("confidence_floor", 0.58))

    truth_levels = np.array(
        [demand_level_for_state(int(state), zone) for state in truth_states],
        dtype=object,
    )
    decision_levels = np.array(
        [item["level"] for item in decisions["daily"]], dtype=object
    )
    definite = decision_levels != "REVIEW"
    comparisons = definite & (truth_levels == decision_levels)
    decision_accuracy = (
        float(comparisons.sum() / definite.sum()) if definite.any() else None
    )
    all_comparisons = truth_levels == decision_levels
    drift = hmm_result["parameter_drift"]
    mean_shift = max(
        abs(value)
        for value in drift["emission_means_physical_change"]
    )
    transition_shift = abs(drift["transition_max_abs_change"])
    drift_flag = bool(
        mean_shift
        >= float(
            config.get("decision", {}).get(
                "parameter_drift_mean_moisture", 0.025
            )
        )
        or transition_shift
        >= float(
            config.get("decision", {}).get(
                "parameter_drift_transition", 0.08
            )
        )
    )
    return {
        "zone_id": zone["zone_id"],
        "days": int(len(truth_states)),
        "state_map_accuracy": float(np.mean(map_state == truth_states)),
        "state_map_correct_days": int(np.sum(map_state == truth_states)),
        "demand_accuracy_definite_days": decision_accuracy,
        "demand_correct_definite_days": int(comparisons.sum()),
        "definite_day_count": int(definite.sum()),
        "review_day_count": int((~definite).sum()),
        "review_rate": float(np.mean(~definite)),
        "demand_accuracy_all_days_with_review_as_miss": float(
            np.mean(all_comparisons)
        ),
        "posterior_mean_probability_of_truth_state": float(
            truth_posterior.mean()
        ),
        "posterior_coverage_at_0_5": float(
            np.mean(truth_posterior >= 0.5)
        ),
        "posterior_coverage_at_confidence_floor": float(
            np.mean(truth_posterior >= floor)
        ),
        "top1_posterior_coverage": float(
            np.mean(map_state == truth_states)
        ),
        "parameter_drift": {
            "max_emission_mean_shift_physical": float(mean_shift),
            "transition_max_abs_change": float(transition_shift),
            "flag": drift_flag,
        },
    }


def _decision_audit(
    zone_payload: dict[str, Any],
    zone: dict[str, Any],
    decisions: dict[str, Any],
    hmm_result: dict[str, Any],
    config: dict[str, Any],
) -> dict[str, Any]:
    truth_states = np.asarray(
        zone_payload["truth"]["state_index"], dtype=int
    )
    posterior = np.asarray(hmm_result["state_posterior"], dtype=float)
    drift = hmm_result["parameter_drift"]
    mean_shift = max(
        abs(value)
        for value in drift["emission_means_physical_change"]
    )
    transition_shift = abs(drift["transition_max_abs_change"])
    mean_threshold = float(
        config.get("decision", {}).get(
            "parameter_drift_mean_moisture", 0.025
        )
    )
    transition_threshold = float(
        config.get("decision", {}).get(
            "parameter_drift_transition", 0.08
        )
    )
    parameter_drift_flag = bool(
        mean_shift >= mean_threshold
        or transition_shift >= transition_threshold
    )

    daily: list[dict[str, Any]] = []
    for t, decision in enumerate(decisions["daily"]):
        truth_state = int(truth_states[t])
        truth_probability = float(posterior[t, truth_state])
        map_state = int(decision["posterior_state_index"])
        truth_level = demand_level_for_state(truth_state, zone)
        matches = decision["level"] == truth_level
        if decision["level"] == "REVIEW":
            origin = "manual_review"
        elif matches and truth_state == 0:
            origin = "true_deficit_signal"
        elif matches:
            origin = "truth_state_signal"
        elif parameter_drift_flag:
            origin = "possible_parameter_drift"
        else:
            origin = "observation_noise_or_weather_effect"
        daily.append(
            {
                "date": decision["date"],
                "decision_level": decision["level"],
                "truth_state_index": truth_state,
                "truth_state_label": STATE_LABELS[truth_state],
                "truth_level": truth_level,
                "truth_state_posterior": truth_probability,
                "map_state_index": map_state,
                "map_state_label": STATE_LABELS[map_state],
                "map_state_matches_truth": bool(map_state == truth_state),
                "decision_matches_truth_level": bool(matches),
                "decision_origin": origin,
                "parameter_drift_flag": parameter_drift_flag,
                "posterior_top1": float(
                    decision["posterior_basis"]["max_posterior"]
                ),
            }
        )
    return {
        "zone_id": zone["zone_id"],
        "parameter_audit": {
            "max_emission_mean_shift_physical": float(mean_shift),
            "transition_max_abs_change": float(transition_shift),
            "mean_shift_threshold": mean_threshold,
            "transition_shift_threshold": transition_threshold,
            "parameter_drift_flag": parameter_drift_flag,
            "interpretation": (
                "参数估计相对初值偏移较大；错判更可能来自参数漂移"
                if parameter_drift_flag
                else "参数估计相对初值稳定；错判更可能来自单日观测扰动"
            ),
        },
        "daily": daily,
    }


def _nearest_valid_before_after(
    values: list[float], mask: list[bool], index: int
) -> float | None:
    previous = None
    following = None
    for t in range(index - 1, -1, -1):
        if mask[t]:
            previous = float(values[t])
            break
    for t in range(index + 1, len(values)):
        if mask[t]:
            following = float(values[t])
            break
    if previous is not None and following is not None:
        return 0.5 * (previous + following)
    if previous is not None:
        return previous
    if following is not None:
        return following
    return None


def _validate_anomalies(
    zone_payload: dict[str, Any],
    zone: dict[str, Any],
    preprocessed_zone: dict[str, Any],
    decisions: dict[str, Any],
    transitions: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    saturation = float(zone["soil"]["saturation"])
    soil = np.asarray(
        preprocessed_zone["imputed_physical"]["soil_moisture"], dtype=float
    )
    rain = np.asarray(
        preprocessed_zone["imputed_physical"]["precipitation"], dtype=float
    )
    temp = np.asarray(
        preprocessed_zone["imputed_physical"]["temperature"], dtype=float
    )
    truth_states = np.asarray(zone_payload["truth"]["state_index"], dtype=int)
    levels = [item["level"] for item in decisions["daily"]]

    for interval in zone_payload["anomaly_intervals"]:
        lo = int(interval["start_index"])
        hi = int(interval["end_index"])
        near_transitions = [
            item
            for item in transitions
            if max(0, lo - 1) <= item["transition_index"] <= min(
                len(levels) - 1, hi + 2
            )
        ]
        kind = interval["type"]
        checks: dict[str, Any] = {
            "interval_length": hi - lo + 1,
            "transitions_near_interval": len(near_transitions),
            "transition_dates": [
                item["transition_date"] for item in near_transitions
            ],
        }
        passed = True
        if kind == "drought":
            pre_mean = float(soil[max(0, lo - 5):lo].mean()) if lo > 0 else float(soil[lo])
            in_mean = float(soil[lo : hi + 1].mean())
            deficit_fraction = float(np.mean(truth_states[lo : hi + 1] == 0))
            checks.update(
                {
                    "pre_interval_soil_mean": pre_mean,
                    "interval_soil_mean": in_mean,
                    "soil_moisture_drop": pre_mean - in_mean,
                    "truth_deficit_fraction": deficit_fraction,
                    "drought_transition_evidence": any(
                        item["anomaly_context"]
                        and item["anomaly_context"]["type"] == "drought"
                        for item in near_transitions
                    ),
                }
            )
            passed = (
                in_mean < pre_mean - 0.003
                and deficit_fraction >= 0.75
            )
        elif kind == "heavy_rain":
            rain_total = float(rain[lo : hi + 1].sum())
            pre_soil = float(soil[max(0, lo - 3):lo].mean()) if lo > 0 else float(soil[lo])
            peak_soil = float(soil[lo : hi + 1].max())
            checks.update(
                {
                    "rain_total_mm": rain_total,
                    "expected_rain_mm": float(interval.get("rain_mm", 80.0)),
                    "pre_interval_soil_mean": pre_soil,
                    "peak_interval_soil": peak_soil,
                    "soil_surge": peak_soil - pre_soil,
                    "precipitation_transition_evidence": any(
                        "precipitation" in item["trigger_factors"]
                        for item in near_transitions
                    ),
                }
            )
            passed = (
                rain_total >= float(interval.get("rain_mm", 80.0)) * 0.85
                and peak_soil - pre_soil >= 0.02
            )
        elif kind == "missing":
            interval_values = soil[lo : hi + 1]
            in_bounds = bool(
                np.all(interval_values >= 0.0)
                and np.all(interval_values <= saturation)
            )
            fills = preprocessed_zone["fill_sources"]["soil_moisture"][
                lo : hi + 1
            ]
            all_imputed = all(source != "observed" for source in fills)
            rain_zero = bool(np.all(rain[lo : hi + 1] == 0.0))
            temp_raw_mask = preprocessed_zone["raw_missing_mask"][
                "temperature"
            ][lo : hi + 1]
            temp_imputed = temp[lo : hi + 1]
            temp_fill_sources = preprocessed_zone["fill_sources"][
                "temperature"
            ][lo : hi + 1]
            neighbor_rule_holds = True
            for offset, (missing_flag, source, value) in enumerate(
                zip(temp_raw_mask, temp_fill_sources, temp_imputed)
            ):
                if not missing_flag:
                    continue
                if source != FILL_NEIGHBOR:
                    neighbor_rule_holds = False
                    break
                expected = _nearest_valid_before_after(
                    preprocessed_zone["imputed_physical"]["temperature"],
                    [
                        not flag
                        for flag in preprocessed_zone["raw_missing_mask"][
                            "temperature"
                        ]
                    ],
                    lo + offset,
                )
                if expected is not None and abs(float(value) - expected) > 1e-6:
                    neighbor_rule_holds = False
                    break
            warning_transitions = [
                item
                for item in near_transitions
                if item["credibility_warning"]["near_missing"]
            ]
            checks.update(
                {
                    "all_soil_values_imputed": all_imputed,
                    "imputed_soil_within_bounds": in_bounds,
                    "precipitation_missing_as_zero": rain_zero,
                    "temperature_neighbor_mean_rule": neighbor_rule_holds,
                    "transitions_with_missing_credibility_warning": len(
                        warning_transitions
                    ),
                }
            )
            passed = all_imputed and in_bounds and rain_zero
        else:
            checks["message"] = "auxiliary anomaly type"

        results.append(
            {
                "zone_id": zone["zone_id"],
                "type": kind,
                "start_date": interval["start_date"],
                "end_date": interval["end_date"],
                "checks": checks,
                "passed": bool(passed),
            }
        )
    return results


def _build_verification(
    dataset: dict[str, Any],
    config: dict[str, Any],
    preprocessed: dict[str, Any],
    hmm_by_zone: dict[str, dict[str, Any]],
    decisions_by_zone: dict[str, dict[str, Any]],
    transitions_by_zone: dict[str, list[dict[str, Any]]],
    references_by_zone: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    payload_by_zone = {
        zone["zone_id"]: zone for zone in dataset["zones"]
    }
    pre_by_zone = {
        zone["zone_id"]: zone for zone in preprocessed["zones"]
    }
    zone_metrics: list[dict[str, Any]] = []
    anomaly_checks: list[dict[str, Any]] = []
    for zone in config["zones"]:
        zone_id = zone["zone_id"]
        zone_metrics.append(
            _zone_metrics(
                payload_by_zone[zone_id],
                zone,
                decisions_by_zone[zone_id],
                hmm_by_zone[zone_id],
                config,
            )
        )
        anomaly_checks.extend(
            _validate_anomalies(
                payload_by_zone[zone_id],
                zone,
                pre_by_zone[zone_id],
                decisions_by_zone[zone_id],
                transitions_by_zone.get(zone_id, []),
            )
        )

    reference_pass = all(
        item["passed"] for item in references_by_zone.values()
    )
    anomaly_pass = all(item["passed"] for item in anomaly_checks)
    aggregate_accuracy_values = [
        item["demand_accuracy_definite_days"]
        for item in zone_metrics
        if item["demand_accuracy_definite_days"] is not None
    ]
    return {
        "schema_version": "1.0",
        "config_fingerprint": dataset["config_fingerprint"],
        "zone_metrics": zone_metrics,
        "aggregate": {
            "mean_demand_accuracy_definite_days": (
                float(np.mean(aggregate_accuracy_values))
                if aggregate_accuracy_values
                else None
            ),
            "mean_state_map_accuracy": float(
                np.mean(
                    [item["state_map_accuracy"] for item in zone_metrics]
                )
            ),
            "mean_posterior_coverage_at_0_5": float(
                np.mean(
                    [
                        item["posterior_coverage_at_0_5"]
                        for item in zone_metrics
                    ]
                )
            ),
            "reference_posterior_pass": reference_pass,
            "anomaly_checks_pass": anomaly_pass,
        },
        "reference_comparison": {
            zone_id: payload
            for zone_id, payload in references_by_zone.items()
        },
        "anomaly_checks": anomaly_checks,
        "acceptance": {
            "demand_accuracy": (
                "各分区确定等级日与真值状态映射等级逐日比对"
            ),
            "posterior_coverage": (
                "真值状态的后验概率 >= 0.5 的日占比，"
                "同时报告 >= 置信度下限的覆盖率"
            ),
            "reference_check": (
                "独立标量对数空间前向-后向路径逐日后验最大绝对差 <= 1e-8"
            ),
            "anomaly_check": (
                "持续干旱、强降水、连续缺测三段的插补/跃迁证据"
            ),
        },
    }


def run_pipeline(
    config: dict[str, Any],
    results_dir: str | os.PathLike[str] | None = None,
    *,
    dataset: dict[str, Any] | None = None,
) -> dict[str, Any]:
    validate_config(config)
    if dataset is None:
        dataset = generate_dataset(config)

    preprocessed = preprocess_dataset(dataset)
    pre_by_zone = {
        zone["zone_id"]: zone for zone in preprocessed["zones"]
    }
    payload_by_zone = {
        zone["zone_id"]: zone for zone in dataset["zones"]
    }
    decision_config = dict(config.get("decision", {}))
    decision_config["confidence_floor"] = float(
        config.get("confidence_floor", 0.58)
    )

    hmm_by_zone: dict[str, dict[str, Any]] = {}
    decisions_by_zone: dict[str, dict[str, Any]] = {}
    transitions_by_zone: dict[str, list[dict[str, Any]]] = {}
    references_by_zone: dict[str, dict[str, Any]] = {}

    for zone in config["zones"]:
        zone_id = zone["zone_id"]
        hmm_result = fit_zone_hmm(
            payload_by_zone[zone_id],
            pre_by_zone[zone_id],
            zone,
            config,
        )
        decisions = decide_zone(
            zone,
            hmm_result["state_posterior"],
            dataset["dates"],
            decision_config,
            pre_by_zone[zone_id]["daily_missing_context"],
            hmm_result["final_parameters"],
        )
        decisions["audit"] = _decision_audit(
            payload_by_zone[zone_id],
            zone,
            decisions,
            hmm_result,
            config,
        )
        transitions = detect_transitions(
            zone,
            payload_by_zone[zone_id],
            pre_by_zone[zone_id],
            decisions,
            hmm_result,
            {
                "dates": dataset["dates"],
                "decision": decision_config,
            },
        )
        reference = _reference_comparison(
            zone,
            pre_by_zone[zone_id],
            hmm_result,
            decisions,
            decision_config,
            dataset["dates"],
        )
        hmm_by_zone[zone_id] = hmm_result
        decisions_by_zone[zone_id] = decisions
        transitions_by_zone[zone_id] = transitions
        references_by_zone[zone_id] = reference

    schedule_config = dict(config)
    schedule_config["dates"] = dataset["dates"]
    schedule = build_schedule(
        schedule_config, decisions_by_zone, transitions_by_zone
    )
    verification = _build_verification(
        dataset,
        config,
        preprocessed,
        hmm_by_zone,
        decisions_by_zone,
        transitions_by_zone,
        references_by_zone,
    )

    result: dict[str, Any] = {
        "schema_version": "1.0",
        "config_fingerprint": dataset["config_fingerprint"],
        "dataset_fingerprint": dataset["dataset_fingerprint"],
        "seed": config["seed"],
        "start_date": config["start_date"],
        "days": config["days"],
        "dates": dataset["dates"],
        "zones": {
            zone["zone_id"]: {
                "hmm": hmm_by_zone[zone["zone_id"]],
                "decisions": decisions_by_zone[zone["zone_id"]],
                "transitions": transitions_by_zone[zone["zone_id"]],
                "reference_check": references_by_zone[zone["zone_id"]],
            }
            for zone in config["zones"]
        },
        "schedule": schedule,
        "verification": verification,
    }
    result["summary"] = {
        "overall_pass": bool(
            verification["aggregate"]["reference_posterior_pass"]
            and verification["aggregate"]["anomaly_checks_pass"]
        ),
        "mean_demand_accuracy_definite_days": verification["aggregate"][
            "mean_demand_accuracy_definite_days"
        ],
        "mean_state_map_accuracy": verification["aggregate"][
            "mean_state_map_accuracy"
        ],
        "mean_posterior_coverage_at_0_5": verification["aggregate"][
            "mean_posterior_coverage_at_0_5"
        ],
        "reference_posterior_pass": verification["aggregate"][
            "reference_posterior_pass"
        ],
        "anomaly_checks_pass": verification["aggregate"][
            "anomaly_checks_pass"
        ],
        "top_schedule_item": (
            schedule["items"][0]["zone_id"] if schedule["items"] else None
        ),
    }

    if results_dir is not None:
        _persist(result, dataset, preprocessed, results_dir)
    return result


def _persist(
    result: dict[str, Any],
    dataset: dict[str, Any],
    preprocessed: dict[str, Any],
    results_dir: str | os.PathLike[str],
) -> None:
    path = Path(results_dir)
    path.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, str] = {}

    # Dataset is written from its byte-stable serializer.
    dataset_bytes = dataset_to_json_bytes(dataset)
    (path / "dataset.json").write_bytes(dataset_bytes)
    manifest["dataset.json"] = hashlib.sha256(dataset_bytes).hexdigest()

    config_bytes = _dump_json_bytes(dataset["config"])
    (path / "config.json").write_bytes(config_bytes)
    manifest["config.json"] = hashlib.sha256(config_bytes).hexdigest()
    manifest["preprocessing.json"] = _write_json(
        path / "preprocessing.json", preprocessed
    )

    hmm_parameters = {
        "schema_version": "1.0",
        "config_fingerprint": result["config_fingerprint"],
        "zones": [
            {
                "zone_id": zone_id,
                "initial_parameters": payload["hmm"]["initial_parameters"],
                "prior_parameters": payload["hmm"]["prior_parameters"],
                "final_parameters": payload["hmm"]["final_parameters"],
                "parameter_drift": payload["hmm"]["parameter_drift"],
                "log_likelihood": payload["hmm"]["log_likelihood"],
                "converged": payload["hmm"]["converged"],
                "n_iterations": payload["hmm"]["n_iterations"],
                "iterations": payload["hmm"]["iterations"],
            }
            for zone_id, payload in result["zones"].items()
        ],
    }
    manifest["hmm_parameters.json"] = _write_json(
        path / "hmm_parameters.json", hmm_parameters
    )

    posteriors = {
        "schema_version": "1.0",
        "config_fingerprint": result["config_fingerprint"],
        "states": list(STATE_LABELS),
        "zones": [
            {
                "zone_id": zone_id,
                "posterior": payload["hmm"]["state_posterior"],
                "map_state_index": payload["hmm"]["map_state_index"],
                "map_state_label": payload["hmm"]["map_state_label"],
                "confidence": payload["hmm"]["posterior_confidence"],
                "variance_scale": payload["hmm"]["variance_scale"],
            }
            for zone_id, payload in result["zones"].items()
        ],
    }
    manifest["posterior_probabilities.json"] = _write_json(
        path / "posterior_probabilities.json", posteriors
    )

    manifest["decisions.json"] = _write_json(
        path / "decisions.json",
        {
            "schema_version": "1.0",
            "config_fingerprint": result["config_fingerprint"],
            "zones": [
                payload["decisions"]
                for payload in result["zones"].values()
            ],
        },
    )
    manifest["decision_audit.json"] = _write_json(
        path / "decision_audit.json",
        {
            "schema_version": "1.0",
            "config_fingerprint": result["config_fingerprint"],
            "zones": [
                payload["decisions"]["audit"]
                for payload in result["zones"].values()
            ],
        },
    )
    manifest["transitions.json"] = _write_json(
        path / "transitions.json",
        {
            "schema_version": "1.0",
            "config_fingerprint": result["config_fingerprint"],
            "zones": [
                {
                    "zone_id": zone_id,
                    "transitions": payload["transitions"],
                }
                for zone_id, payload in result["zones"].items()
            ],
        },
    )
    manifest["schedule.json"] = _write_json(
        path / "schedule.json", result["schedule"]
    )
    manifest["verification.json"] = _write_json(
        path / "verification.json", result["verification"]
    )
    manifest["run_summary.json"] = _write_json(
        path / "run_summary.json", result["summary"]
    )

    posterior_rows: list[dict[str, Any]] = []
    decision_rows: list[dict[str, Any]] = []
    for zone_id, payload in result["zones"].items():
        hmm = payload["hmm"]
        daily = payload["decisions"]["daily"]
        for t, date in enumerate(result["dates"]):
            row = hmm["state_posterior"][t]
            daily_item = daily[t]
            posterior_rows.append(
                {
                    "zone_id": zone_id,
                    "date": date,
                    "p_deficit": f"{row[0]:.8f}",
                    "p_suitable": f"{row[1]:.8f}",
                    "p_excess": f"{row[2]:.8f}",
                    "map_state": hmm["map_state_label"][t],
                    "confidence": f"{hmm['posterior_confidence'][t]:.8f}",
                }
            )
            decision_rows.append(
                {
                    "zone_id": zone_id,
                    "date": date,
                    "level": daily_item["level"],
                    "provisional_level": daily_item[
                        "provisional_level"
                    ],
                    "confidence": f"{daily_item['confidence']:.8f}",
                    "review_required": daily_item["review_required"],
                    "map_state": daily_item["posterior_state_label"],
                    "expected_moisture": (
                        f"{daily_item['expected_moisture_physical']:.8f}"
                    ),
                    "evidence_reliability": (
                        f"{daily_item['evidence_reliability']['reliability']:.4f}"
                    ),
                    "posterior_deficit": (
                        f"{daily_item['posterior_basis']['deficit']:.8f}"
                    ),
                    "posterior_suitable": (
                        f"{daily_item['posterior_basis']['suitable']:.8f}"
                    ),
                    "posterior_excess": (
                        f"{daily_item['posterior_basis']['excess']:.8f}"
                    ),
                }
            )
    manifest["posterior_probabilities.csv"] = _write_csv(
        path / "posterior_probabilities.csv",
        posterior_rows,
        [
            "zone_id",
            "date",
            "p_deficit",
            "p_suitable",
            "p_excess",
            "map_state",
            "confidence",
        ],
    )
    manifest["decisions.csv"] = _write_csv(
        path / "decisions.csv",
        decision_rows,
        [
            "zone_id",
            "date",
            "level",
            "provisional_level",
            "confidence",
            "review_required",
            "map_state",
            "expected_moisture",
            "evidence_reliability",
            "posterior_deficit",
            "posterior_suitable",
            "posterior_excess",
        ],
    )

    manifest_payload = {
        "schema_version": "1.0",
        "config_fingerprint": result["config_fingerprint"],
        "seed": result["seed"],
        "files": manifest,
    }
    _write_json(path / "manifest.json", manifest_payload)


def load_json(path: str | os.PathLike[str]) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def verify_results(results_dir: str | os.PathLike[str]) -> dict[str, Any]:
    """Re-run the independent reference against persisted artifacts."""

    path = Path(results_dir)
    dataset = load_json(path / "dataset.json")
    hmm_parameters = load_json(path / "hmm_parameters.json")
    decisions = load_json(path / "decisions.json")
    preprocessed = load_json(path / "preprocessing.json")
    config = dataset["config"]
    payload_by_zone = {
        zone["zone_id"]: zone for zone in dataset["zones"]
    }
    pre_by_zone = {
        zone["zone_id"]: zone for zone in preprocessed["zones"]
    }
    decision_by_zone = {
        item["zone_id"]: item for item in decisions["zones"]
    }
    params_by_zone = {
        item["zone_id"]: item for item in hmm_parameters["zones"]
    }
    posterior_file = load_json(path / "posterior_probabilities.json")
    posterior_by_zone = {
        item["zone_id"]: item for item in posterior_file["zones"]
    }

    decisions_by_zone: dict[str, dict[str, Any]] = {}
    hmm_by_zone: dict[str, dict[str, Any]] = {}
    references: dict[str, dict[str, Any]] = {}
    for zone in config["zones"]:
        zone_id = zone["zone_id"]
        posterior_payload = posterior_by_zone[zone_id]
        ref = _reference_comparison(
            zone,
            pre_by_zone[zone_id],
            {
                "final_parameters": params_by_zone[zone_id][
                    "final_parameters"
                ],
                "state_posterior": posterior_payload["posterior"],
                "log_likelihood": params_by_zone[zone_id][
                    "log_likelihood"
                ],
                "variance_scale": posterior_payload["variance_scale"],
            },
            decision_by_zone[zone_id],
            config,
            dataset["dates"],
        )
        references[zone_id] = ref

    return {
        "schema_version": "1.0",
        "results_dir": str(path),
        "reference_comparison": references,
        "all_reference_checks_pass": all(
            item["passed"] for item in references.values()
        ),
    }
