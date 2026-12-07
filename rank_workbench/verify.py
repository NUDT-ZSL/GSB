"""Acceptance checks against generator truth and SQLite reload."""

from __future__ import annotations

import json
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any

from .db import export_run_artifacts, inspect_family
from .ingest import prepare_dataset
from .io_utils import write_json
from .pipeline import run_workbench
from .propensity import estimate_propensities, weight_for_exposure


def _read_artifact(path: Path) -> Any:
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".jsonl":
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    return json.loads(text)


def _coverage_check(
    ground_truth: dict[str, Any],
    propensity: dict[str, Any],
) -> dict[str, Any]:
    buckets = propensity["buckets"]
    truth_by_min = {
        int(row["position_min"]): row
        for row in ground_truth.get("bucket_truth", [])
    }
    records = []
    relative_covered = 0
    absolute_covered = 0
    evaluated = 0
    for bucket in buckets:
        truth = truth_by_min.get(int(bucket["position_min"]))
        if truth is None:
            continue
        evaluated += 1
        relative_low, relative_high = bucket["confidence_interval"]
        absolute_low, absolute_high = bucket[
            "observed_random_click_rate_ci"
        ]
        truth_relative = float(truth["expected_relative_propensity"])
        truth_absolute = float(truth["expected_random_click_rate"])
        relative_ok = (
            relative_low is not None
            and relative_high is not None
            and relative_low <= truth_relative <= relative_high
        )
        absolute_ok = (
            absolute_low is not None
            and absolute_high is not None
            and absolute_low <= truth_absolute <= absolute_high
        )
        relative_covered += int(relative_ok)
        absolute_covered += int(absolute_ok)
        records.append(
            {
                "bucket_id": bucket["bucket_id"],
                "position_min": bucket["position_min"],
                "estimated_relative_propensity": bucket["propensity"],
                "relative_propensity_ci": bucket["confidence_interval"],
                "truth_relative_propensity": truth_relative,
                "relative_propensity_ci_covered": relative_ok,
                "estimated_absolute_click_rate": bucket[
                    "observed_random_click_rate"
                ],
                "absolute_click_rate_ci": bucket[
                    "observed_random_click_rate_ci"
                ],
                "truth_absolute_click_rate": truth_absolute,
                "absolute_click_rate_ci_covered": absolute_ok,
                "stability": bucket["stability"],
            }
        )
    return {
        "buckets_evaluated": evaluated,
        "relative_propensity_covered": relative_covered,
        "absolute_click_rate_covered": absolute_covered,
        "all_relative_ci_cover_truth": relative_covered == evaluated
        and evaluated > 0,
        "all_absolute_ci_cover_truth": absolute_covered == evaluated
        and evaluated > 0,
        "buckets": records,
    }


def _stratified_check(evaluation: dict[str, Any]) -> dict[str, Any]:
    layers = []
    narrowed = 0
    for layer in evaluation["layers"]:
        decomposition = layer["decomposition"]
        raw_gap = float(decomposition["gap_to_oracle_before"])
        reranked_gap = float(decomposition["gap_to_oracle_after"])
        is_narrowed = reranked_gap <= raw_gap + 1e-12
        narrowed += int(is_narrowed)
        layers.append(
            {
                "layer_id": layer["layer_id"],
                "raw_click_gap_to_oracle": raw_gap,
                "reranked_gap_to_oracle": reranked_gap,
                "gap_narrowed": is_narrowed,
                "raw_click_ndcg_at_5": layer["comparison"]["raw_click"][
                    "ndcg_at_5"
                ],
                "reranked_ndcg_at_5": layer["comparison"]["reranked"][
                    "ndcg_at_5"
                ],
                "oracle_ndcg_at_5": layer["comparison"]["oracle"]["ndcg_at_5"],
            }
        )
    overall = evaluation["overall"]["decomposition"]
    return {
        "layers_evaluated": len(layers),
        "layers_with_narrowed_gap": narrowed,
        "all_layers_narrowed": narrowed == len(layers) and bool(layers),
        "overall_improved": overall["total_gain_reranked_minus_raw_click"] > 0,
        "overall_total_gain": overall["total_gain_reranked_minus_raw_click"],
        "overall_relevance_signal_component": overall[
            "relevance_signal_component"
        ],
        "overall_position_bias_removal_component": overall[
            "position_bias_removal_component"
        ],
        "layers": layers,
    }


def _swap_check(
    dataset_dir: Path,
    documents_path: Path,
    buckets: list[Any],
    ground_truth: dict[str, Any],
) -> dict[str, Any]:
    probe_path = dataset_dir / "swap_probes.jsonl"
    if not probe_path.exists():
        return {
            "available": False,
            "passed": None,
            "reason": "swap_probes.jsonl is not present",
        }
    probes = prepare_dataset(probe_path, documents_path, probe_path)
    reference_base = float(
        ground_truth["bucket_truth"][0]["base_position_propensity"]
    )
    groups: dict[tuple[str, str], list[tuple[str, float, float, float, float]]] = defaultdict(list)
    for exposure in probes.exposures:
        if exposure.click_missing:
            continue
        weight = weight_for_exposure(exposure, buckets)
        if weight is None:
            continue
        side = str(exposure.raw_record.get("probe_side", ""))
        groups[(exposure.family_id, exposure.document_id)].append(
            (
                side,
                float(bool(exposure.clicked)),
                float(weight["weight"]),
                float(exposure.true_relevance or 0.0) / 3.0,
                float(exposure.position),
            )
        )

    raw_position_errors = []
    weighted_errors = []
    raw_divergences = []
    weighted_divergences = []
    details = []
    for (family_id, document_id), rows in sorted(groups.items()):
        sides: dict[str, dict[str, float]] = {}
        for side in ("top", "bottom"):
            side_rows = [row for row in rows if row[0] == side]
            if not side_rows:
                continue
            sides[side] = {
                "raw_click_rate": statistics.mean(row[1] for row in side_rows),
                "ips_weighted_estimate": statistics.mean(
                    row[1] * row[2] for row in side_rows
                ),
                "samples": float(len(side_rows)),
            }
        truth = rows[0][3]
        all_ips = statistics.mean(row[1] * row[2] for row in rows) / reference_base
        weighted_errors.append(abs(all_ips - truth))
        if "top" in sides and "bottom" in sides:
            raw_errors = [
                abs(sides["top"]["raw_click_rate"] - truth),
                abs(sides["bottom"]["raw_click_rate"] - truth),
            ]
            raw_position_errors.extend(raw_errors)
            raw_divergences.append(
                abs(
                    sides["top"]["raw_click_rate"]
                    - sides["bottom"]["raw_click_rate"]
                )
            )
            weighted_divergences.append(
                abs(
                    sides["top"]["ips_weighted_estimate"]
                    - sides["bottom"]["ips_weighted_estimate"]
                )
                / reference_base
            )
            details.append(
                {
                    "family_id": family_id,
                    "document_id": document_id,
                    "true_normalized_relevance": truth,
                    "top_raw_click_rate": sides["top"]["raw_click_rate"],
                    "bottom_raw_click_rate": sides["bottom"]["raw_click_rate"],
                    "top_ips_weighted_estimate": sides["top"][
                        "ips_weighted_estimate"
                    ],
                    "bottom_ips_weighted_estimate": sides["bottom"][
                        "ips_weighted_estimate"
                    ],
                    "combined_ips_estimate": all_ips,
                    "top_samples": int(sides["top"]["samples"]),
                    "bottom_samples": int(sides["bottom"]["samples"]),
                }
            )

    raw_mae = statistics.mean(raw_position_errors) if raw_position_errors else 0.0
    weighted_mae = statistics.mean(weighted_errors) if weighted_errors else 0.0
    raw_divergence = (
        statistics.mean(raw_divergences) if raw_divergences else 0.0
    )
    weighted_divergence = (
        statistics.mean(weighted_divergences) if weighted_divergences else 0.0
    )
    mae_improved = weighted_mae <= raw_mae
    divergence_improved = weighted_divergence <= raw_divergence
    return {
        "available": True,
        "documents_checked": len(weighted_errors),
        "controlled_documents_with_top_and_bottom": len(details),
        "raw_position_mae_to_truth": raw_mae,
        "weighted_mae_to_truth": weighted_mae,
        "raw_top_bottom_divergence": raw_divergence,
        "weighted_top_bottom_divergence": weighted_divergence,
        "mae_improved": mae_improved,
        "divergence_improved": divergence_improved,
        "passed": mae_improved and divergence_improved,
        "reference_base_propensity_for_scale": reference_base,
        "documents": details,
    }


def _reload_check(
    db_path: Path,
    out_dir: Path,
    run_id: str,
    reload_dir: Path,
) -> dict[str, Any]:
    export_run_artifacts(db_path, run_id, reload_dir)
    artifact_names = sorted(
        path.name
        for path in out_dir.iterdir()
        if path.is_file() and path.name != "verification.json"
    )
    mismatches = []
    for name in artifact_names:
        initial = _read_artifact(out_dir / name)
        reloaded = _read_artifact(reload_dir / name)
        if initial != reloaded:
            mismatches.append(name)

    families = json.loads((out_dir / "query_families.json").read_text(encoding="utf-8"))[
        "families"
    ]
    family_id = families[0]["family_id"] if families else None
    family_checks = []
    if family_id:
        inspected = inspect_family(db_path, run_id, family_id)
        initial_scores = [
            row
            for row in _read_artifact(out_dir / "relevance_scores.jsonl")
            if row["family_id"] == family_id
        ]
        initial_contributions = [
            row
            for row in _read_artifact(out_dir / "score_contributions.jsonl")
            if row["family_id"] == family_id
        ]
        initial_rerank = [
            row
            for row in _read_artifact(out_dir / "rerank_changes.jsonl")
            if row["family_id"] == family_id
        ]
        family_checks = [
            {
                "check": "family relevance score payloads",
                "equal": sorted(initial_scores, key=lambda row: row["document_id"])
                == sorted(
                    inspected["relevance_scores"],
                    key=lambda row: row["document_id"],
                ),
            },
            {
                "check": "family weighted contribution payloads",
                "equal": sorted(
                    initial_contributions,
                    key=lambda row: (row["document_id"], row["exposure_id"]),
                )
                == sorted(
                    inspected["score_contributions"],
                    key=lambda row: (row["document_id"], row["exposure_id"]),
                ),
            },
            {
                "check": "family rerank payloads",
                "equal": sorted(initial_rerank, key=lambda row: row["new_rank"])
                == sorted(
                    inspected["rerank_items"], key=lambda row: row["new_rank"]
                ),
            },
        ]
    return {
        "artifact_names_checked": artifact_names,
        "artifact_mismatches": mismatches,
        "all_artifacts_exact": not mismatches,
        "family_payload_checks": family_checks,
        "all_family_payloads_exact": all(
            row["equal"] for row in family_checks
        )
        and bool(family_checks),
        "passed": not mismatches
        and all(row["equal"] for row in family_checks)
        and bool(family_checks),
    }


def verify_dataset(
    dataset_dir: str | Path,
    db_path: str | Path,
    out_dir: str | Path,
    reload_dir: str | Path | None = None,
    seed: int | None = None,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    dataset_dir = Path(dataset_dir)
    db_path = Path(db_path)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    reload_dir = Path(reload_dir) if reload_dir else out_dir / "reloaded"

    ground_truth = json.loads(
        (dataset_dir / "ground_truth.json").read_text(encoding="utf-8")
    )
    run = run_workbench(
        dataset_dir / "sessions.jsonl",
        dataset_dir / "documents.jsonl",
        db_path,
        out_dir,
        random_exposures_path=dataset_dir / "random_exposures.jsonl",
        config=config,
        seed=seed if seed is not None else ground_truth.get("seed"),
    )
    dataset = run["datasets"]
    effective_config = run["summary"]["config"]
    buckets = estimate_propensities(
        dataset,
        bucket_edges=effective_config["bucket_edges"],
        confidence=effective_config["confidence"],
        min_samples=effective_config["min_bucket_samples"],
    )
    coverage = _coverage_check(ground_truth, run["propensity"])
    stratified = _stratified_check(run["evaluation"])
    swap = _swap_check(
        dataset_dir,
        dataset_dir / "documents.jsonl",
        buckets,
        ground_truth,
    )
    reload_check = _reload_check(
        db_path,
        out_dir,
        run["run_id"],
        reload_dir,
    )
    passed = bool(
        coverage["all_relative_ci_cover_truth"]
        and coverage["all_absolute_ci_cover_truth"]
        and stratified["all_layers_narrowed"]
        and swap.get("passed") is True
        and reload_check["passed"]
    )
    result = {
        "run_id": run["run_id"],
        "dataset_dir": str(dataset_dir),
        "database": str(db_path),
        "passed": passed,
        "checks": {
            "propensity_ci_coverage": coverage,
            "stratified_gap_narrowing": stratified,
            "same_document_swap_convergence": swap,
            "sqlite_reload_field_equality": reload_check,
        },
        "skipped_checks": [] if swap.get("available") else ["same_document_swap_convergence"],
    }
    write_json(out_dir / "verification.json", result)
    return result
