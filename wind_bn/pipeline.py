from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from .common import ensure_directory, read_json, round_floats, stable_hash, write_json
from .discretization import (
    encode_training_matrix,
    evidence_from_row,
    fit_discretizers,
    mutual_information_table,
)
from .evaluation import (
    evaluate_probability_predictions,
    make_selection_conclusion,
    predict_with_bayesian_network,
    select_candidate,
    train_logistic_baseline,
)
from .generator import generate_samples
from .inference import BayesianNetwork, infer_blade_record
from .learning import learn_parameters, node_cardinalities_and_labels
from .persistence import (
    make_diagnostics_view,
    make_test_evidence_artifact,
    verify_reload_consistency,
    write_split_csv,
)
from .structure import build_structure


def _feature_metadata(config: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        item["name"]: item for item in config["data"]["features"]
    }


def _train_network(
    bundle: Any,
    config: dict[str, Any],
    bins: int,
    smoothing: float,
) -> dict[str, Any]:
    feature_names = list(bundle.feature_names)
    target_names = list(config["inference"]["query_nodes"])
    train_indices = bundle.split_indices["train"]
    train_features = bundle.features[train_indices]
    train_labels = {
        target: bundle.labels[target][train_indices]
        for target in target_names
    }
    binning_config = dict(config["binning"])
    binning_config["bins"] = int(bins)
    discretizers = fit_discretizers(
        feature_names, train_features, binning_config
    )
    train_encoded = encode_training_matrix(
        feature_names, train_features, discretizers
    )
    mi_table = mutual_information_table(
        feature_names,
        train_encoded,
        train_labels,
        discretizers,
        config["variable_selection"],
    )
    metadata = _feature_metadata(config)
    for row in mi_table["variables"]:
        row["display_name"] = metadata[row["feature"]].get("display_name")
        row["group"] = metadata[row["feature"]].get("group")
    retained_features = list(mi_table["retained_features"])
    structure = build_structure(
        all_feature_names=feature_names,
        retained_feature_names=retained_features,
        target_names=target_names,
        declarations=config["structure"]["domain_declarations"],
        mi_table=mi_table,
        structure_config=config["structure"],
    )
    cardinalities, state_labels = node_cardinalities_and_labels(
        nodes=structure["nodes"],
        parent_sets=structure["parent_sets"],
        retained_features=retained_features,
        target_names=target_names,
        train_encoded=train_encoded,
        feature_names=feature_names,
        labels=train_labels,
        discretizers=discretizers,
        label_config=config["data"]["labels"],
    )
    learning_config = dict(config["learning"])
    learning_config["smoothing"] = float(smoothing)
    learning = learn_parameters(
        nodes=structure["nodes"],
        parent_sets=structure["parent_sets"],
        retained_features=retained_features,
        feature_names=feature_names,
        target_names=target_names,
        train_encoded=train_encoded,
        labels=train_labels,
        cardinalities=cardinalities,
        state_labels=state_labels,
        learning_config=learning_config,
    )
    model = {
        "schema": "wind_blade_bayesian_network_v1",
        "model_version": "",
        "selected_binning_bins": int(bins),
        "smoothing_strength": float(smoothing),
        "feature_names": feature_names,
        "target_names": target_names,
        "retained_features": retained_features,
        "removed_features": list(mi_table["removed_features"]),
        "nodes": structure["nodes"],
        "parent_sets": structure["parent_sets"],
        "cardinalities": cardinalities,
        "state_labels": state_labels,
        "cpt": learning["cpt"],
        "binning": {
            name: discretizer.describe()
            for name, discretizer in discretizers.items()
        },
        "structure": structure,
        "variable_selection": mi_table,
        "learning": {
            "learning_method": learning["learning_method"],
            "smoothing_strength": learning["smoothing_strength"],
            "sparse_parent_combination_threshold": learning[
                "sparse_parent_combination_threshold"
            ],
            "n_training_samples": learning["n_training_samples"],
            "node_logs": learning["node_logs"],
        },
    }
    return {
        "model": model,
        "discretizers": discretizers,
        "train_encoded": train_encoded,
        "mi_table": mi_table,
        "structure": structure,
        "learning": learning,
    }


def _auc(probabilities: np.ndarray, labels: np.ndarray) -> float:
    positives = labels == 1
    n_positive = int(np.sum(positives))
    n_negative = int(np.sum(~positives))
    if n_positive == 0 or n_negative == 0:
        return 0.5
    order = np.argsort(probabilities, kind="mergesort")
    sorted_values = probabilities[order]
    ranks = np.empty(probabilities.size, dtype=float)
    start = 0
    while start < probabilities.size:
        end = start + 1
        while end < probabilities.size and sorted_values[end] == sorted_values[start]:
            end += 1
        average_rank = (start + 1 + end) / 2.0
        ranks[order[start:end]] = average_rank
        start = end
    rank_sum_positive = float(np.sum(ranks[positives]))
    return (
        rank_sum_positive - n_positive * (n_positive + 1) / 2.0
    ) / float(n_positive * n_negative)


def _truth_crosscheck(
    model: dict[str, Any],
    config: dict[str, Any],
    test_probabilities: dict[str, np.ndarray],
    test_labels: dict[str, np.ndarray],
    target_names: list[str],
) -> dict[str, Any]:
    truth_edges = {
        (str(source), str(target))
        for source, target in config["data"]["generator"]["true_structure"]
    }
    retained_nodes = set(model["retained_features"])
    expected_edges = {
        edge for edge in truth_edges if edge[0] in retained_nodes
    }
    actual_edges = {
        (edge["from"], edge["to"]) for edge in model["structure"]["edges"]
    }
    missing_truth_edges = sorted(expected_edges - actual_edges)
    unexpected_edges = sorted(actual_edges - expected_edges)

    cpt_integrity_errors: list[dict[str, Any]] = []
    smoothing_errors: list[dict[str, Any]] = []
    smoothing = float(model["smoothing_strength"])
    for node, table in model["cpt"].items():
        cardinality = int(table["node_cardinality"])
        global_counts = np.zeros(cardinality, dtype=float)
        for entry in table["entries"]:
            counts = np.asarray(entry["counts"], dtype=float)
            global_counts += counts
            probabilities = np.asarray(
                entry["smoothed_probabilities"], dtype=float
            )
            row_sum = float(np.sum(probabilities))
            if abs(row_sum - 1.0) > 1.0e-10:
                cpt_integrity_errors.append(
                    {
                        "node": node,
                        "parent_indices": entry["parent_indices"],
                        "row_sum": row_sum,
                    }
                )
        global_total = float(np.sum(global_counts))
        for entry in table["entries"]:
            counts = np.asarray(entry["counts"], dtype=float)
            total = float(np.sum(counts))
            if total > 0.0:
                expected = (counts + smoothing) / (
                    total + smoothing * cardinality
                )
            else:
                expected = (global_counts + smoothing) / (
                    global_total + smoothing * cardinality
                )
            actual = np.asarray(entry["smoothed_probabilities"], dtype=float)
            difference = float(np.max(np.abs(expected - actual)))
            if difference > 1.0e-10:
                smoothing_errors.append(
                    {
                        "node": node,
                        "parent_indices": entry["parent_indices"],
                        "max_abs_difference": difference,
                    }
                )

    direction: dict[str, Any] = {}
    for target in target_names:
        probabilities = test_probabilities[target]
        labels = test_labels[target]
        positive_mask = labels == 1
        negative_mask = labels == 0
        auc = _auc(probabilities, labels)
        positive_mean = (
            float(np.mean(probabilities[positive_mask]))
            if np.any(positive_mask)
            else None
        )
        negative_mean = (
            float(np.mean(probabilities[negative_mask]))
            if np.any(negative_mask)
            else None
        )
        direction_ok = (
            positive_mean is not None
            and negative_mean is not None
            and positive_mean > negative_mean
            and auc >= 0.5
        )
        direction[target] = {
            "auc": float(auc),
            "mean_probability_for_true_positive": positive_mean,
            "mean_probability_for_true_negative": negative_mean,
            "direction_verified": bool(direction_ok),
            "rule": "true-positive samples must have higher mean posterior and AUC must be at least 0.5",
        }

    structure_ok = not missing_truth_edges and not unexpected_edges
    cpt_ok = not cpt_integrity_errors and not smoothing_errors
    direction_ok = all(
        item["direction_verified"] for item in direction.values()
    )
    return {
        "status": (
            "PASS" if structure_ok and cpt_ok and direction_ok else "FAIL"
        ),
        "structure_crosscheck": {
            "expected_truth_edges": [list(edge) for edge in sorted(expected_edges)],
            "actual_learned_edges": [list(edge) for edge in sorted(actual_edges)],
            "missing_truth_edges": [list(edge) for edge in missing_truth_edges],
            "unexpected_edges": [list(edge) for edge in unexpected_edges],
            "matches_truth_structure": structure_ok,
        },
        "cpt_crosscheck": {
            "row_normalization_errors": cpt_integrity_errors,
            "smoothing_formula_errors": smoothing_errors,
            "all_rows_normalized": not cpt_integrity_errors,
            "all_smoothed_values_match_formula": not smoothing_errors,
        },
        "posterior_direction_crosscheck": direction,
        "note": (
            "Truth structure is embedded in the sample generator. CPTs are checked "
            "for normalization and exact agreement with counts plus the configured "
            "smoothing formula. Posterior direction is checked against held-out labels."
        ),
    }


def _write_run_artifacts(
    output_root: Path,
    config: dict[str, Any],
    bundle: Any,
    final_training: dict[str, Any],
    evaluation: dict[str, Any],
    inference_results: dict[str, Any],
    diagnostics: dict[str, Any],
    truth_crosscheck: dict[str, Any],
    test_evidence: dict[str, Any],
) -> dict[str, Any]:
    model = final_training["model"]
    version = model["model_version"]
    run_directory = output_root / f"run_{version}"
    ensure_directory(run_directory)
    ensure_directory(run_directory / "data")

    write_json(run_directory / "config_snapshot.json", config, config["runtime"]["json_indent"])
    write_json(run_directory / "model.json", model, config["runtime"]["json_indent"])
    write_json(
        run_directory / "variable_selection.json",
        model["variable_selection"],
        config["runtime"]["json_indent"],
    )
    write_json(
        run_directory / "structure.json",
        model["structure"],
        config["runtime"]["json_indent"],
    )
    parameters = {
        "model_version": version,
        "nodes": model["nodes"],
        "parent_sets": model["parent_sets"],
        "cardinalities": model["cardinalities"],
        "state_labels": model["state_labels"],
        "cpt": model["cpt"],
        "learning": model["learning"],
    }
    write_json(
        run_directory / "parameters.json",
        parameters,
        config["runtime"]["json_indent"],
    )
    write_json(
        run_directory / "evaluation.json",
        evaluation,
        config["runtime"]["json_indent"],
    )
    write_json(
        run_directory / "inference_results.json",
        inference_results,
        config["runtime"]["json_indent"],
    )
    write_json(
        run_directory / "diagnostics.json",
        diagnostics,
        config["runtime"]["json_indent"],
    )
    write_json(
        run_directory / "truth_crosscheck.json",
        truth_crosscheck,
        config["runtime"]["json_indent"],
    )
    write_json(
        run_directory / "data" / "test_evidence.json",
        test_evidence,
        config["runtime"]["json_indent"],
    )
    data_metadata = bundle.metadata()
    data_metadata["seed"] = int(config["runtime"]["seed"])
    data_metadata["label_positive_rates"] = {
        target: float(np.mean(bundle.labels[target]))
        for target in bundle.label_names
    }
    data_metadata["injected_perturbations"] = config["data"]["perturbations"]
    data_metadata["embedded_true_structure"] = config["data"]["generator"][
        "true_structure"
    ]
    write_json(
        run_directory / "data" / "generation_metadata.json",
        data_metadata,
        config["runtime"]["json_indent"],
    )
    if bool(config["persistence"].get("write_train_validation_test_csv", True)):
        for split in ("train", "validation", "test"):
            write_split_csv(
                run_directory / "data" / f"{split}.csv",
                bundle.rows_for_split(split),
            )

    blade_index = {
        "model_version": version,
        "parameter_version_file": "model.json",
        "parameter_table_file": "parameters.json",
        "inference_results_file": "inference_results.json",
        "diagnostics_file": "diagnostics.json",
        "blades": [
            {
                "blade_id": record["blade_id"],
                "sample_index": record["sample_index"],
                "result_index": index,
                "inference_json_pointer": f"/blades/{index}",
            }
            for index, record in enumerate(inference_results["blades"])
        ],
    }
    write_json(
        run_directory / "blade_index.json",
        blade_index,
        config["runtime"]["json_indent"],
    )

    run_summary = {
        "model_version": version,
        "selected_configuration": evaluation["selection_conclusion"][
            "selected_configuration"
        ],
        "counts": {
            "train": int(bundle.split_indices["train"].size),
            "validation": int(bundle.split_indices["validation"].size),
            "test": int(bundle.split_indices["test"].size),
            "retained_features": len(model["retained_features"]),
            "removed_features": len(model["removed_features"]),
            "final_edges": len(model["structure"]["edges"]),
            "inference_records": len(inference_results["blades"]),
        },
        "key_findings": {
            "removed_features": model["removed_features"],
            "cycle_detected": model["structure"]["cycle_detected"],
            "cycle_nodes_sequence": [
                event["cycle_nodes_sequence"]
                for event in model["structure"]["cycle_events"]
            ],
            "truth_crosscheck_status": truth_crosscheck["status"],
            "bn_validation_brier": evaluation["selection_conclusion"][
                "bn_vs_logistic_baseline"
            ]["bn_macro_brier"],
            "logistic_validation_brier": evaluation["selection_conclusion"][
                "bn_vs_logistic_baseline"
            ]["baseline_macro_brier"],
        },
        "guides": {
            "blade_lookup": "Use blade_index.json, then read inference_results.json.",
            "parameter_version": "model_version is stored in every inference record.",
            "reload_check": "Run `python3 main.py --verify-reload`.",
        },
    }
    write_json(
        run_directory / "run_summary.json",
        run_summary,
        config["runtime"]["json_indent"],
    )

    latest = {
        "model_version": version,
        "run_directory": run_directory.name,
        "config_snapshot": f"{run_directory.name}/config_snapshot.json",
        "model_file": f"{run_directory.name}/model.json",
        "parameters_file": f"{run_directory.name}/parameters.json",
        "variable_selection_file": f"{run_directory.name}/variable_selection.json",
        "structure_file": f"{run_directory.name}/structure.json",
        "inference_results_file": f"{run_directory.name}/inference_results.json",
        "diagnostics_file": f"{run_directory.name}/diagnostics.json",
        "blade_index_file": f"{run_directory.name}/blade_index.json",
        "truth_crosscheck_file": f"{run_directory.name}/truth_crosscheck.json",
        "verification_file": f"{run_directory.name}/verification.json",
        "run_summary_file": f"{run_directory.name}/run_summary.json",
    }
    write_json(output_root / "latest.json", latest, config["runtime"]["json_indent"])
    return {
        "run_directory": run_directory,
        "run_summary": run_summary,
        "latest": latest,
    }


def run_full_pipeline(config_path: str | Path) -> dict[str, Any]:
    config = read_json(config_path)
    output_root = ensure_directory(config["runtime"]["output_dir"])
    bundle = generate_samples(config)
    feature_names = list(bundle.feature_names)
    target_names = list(config["inference"]["query_nodes"])
    label_config = config["data"]["labels"]
    calibration_bins = int(config["evaluation"]["calibration_bins"])
    train_indices = bundle.split_indices["train"]
    validation_indices = bundle.split_indices["validation"]
    test_indices = bundle.split_indices["test"]

    baseline = train_logistic_baseline(
        train_features=bundle.features[train_indices],
        train_labels={
            target: bundle.labels[target][train_indices]
            for target in target_names
        },
        validation_features=bundle.features[validation_indices],
        validation_labels={
            target: bundle.labels[target][validation_indices]
            for target in target_names
        },
        target_names=target_names,
        config=config["evaluation"]["logistic_baseline"],
        calibration_bins=calibration_bins,
    )

    candidate_results: list[dict[str, Any]] = []
    candidate_models: dict[str, dict[str, Any]] = {}
    for candidate in config["evaluation"]["candidate_configs"]:
        candidate_name = str(candidate["name"])
        bins = int(candidate["bins"])
        smoothing = float(candidate["smoothing"])
        training = _train_network(bundle, config, bins, smoothing)
        candidate_models[candidate_name] = training
        network = BayesianNetwork(training["model"])
        validation_probabilities = predict_with_bayesian_network(
            network=network,
            features=bundle.features[validation_indices],
            feature_names=feature_names,
            discretizers=training["discretizers"],
            target_names=target_names,
        )
        metrics = evaluate_probability_predictions(
            probabilities=validation_probabilities,
            labels={
                target: bundle.labels[target][validation_indices]
                for target in target_names
            },
            target_names=target_names,
            calibration_bins=calibration_bins,
        )
        candidate_results.append(
            {
                "candidate_name": candidate_name,
                "bins": bins,
                "smoothing": smoothing,
                "metrics": metrics,
                "retained_features": training["model"]["retained_features"],
                "removed_features": training["model"]["removed_features"],
                "cycle_detected": training["model"]["structure"]["cycle_detected"],
            }
        )

    selection = select_candidate(
        candidate_results, config["evaluation"]["selection"]
    )
    selected_name = selection["selected_candidate"]["candidate_name"]
    final_training = candidate_models[selected_name]
    model = final_training["model"]

    version_material = {
        "config_fingerprint": stable_hash(config),
        "data_bundle_fingerprint": bundle.metadata()["bundle_fingerprint"],
        "selected_candidate": {
            "name": selected_name,
            "bins": model["selected_binning_bins"],
            "smoothing": model["smoothing_strength"],
        },
        "nodes": model["nodes"],
        "parent_sets": model["parent_sets"],
        "binning": model["binning"],
        "cpt": model["cpt"],
    }
    model_version = "v" + stable_hash(version_material)[:16]
    model["model_version"] = model_version
    model["config_fingerprint"] = version_material["config_fingerprint"]
    model["data_bundle_fingerprint"] = version_material[
        "data_bundle_fingerprint"
    ]
    network = BayesianNetwork(model)
    metadata = _feature_metadata(config)

    test_evidence_by_index: dict[int, dict[str, int]] = {}
    raw_values_by_index: dict[int, dict[str, float | None]] = {}
    inference_records: list[dict[str, Any]] = []
    test_probabilities = {
        target: np.zeros(test_indices.size, dtype=float)
        for target in target_names
    }
    for position, row_index in enumerate(test_indices):
        index = int(row_index)
        evidence = evidence_from_row(
            feature_names,
            bundle.features[index],
            final_training["discretizers"],
        )
        evidence = {
            variable: value
            for variable, value in evidence.items()
            if variable in model["retained_features"]
        }
        test_evidence_by_index[index] = evidence
        raw_values = {
            feature_name: (
                None
                if not np.isfinite(float(bundle.features[index, column]))
                else float(bundle.features[index, column])
            )
            for column, feature_name in enumerate(feature_names)
        }
        raw_values_by_index[index] = raw_values
        record = infer_blade_record(
            network=network,
            blade_id=bundle.blade_ids[index],
            sample_index=index,
            evidence=evidence,
            raw_values=raw_values,
            target_names=target_names,
            feature_names=model["retained_features"],
            feature_metadata=metadata,
            inference_config=config["inference"],
            model_version=model_version,
            injected_conflict=bool(bundle.injected_conflict[index]),
            conflict_type=bundle.conflict_type[index],
        )
        record["split"] = "test"
        record["true_labels"] = {
            target: int(bundle.labels[target][index])
            for target in target_names
        }
        record["true_label_display"] = {
            target: label_config[target]["state_names"][
                int(bundle.labels[target][index])
            ]
            for target in target_names
        }
        for target in target_names:
            test_probabilities[target][position] = float(
                record["posterior"][target]["positive_probability"]
            )
        inference_records.append(
            round_floats(record, int(config["runtime"]["float_decimals"]))
        )

    inference_results = {
        "model_version": model_version,
        "data_bundle_fingerprint": bundle.metadata()["bundle_fingerprint"],
        "parameter_version": {
            "model_file": "model.json",
            "parameters_file": "parameters.json",
            "smoothing_strength": model["smoothing_strength"],
            "binning_bins": model["selected_binning_bins"],
        },
        "split": "test",
        "n_records": len(inference_records),
        "blades": inference_records,
    }
    diagnostics = make_diagnostics_view(inference_results, target_names)
    test_metrics = evaluate_probability_predictions(
        probabilities=test_probabilities,
        labels={
            target: bundle.labels[target][test_indices]
            for target in target_names
        },
        target_names=target_names,
        calibration_bins=calibration_bins,
    )
    truth_crosscheck = _truth_crosscheck(
        model=model,
        config=config,
        test_probabilities=test_probabilities,
        test_labels={
            target: bundle.labels[target][test_indices]
            for target in target_names
        },
        target_names=target_names,
    )
    selection_conclusion = make_selection_conclusion(
        selection, baseline["metrics"]
    )
    evaluation = {
        "split_protocol": {
            "training": "used for discretization, MI selection, structure and CPT learning",
            "validation": "used only for candidate configuration selection and baseline comparison",
            "test": "held out; used for final posterior, diagnostics and truth-direction checks",
            "counts": {
                split: int(bundle.split_indices[split].size)
                for split in ("train", "validation", "test")
            },
        },
        "baseline": baseline,
        "candidate_results": candidate_results,
        "selection": selection,
        "selection_conclusion": selection_conclusion,
        "selected_bn_test_holdout_metrics": test_metrics,
    }
    test_evidence = make_test_evidence_artifact(
        bundle=bundle,
        test_indices=test_indices,
        feature_names=feature_names,
        discretizers=final_training["discretizers"],
        evidence_by_index=test_evidence_by_index,
        target_names=target_names,
    )
    artifacts = _write_run_artifacts(
        output_root=output_root,
        config=config,
        bundle=bundle,
        final_training=final_training,
        evaluation=evaluation,
        inference_results=inference_results,
        diagnostics=diagnostics,
        truth_crosscheck=truth_crosscheck,
        test_evidence=test_evidence,
    )
    verification = verify_reload_consistency(
        artifacts["run_directory"],
        float(config["persistence"]["verify_reload_tolerance"]),
    )
    write_json(
        artifacts["run_directory"] / "verification.json",
        verification,
        config["runtime"]["json_indent"],
    )
    return {
        "config": config,
        "bundle": bundle,
        "model": model,
        "evaluation": evaluation,
        "inference_results": inference_results,
        "diagnostics": diagnostics,
        "truth_crosscheck": truth_crosscheck,
        "verification": verification,
        "artifacts": artifacts,
    }


def load_latest_model(output_root: str | Path) -> dict[str, Any]:
    root = Path(output_root)
    latest = read_json(root / "latest.json")
    run_directory = root / latest["run_directory"]
    return {
        "latest": latest,
        "run_directory": run_directory,
        "model": read_json(run_directory / "model.json"),
        "inference_results": read_json(run_directory / "inference_results.json"),
        "diagnostics": read_json(run_directory / "diagnostics.json"),
        "blade_index": read_json(run_directory / "blade_index.json"),
    }
