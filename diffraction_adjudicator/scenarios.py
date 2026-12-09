"""Acceptance scenarios and read-back helpers."""

from __future__ import annotations

import math
import shutil
from pathlib import Path
from typing import Any

from .audit import audit_run, audit_all_runs
from .config import (
    BATCH_REL_TOL,
    MAX_PEAK_RSS_BYTES,
    MAX_TIME_RATIO,
    MASTER_SEED,
    RELAXED_TIME_RATIO,
    SCORE_ABS_TOL,
    RunConfig,
)
from .corpus import generate_default_datasets, load_dataset, load_model_for_dataset
from .io_utils import (
    read_json,
    read_jsonl,
    stable_fingerprint,
    write_json,
)
from .metrics import (
    current_peak_rss_bytes,
    measure,
)
from .presets import (
    ALL_SPECS,
    DELIVERY_CONFIGS,
    EDGE_SPECS,
    MATRIX_CONFIGS,
)
from .runner import run_inference, run_sequential_baseline


def _config_dict(config: RunConfig) -> dict[str, Any]:
    return {
        "name": config.name,
        "microbatch_size": config.microbatch_size,
        "window_microbatches": config.window_microbatches,
        "delivery_seed": config.delivery_seed,
        "amp_enabled": config.amp_enabled,
        "cache_enabled": config.cache_enabled,
        "reduce_dtype": config.reduce_dtype,
    }


def _run_and_audit(
    dataset: dict[str, Any],
    model,
    config: RunConfig,
    run_dir: str | Path,
) -> dict[str, Any]:
    summary = run_inference(dataset, model, config, run_dir)
    auditing = audit_run(run_dir, dataset)
    return {
        "run_id": config.name,
        "dataset": dataset["name"],
        "run_dir": str(run_dir),
        "config": _config_dict(config),
        "summary": summary,
        "audit": auditing,
        "overall_pass": bool(summary["overall_pass"] and auditing["overall_pass"]),
    }


def _normalized_run_digest(run_dir: str | Path) -> str:
    sample_records = read_jsonl(Path(run_dir) / "sample_results.jsonl")
    batch_records = read_json(Path(run_dir) / "batch_summary.json")
    sample_payload = sorted(
        [
            {
                "sample_id": record["sample_id"],
                "batch_id": record["batch_id"],
                "candidate_intensities": {
                    candidate["reflection_id"]: candidate["amp_intensity"]
                    for candidate in record["candidate_reflections"]
                },
            }
            for record in sample_records
        ],
        key=lambda item: item["sample_id"],
    )
    batch_payload = sorted(
        [
            {
                "batch_id": record["batch_id"],
                "sample_count": record["processed_sample_count"],
                "valid_intensity_position_count": record[
                    "valid_intensity_position_count"
                ],
                "candidate_reflection_totals": record[
                    "candidate_reflection_totals"
                ],
                "total_candidate_intensity": record[
                    "total_candidate_intensity"
                ],
                "eligible_for_structure_calibration": record[
                    "eligible_for_structure_calibration"
                ],
            }
            for record in batch_records
        ],
        key=lambda item: item["batch_id"],
    )
    return stable_fingerprint(
        {"samples": sample_payload, "batches": batch_payload}
    )


def run_matrix_scenario(
    data_dir: str | Path,
    reports_dir: str | Path,
) -> dict[str, Any]:
    reports_dir = Path(reports_dir)
    rows: list[dict[str, Any]] = []
    order_digests: list[str] = []
    main_dataset = load_dataset(data_dir, "main")
    stress_dataset = load_dataset(data_dir, "stress")
    main_model, _ = load_model_for_dataset(main_dataset)
    stress_model, _ = load_model_for_dataset(stress_dataset)
    for dataset, model in (
        (main_dataset, main_model),
        (stress_dataset, stress_model),
    ):
        for config in MATRIX_CONFIGS:
            run_dir = reports_dir / "runs" / "matrix" / dataset["name"] / config.name
            result = _run_and_audit(dataset, model, config, run_dir)
            rows.append(result)
        for config in DELIVERY_CONFIGS:
            run_dir = reports_dir / "runs" / "delivery" / dataset["name"] / config.name
            result = _run_and_audit(dataset, model, config, run_dir)
            rows.append(result)
            if dataset["name"] == "main" and config.microbatch_size == 2:
                order_digests.append(_normalized_run_digest(run_dir))

    # Independent replay of one exact configuration for fieldwise stability.
    replay_config = RunConfig(
        name="matrix_replay",
        microbatch_size=2,
        window_microbatches=3,
        delivery_seed=MASTER_SEED + 1,
    )
    replay_digests = []
    replay_fingerprints = []
    replay_input_fingerprints = []
    for index in (1, 2):
        run_dir = reports_dir / "runs" / "replay" / f"round{index}"
        result = _run_and_audit(main_dataset, main_model, replay_config, run_dir)
        rows.append(result)
        replay_digests.append(_normalized_run_digest(run_dir))
        replay_fingerprints.append(result["summary"]["deterministic_fingerprint"])
        replay_input_fingerprints.append(result["summary"]["input_fingerprint"])

    changed_split_digests: list[str] = []
    for config in MATRIX_CONFIGS:
        run_dir = reports_dir / "runs" / "matrix" / "main" / config.name
        changed_split_digests.append(_normalized_run_digest(run_dir))

    split_membership = {
        f"B{B}_W{W}"
        for B in (1, 2, 4)
        for W in (1, 2, 4)
    }
    observed_membership = {
        f"B{config.microbatch_size}_W{config.window_microbatches}"
        for config in MATRIX_CONFIGS
    }
    replay_pass = (
        len(set(replay_digests)) == 1
        and len(set(replay_fingerprints)) == 1
        and len({
            stable_fingerprint(item)
            for item in replay_input_fingerprints
        }) == 1
        and all(
            result["overall_pass"]
            for result in rows
            if result["run_id"] == "matrix_replay"
        )
    )
    delivery_invariance = len(set(order_digests)) == 1
    split_invariance = len(set(changed_split_digests)) == 1
    all_run_pass = all(result["overall_pass"] for result in rows)
    result = {
        "scenario": "matrix",
        "all_pass": bool(
            all_run_pass
            and replay_pass
            and delivery_invariance
            and split_invariance
            and observed_membership == split_membership
        ),
        "run_count": len(rows),
        "matrix_coverage": sorted(observed_membership),
        "delivery_plan_count": len(DELIVERY_CONFIGS),
        "all_run_pass": bool(all_run_pass),
        "replay_pass": bool(replay_pass),
        "replay_normalized_digests": replay_digests,
        "replay_deterministic_fingerprints": replay_fingerprints,
        "replay_input_fingerprints": replay_input_fingerprints,
        "delivery_order_invariance": bool(delivery_invariance),
        "split_invariance": bool(split_invariance),
        "max_abs_deviation": max(
            [0.0] + [
                float(row["summary"]["scores"]["max_abs_deviation"])
                for row in rows
            ]
        ),
        "max_batch_relative_error": max(
            [0.0] + [
                float(row["summary"]["batches"]["max_relative_error"])
                for row in rows
            ]
        ),
        "runs": [
            {
                "run_id": row["run_id"],
                "dataset": row["dataset"],
                "config": row["config"],
                "overall_pass": row["overall_pass"],
                "max_abs_deviation": row["summary"]["scores"][
                    "max_abs_deviation"
                ],
                "max_batch_relative_error": row["summary"]["batches"][
                    "max_relative_error"
                ],
                "attribution": row["summary"]["attribution"],
                "cache": row["summary"]["cache"],
                "run_dir": row["run_dir"],
            }
            for row in rows
        ],
    }
    write_json(reports_dir / "scenarios" / "matrix.json", result)
    return result


def run_stress_scenario(
    data_dir: str | Path,
    reports_dir: str | Path,
) -> dict[str, Any]:
    reports_dir = Path(reports_dir)
    dataset = load_dataset(data_dir, "stress")
    model, _ = load_model_for_dataset(dataset)
    configs = (
        RunConfig("stress_B12_W2", 12, 2, MASTER_SEED + 1),
        RunConfig("stress_B7_W3", 7, 3, MASTER_SEED + 1),
        RunConfig("stress_B16_W1", 16, 1, MASTER_SEED + 1),
        RunConfig("stress_B2_W5", 2, 5, MASTER_SEED + 1),
    )
    rows = []
    digests = []
    for config in configs:
        run_dir = reports_dir / "runs" / "stress" / config.name
        row = _run_and_audit(dataset, model, config, run_dir)
        rows.append(row)
        digests.append(_normalized_run_digest(run_dir))
    short_sample_count = sum(
        1 for sample in dataset["samples"] if sample["valid_length"] <= 4
    )
    total_sample_count = len(dataset["samples"])
    short_fraction = short_sample_count / total_sample_count if total_sample_count else 0.0
    tail_fraction_by_run: dict[str, float] = {}
    for row in rows:
        windows = read_jsonl(Path(row["run_dir"]) / "window_summary.jsonl")
        window_sample_count = sum(int(item["sample_count"]) for item in windows)
        tail_sample_count = sum(int(item["tail_sample_count"]) for item in windows)
        tail_fraction_by_run[row["run_id"]] = (
            tail_sample_count / window_sample_count
            if window_sample_count else 0.0
        )
    tail_fraction = max([0.0] + list(tail_fraction_by_run.values()))
    # The explicit short/tail proportions are checked from source metadata and
    # from persisted window membership, not from any filtered sample subset.
    processed_counts = []
    for row in rows:
        sample_ledger = read_jsonl(Path(row["run_dir"]) / "sample_results.jsonl")
        processed_counts.append(len(sample_ledger))
        if len(sample_ledger) != total_sample_count:
            processed_counts.append(-1)
    all_run_pass = all(row["overall_pass"] for row in rows)
    result = {
        "scenario": "stress",
        "all_pass": bool(
            all_run_pass
            and short_fraction >= 0.95
            and tail_fraction >= 0.25
            and len(set(digests)) == 1
            and all(count == total_sample_count for count in processed_counts)
        ),
        "short_sample_count": short_sample_count,
        "total_sample_count": total_sample_count,
        "short_sample_fraction": short_fraction,
        "tail_sample_fraction_max": tail_fraction,
        "tail_sample_fraction_by_run": tail_fraction_by_run,
        "short_samples_dropped": any(
            count != total_sample_count for count in processed_counts
        ),
        "all_run_pass": bool(all_run_pass),
        "score_invariance": len(set(digests)) == 1,
        "run_count": len(rows),
        "runs": [
            {
                "run_id": row["run_id"],
                "run_dir": row["run_dir"],
                "overall_pass": row["overall_pass"],
                "max_abs_deviation": row["summary"]["scores"][
                    "max_abs_deviation"
                ],
                "max_batch_relative_error": row["summary"]["batches"][
                    "max_relative_error"
                ],
                "tail_sample_fraction": tail_fraction_by_run[row["run_id"]],
            }
            for row in rows
        ],
    }
    write_json(reports_dir / "scenarios" / "stress.json", result)
    return result


def run_edge_scenario(
    data_dir: str | Path,
    reports_dir: str | Path,
) -> dict[str, Any]:
    reports_dir = Path(reports_dir)
    rows = []
    for spec in EDGE_SPECS:
        dataset = load_dataset(data_dir, spec.name)
        model, _ = load_model_for_dataset(dataset)
        config = RunConfig(f"edge_{spec.name}", 4, 4, MASTER_SEED)
        run_dir = reports_dir / "runs" / "edge" / spec.name
        row = _run_and_audit(dataset, model, config, run_dir)
        summary = row["summary"]
        batch_records = read_json(run_dir / "batch_summary.json")
        nonempty_batches = [
            record for record in batch_records
            if record["truth_sample_count"] > 0
        ]
        empty_batches = [
            record for record in batch_records
            if record["truth_sample_count"] == 0
        ]
        no_nan = (
            summary["scores"]["nan_count"] == 0
            and summary["scores"]["inf_count"] == 0
        )
        nonempty_all_present = all(
            record["processed_sample_count"] == record["truth_sample_count"]
            for record in nonempty_batches
        )
        empty_all_explicit = all(
            record["status"] == "empty_batch"
            and record["processed_sample_count"] == 0
            for record in empty_batches
        )
        row.update(
            {
                "sample_count": len(dataset["samples"]),
                "batch_count": len(dataset["batches"]),
                "nonempty_batch_count": len(nonempty_batches),
                "empty_batch_count": len(empty_batches),
                "no_nan": no_nan,
                "nonempty_all_present": nonempty_all_present,
                "empty_all_explicit": empty_all_explicit,
                "edge_pass": bool(
                    row["overall_pass"]
                    and no_nan
                    and nonempty_all_present
                    and empty_all_explicit
                ),
            }
        )
        rows.append(row)

    high_fill = next(row for row in rows if row["dataset"] == "edge_short")
    more_batches = next(
        row for row in rows if row["dataset"] == "edge_more_batches"
    )
    empty_case = next(row for row in rows if row["dataset"] == "edge_empty")
    all_pass = all(row["edge_pass"] for row in rows)
    result = {
        "scenario": "edge",
        "all_pass": bool(
            all_pass
            and high_fill["nonempty_batch_count"] > 0
            and more_batches["batch_count"] > more_batches["sample_count"]
            and empty_case["empty_batch_count"] == empty_case["batch_count"]
        ),
        "case_count": len(rows),
        "cases": [
            {
                "dataset": row["dataset"],
                "sample_count": row["sample_count"],
                "batch_count": row["batch_count"],
                "nonempty_batch_count": row["nonempty_batch_count"],
                "empty_batch_count": row["empty_batch_count"],
                "no_nan": row["no_nan"],
                "nonempty_all_present": row["nonempty_all_present"],
                "empty_all_explicit": row["empty_all_explicit"],
                "edge_pass": row["edge_pass"],
                "run_dir": row["run_dir"],
            }
            for row in rows
        ],
    }
    write_json(reports_dir / "scenarios" / "edge.json", result)
    return result


def run_perf_scenario(
    data_dir: str | Path,
    reports_dir: str | Path,
) -> dict[str, Any]:
    reports_dir = Path(reports_dir)
    dataset = load_dataset(data_dir, "perf")
    model, _ = load_model_for_dataset(dataset)
    baseline = run_sequential_baseline(dataset, model)
    config = RunConfig("perf_B4_W4", 4, 4, MASTER_SEED)
    run_dir = reports_dir / "runs" / "perf"
    with measure() as total_resource:
        row = _run_and_audit(dataset, model, config, run_dir)
    elapsed = float(total_resource.elapsed_seconds)
    baseline_elapsed = float(baseline["elapsed_seconds"])
    time_ratio = elapsed / baseline_elapsed if baseline_elapsed > 0 else math.inf
    peak_rss = int(max(total_resource.peak_rss_bytes, current_peak_rss_bytes()))
    peak_mb = peak_rss / 1024**2
    truth_total = float(
        dataset["batch_truth"]["total_candidate_intensity"]
    )
    baseline_truth_relative_error = abs(
        float(baseline["total_candidate_intensity"]) - truth_total
    ) / max(abs(truth_total), 1.0)
    passed = bool(
        row["overall_pass"]
        and time_ratio <= MAX_TIME_RATIO
        and peak_rss <= MAX_PEAK_RSS_BYTES
        and baseline_truth_relative_error <= BATCH_REL_TOL
    )
    result = {
        "scenario": "perf",
        "all_pass": passed,
        "sample_count": len(dataset["samples"]),
        "batch_count": len(dataset["batches"]),
        "inference_elapsed_seconds": elapsed,
        "processing_elapsed_seconds": row["summary"][
            "processing_elapsed_seconds"
        ],
        "baseline_elapsed_seconds": baseline_elapsed,
        "time_ratio": time_ratio,
        "time_limit_ratio": MAX_TIME_RATIO,
        "relaxed_time_limit_ratio": RELAXED_TIME_RATIO,
        "peak_rss_bytes": peak_rss,
        "peak_rss_mb": peak_mb,
        "peak_rss_limit_mb": MAX_PEAK_RSS_BYTES / 1024**2,
        "baseline_sample_count": baseline["sample_count"],
        "baseline_truth_relative_error": baseline_truth_relative_error,
        "audit_pass": row["overall_pass"],
        "max_abs_deviation": row["summary"]["scores"]["max_abs_deviation"],
        "max_batch_relative_error": row["summary"]["batches"][
            "max_relative_error"
        ],
        "run_dir": str(run_dir),
    }
    write_json(reports_dir / "scenarios" / "perf.json", result)
    return result


def _readback_sample(run_dir: str | Path, sample_id: str) -> dict[str, Any]:
    run_dir = Path(run_dir)
    sample_records = read_jsonl(run_dir / "sample_results.jsonl")
    cache_events = read_jsonl(run_dir / "cache_events.jsonl")
    window_records = read_jsonl(run_dir / "window_summary.jsonl")
    batch_records = read_json(run_dir / "batch_summary.json")
    sample = next(
        (record for record in sample_records if record["sample_id"] == sample_id),
        None,
    )
    if sample is None:
        return {"found": False, "sample_id": sample_id}
    window = next(
        (
            record for record in window_records
            if record["window_id"] == sample["window_id"]
        ),
        None,
    )
    batch = next(
        (
            record for record in batch_records
            if record["batch_id"] == sample["batch_id"]
        ),
        None,
    )
    events = [
        event for event in cache_events
        if event.get("sample_id") == sample_id
        and event.get("window_id") == sample["window_id"]
    ]
    return {
        "found": True,
        "sample": sample,
        "cache_reuse_and_drop_events": events,
        "window": window,
        "batch_summary": batch,
    }


def _readback_batch(run_dir: str | Path, batch_id: str) -> dict[str, Any]:
    run_dir = Path(run_dir)
    sample_records = read_jsonl(run_dir / "sample_results.jsonl")
    batch_records = read_json(run_dir / "batch_summary.json")
    batch = next(
        (record for record in batch_records if record["batch_id"] == batch_id),
        None,
    )
    if batch is None:
        return {"found": False, "batch_id": batch_id}
    samples = [
        {
            "sample_id": record["sample_id"],
            "microbatch_id": record["microbatch_id"],
            "window_id": record["window_id"],
            "valid_length": record["valid_length"],
            "max_abs_deviation": record["max_abs_deviation"],
        }
        for record in sample_records
        if record["batch_id"] == batch_id
    ]
    return {"found": True, "batch": batch, "samples": samples}


def run_all_scenarios(
    data_dir: str | Path,
    reports_dir: str | Path,
    *,
    regenerate: bool = False,
) -> dict[str, Any]:
    data_dir = Path(data_dir)
    reports_dir = Path(reports_dir)
    reports_dir.mkdir(parents=True, exist_ok=True)
    if (reports_dir / "runs").exists():
        shutil.rmtree(reports_dir / "runs")
    if (reports_dir / "scenarios").exists():
        shutil.rmtree(reports_dir / "scenarios")
    generation_path = data_dir / "generation_manifest.json"
    if regenerate or not generation_path.exists():
        generation = generate_default_datasets(data_dir)
    else:
        generation = read_json(generation_path)
    scenarios = {}
    scenarios["matrix"] = run_matrix_scenario(data_dir, reports_dir)
    scenarios["stress"] = run_stress_scenario(data_dir, reports_dir)
    scenarios["edge"] = run_edge_scenario(data_dir, reports_dir)
    scenarios["perf"] = run_perf_scenario(data_dir, reports_dir)
    datasets = {
        name: load_dataset(data_dir, name) for name in (
            [spec.name for spec in ALL_SPECS]
        )
    }
    independent_audits = audit_all_runs(reports_dir, datasets)
    ledger_index = {
        "runs": [
            {
                "run_dir": str(Path(item["run_dir"]).relative_to(reports_dir)),
                "dataset": item["dataset"],
                "run_id": item["run_id"],
                "overall_pass": item["overall_pass"],
                "files": {
                    "samples": "sample_results.jsonl",
                    "deviations": "sample_deviations.csv",
                    "cache": "cache_events.jsonl",
                    "windows": "window_summary.jsonl",
                    "batches": "batch_summary.json",
                    "delivery": "delivery_resolution.jsonl",
                },
            }
            for item in independent_audits
        ]
    }
    write_json(reports_dir / "ledger_index.json", ledger_index)
    scenario_pass = all(
        bool(scenario.get("all_pass")) for scenario in scenarios.values()
    )
    audit_pass = all(item["overall_pass"] for item in independent_audits)
    overall = bool(scenario_pass and audit_pass)
    def audit_check_passes(check_id: str) -> bool:
        values = []
        for audit in independent_audits:
            matching = [
                check for check in audit["checks"]
                if check["check_id"] == check_id
            ]
            values.append(bool(matching and matching[0]["passed"]))
        return all(values)

    acceptance = {
        "overall_pass": overall,
        "component": "diffraction-adjudicator",
        "master_seed": MASTER_SEED,
        "summary": {
            "scenario_count": len(scenarios),
            "run_count": len(independent_audits),
            "all_scenarios_pass": scenario_pass,
            "independent_audit_pass": audit_pass,
        },
        "checks": {
            "one_time_attribution_and_batch_ownership": audit_check_passes(
                "one_time_attribution"
            ),
            "microbatch_window_assignment": audit_check_passes(
                "microbatch_window_assignment"
            ),
            "amp_reference_equivalence": audit_check_passes(
                "amp_reference_equivalence"
            ),
            "cache_window_lifecycle": audit_check_passes(
                "cache_window_lifecycle"
            ),
            "batch_aggregation": audit_check_passes("batch_aggregation"),
            "stress_short_and_tail_retained": scenarios["stress"]["all_pass"],
            "edge_cases_complete_without_nan": scenarios["edge"]["all_pass"],
            "resource_budget": scenarios["perf"]["all_pass"],
            "repeatability_and_split_invariance": bool(
                scenarios["matrix"]["replay_pass"]
                and scenarios["matrix"]["delivery_order_invariance"]
                and scenarios["matrix"]["split_invariance"]
            ),
        },
        "scenarios": {
            name: {
                "all_pass": scenario.get("all_pass"),
                "path": str(reports_dir / "scenarios" / f"{name}.json"),
            }
            for name, scenario in scenarios.items()
        },
        "independent_audits": independent_audits,
        "generation": generation,
        "criteria": {
            "score_abs_tolerance": SCORE_ABS_TOL,
            "batch_relative_tolerance": BATCH_REL_TOL,
            "time_ratio_limit": MAX_TIME_RATIO,
            "relaxed_time_ratio_limit": RELAXED_TIME_RATIO,
            "peak_rss_limit_bytes": MAX_PEAK_RSS_BYTES,
        },
    }
    write_json(reports_dir / "acceptance_summary.json", acceptance)
    _write_acceptance_markdown(reports_dir / "ACCEPTANCE_REPORT.md", acceptance, scenarios)
    return acceptance


def _write_acceptance_markdown(
    path: Path,
    acceptance: dict[str, Any],
    scenarios: dict[str, Any],
) -> None:
    lines = [
        "# 衍射候选反射强度放大核验",
        "",
        f"- Overall: **{'PASS' if acceptance['overall_pass'] else 'FAIL'}**",
        f"- Runs audited: {acceptance['summary']['run_count']}",
        f"- Master seed: `{acceptance['master_seed']}`",
        "",
        "## Checks",
        "",
    ]
    for name, passed in acceptance["checks"].items():
        lines.append(f"- {'PASS' if passed else 'FAIL'} `{name}`")
    lines.extend(["", "## Scenarios", ""])
    for name, scenario in scenarios.items():
        lines.append(
            f"- {'PASS' if scenario.get('all_pass') else 'FAIL'} `{name}`"
        )
    lines.extend(
        [
            "",
            "## Resource",
            "",
            f"- Time ratio: {scenarios['perf']['time_ratio']:.3f} "
            f"(limit {MAX_TIME_RATIO})",
            f"- Peak RSS: {scenarios['perf']['peak_rss_mb']:.1f} MiB "
            f"(limit {MAX_PEAK_RSS_BYTES / 1024**2:.0f} MiB)",
            "",
            "## Reproduce",
            "",
            "```bash",
            "python -m diffraction_adjudicator.cli all --regenerate",
            "```",
            "",
        ]
    )
    path.write_text("\n".join(lines), encoding="utf-8")
