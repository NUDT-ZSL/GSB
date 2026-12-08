from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np

from .audit import _jsonable, write_audit
from .benchmark import run_fallback_time_drill, run_memory_benchmark, run_time_benchmark
from .config import RunConfig
from .generator import PartSample, make_dataset
from .inference import (
    InferenceResult,
    compare_results,
    run_inference,
    run_padding_sweep,
)
from .model import make_model
from .reference import ReferenceScorer
from .weights import build_weights


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(_jsonable(payload), handle, ensure_ascii=False, indent=2)


def _write_padding_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "serial",
        "micro_batch_size",
        "order",
        "shuffle_seed",
        "n_valid_tiles",
        "pad_tiles",
        "batch_length",
        "score",
        "reference_score",
        "valid_score_abs_diff",
        "mask_correct",
        "mask_total",
        "mask_accuracy",
        "pad_positions_marked",
        "pad_positions_excluded",
        "pad_fill",
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _audit(
    result: InferenceResult,
    audit_root: str | Path,
    samples: list[PartSample],
    *,
    label: str,
    extra: dict | None = None,
) -> dict:
    payload = {"label": label}
    if extra:
        payload.update(extra)
    return write_audit(result, audit_root, samples=samples, extra=payload)


def _expected_keys(samples: list[PartSample]) -> set[str]:
    return {f"{sample.serial}#{sample.occurrence}" for sample in samples}


def run_acceptance(
    *,
    report_root: str | Path = "reports",
    audit_root: str | Path = "audit/acceptance",
    n_parts: int = 128,
    performance_parts: int = 1024,
    time_rounds: int = 7,
    memory_rounds: int = 3,
) -> dict:
    report_root = Path(report_root)
    audit_root = Path(audit_root)
    base = RunConfig(n_parts=n_parts, micro_batch_size=16)
    weights = build_weights(base.weight_seed)
    samples = make_dataset(base)
    tolerance = base.tolerance

    runs: dict[str, InferenceResult] = {}
    audits: dict[str, dict] = {}

    # 1. Micro-batch slicing against the independent NumPy reference.
    micro_batch_checks = []
    for micro_batch in (1, 4, 16):
        cfg = RunConfig(**{**base.to_dict(), "micro_batch_size": micro_batch, "order": "original"})
        result = run_inference(samples, cfg, weights=weights, compare_reference=True)
        runs[f"mb{micro_batch}"] = result
        audits[f"mb{micro_batch}"] = _audit(
            result, audit_root, samples, label=f"micro_batch={micro_batch},order=original"
        )
        micro_batch_checks.append(
            {
                "micro_batch_size": micro_batch,
                "max_abs_diff": result.summary["max_abs_diff"],
                "n_over_tolerance": result.summary["n_over_tolerance"],
                "within_tolerance": result.summary["n_over_tolerance"] == 0
                and result.summary["max_abs_diff"] <= tolerance,
                "pad_mask_accuracy": result.summary["pad_mask_accuracy"],
                "audit": audits[f"mb{micro_batch}"],
            }
        )

    pairwise_checks = []
    for left, right in ((1, 4), (1, 16), (4, 16)):
        comparison = compare_results(runs[f"mb{left}"], runs[f"mb{right}"], tolerance)
        pairwise_checks.append(
            {"left_micro_batch": left, "right_micro_batch": right, **comparison}
        )

    # 2. Same samples, shuffled arrangement.
    shuffle_checks = []
    for shuffle_seed in (2026, 7777):
        cfg = RunConfig(
            **{
                **base.to_dict(),
                "micro_batch_size": 16,
                "order": "shuffle",
                "shuffle_seed": shuffle_seed,
            }
        )
        result = run_inference(samples, cfg, weights=weights, compare_reference=True)
        key = f"shuffle{shuffle_seed}"
        runs[key] = result
        audits[key] = _audit(
            result,
            audit_root,
            samples,
            label=f"micro_batch=16,order=shuffle,shuffle_seed={shuffle_seed}",
        )
        comparison = compare_results(runs["mb16"], result, tolerance)
        over_fraction = comparison["over_tolerance_fraction"]
        shuffle_checks.append(
            {
                "shuffle_seed": shuffle_seed,
                **comparison,
                "over_tolerance_fraction": over_fraction,
                "fraction_limit": 0.001,
                "fraction_pass": over_fraction <= 0.001,
                "reference_max_abs_diff": result.summary["max_abs_diff"],
                "audit": audits[key],
            }
        )

    # 3. Padding sweep: mask correctness and valid-score stability in the same
    #    comparison rows, with extreme values in padded positions.
    padding_cfg = RunConfig(
        **{
            **base.to_dict(),
            "micro_batch_size": 16,
            "order": "shuffle",
            "shuffle_seed": 2026,
            "pad_fill": "extreme",
        }
    )
    ref = ReferenceScorer(weights)
    ordered = sorted(samples, key=lambda sample: (sample.n_tiles, sample.serial))
    pick_indices = sorted({0, len(ordered) // 3, (2 * len(ordered)) // 3, len(ordered) - 1})
    padding_sweeps = []
    padding_rows: list[dict] = []
    for idx in pick_indices:
        sample = ordered[idx]
        sweep = run_padding_sweep(
            sample,
            padding_cfg,
            model=make_model(weights),
            reference=ref,
            pad_lengths=range(0, base.max_tiles - sample.n_tiles + 1),
        )
        padding_sweeps.append({key: value for key, value in sweep.items() if key != "rows"})
        padding_rows.extend(sweep["rows"])

    mask_correct = sum(row["mask_correct"] for row in padding_rows)
    mask_total = sum(row["mask_total"] for row in padding_rows)
    padding_mask_accuracy = mask_correct / mask_total if mask_total else 1.0
    padding_max_valid_diff = max(row["valid_score_abs_diff"] for row in padding_rows)
    padding_marks_ok = all(
        row["pad_positions_marked"] and row["pad_positions_excluded"] for row in padding_rows
    )
    padding_sweep_check = {
        "micro_batch_size": padding_cfg.micro_batch_size,
        "order": padding_cfg.order,
        "shuffle_seed": padding_cfg.shuffle_seed,
        "pad_fill": padding_cfg.pad_fill,
        "n_samples": len(padding_sweeps),
        "n_pad_length_cases": len(padding_rows),
        "pad_lengths_covered": sorted({row["pad_tiles"] for row in padding_rows}),
        "max_batch_length": max(row["batch_length"] for row in padding_rows),
        "pad_mask_accuracy": padding_mask_accuracy,
        "pad_mask_accuracy_limit": 0.999,
        "pad_mask_pass": padding_mask_accuracy >= 0.999,
        "max_valid_score_abs_diff": padding_max_valid_diff,
        "valid_score_limit": tolerance,
        "valid_score_pass": padding_max_valid_diff <= tolerance,
        "all_pad_positions_marked_and_excluded": padding_marks_ok,
        "both_measured_together": padding_mask_accuracy >= 0.999 and padding_max_valid_diff <= tolerance,
        "sweeps": padding_sweeps,
    }
    _write_padding_csv(report_root / "padding_sweep.csv", padding_rows)

    padding_full = run_inference(samples, padding_cfg, weights=weights, compare_reference=True)
    runs["padding_extreme"] = padding_full
    audits["padding_extreme"] = _audit(
        padding_full, audit_root, samples, label="padding_fill=extreme,order=shuffle"
    )
    padding_full_check = {
        "max_valid_score_abs_diff": padding_full.summary["max_abs_diff"],
        "n_over_tolerance": padding_full.summary["n_over_tolerance"],
        "pad_mask_accuracy": padding_full.summary["pad_mask_accuracy"],
        "padding_tile_positions": padding_full.summary["padding_tile_positions"],
        "pad_positions_excluded": padding_full.summary["pad_positions_excluded"],
        "audit": audits["padding_extreme"],
    }

    # 4. Duplicate serials and extreme pixels.
    dup_cfg = RunConfig(
        **{
            **base.to_dict(),
            "n_parts": max(48, n_parts // 2),
            "scenario": "duplicate_extreme",
            "micro_batch_size": 16,
            "order": "shuffle",
            "shuffle_seed": 2026,
            "pad_fill": "extreme",
        }
    )
    dup_samples = make_dataset(dup_cfg)
    dup_result = run_inference(dup_samples, dup_cfg, weights=weights, compare_reference=True)
    runs["duplicate_extreme"] = dup_result
    audits["duplicate_extreme"] = _audit(
        dup_result, audit_root, dup_samples, label="scenario=duplicate_extreme"
    )
    expected_keys = _expected_keys(dup_samples)
    got_keys = {record.key() for record in dup_result.records}
    missing_keys = sorted(expected_keys - got_keys)
    extra_keys = sorted(got_keys - expected_keys)
    groups: dict[str, list] = {}
    for record in dup_result.records:
        groups.setdefault(record.serial, []).append(record)
    repeated = {serial: recs for serial, recs in groups.items() if len(recs) > 1}
    duplicate_spreads = []
    duplicate_fingerprints_ok = True
    for serial, recs in repeated.items():
        fingerprints = {rec.fingerprint for rec in recs}
        if len(fingerprints) != 1:
            duplicate_fingerprints_ok = False
        duplicate_spreads.append(max(rec.score for rec in recs) - min(rec.score for rec in recs))
    extreme_records = [
        rec for rec in dup_result.records
        if rec.extremes not in {"", "duplicate_copy"}
    ]
    duplicate_check = {
        "n_input_occurrences": len(dup_samples),
        "n_output_records": len(dup_result.records),
        "missing_keys": missing_keys,
        "extra_keys": extra_keys,
        "n_repeated_serials": len(repeated),
        "duplicate_fingerprints_ok": duplicate_fingerprints_ok,
        "duplicate_score_spread_max": max(duplicate_spreads) if duplicate_spreads else 0.0,
        "duplicate_consistency_limit": tolerance,
        "duplicate_consistency_pass": duplicate_fingerprints_ok
        and (not duplicate_spreads or max(duplicate_spreads) <= tolerance),
        "n_extreme_records": len(extreme_records),
        "extreme_scores_finite": all(np.isfinite(rec.score) for rec in extreme_records),
        "extreme_scores_within_tolerance": all(rec.within_tolerance for rec in extreme_records),
        "batch_errors": dup_result.summary["batch_errors"],
        "all_scores_finite": all(np.isfinite(rec.score) for rec in dup_result.records),
        "complete": not missing_keys and not extra_keys,
        "pass": (
            not missing_keys
            and not extra_keys
            and len(dup_result.records) == len(dup_samples)
            and duplicate_fingerprints_ok
            and (not duplicate_spreads or max(duplicate_spreads) <= tolerance)
            and len(extreme_records) > 0
            and all(np.isfinite(rec.score) for rec in dup_result.records)
            and dup_result.summary["n_over_tolerance"] == 0
            and not dup_result.summary["batch_errors"]
        ),
        "audit": audits["duplicate_extreme"],
    }

    # 5. Production fallback budget. The normal corrected runs should never
    #    fall back. A separate drill intentionally exercises the path.
    production_keys = list(runs)
    production_fallback_rounds = sum(
        1 for key in production_keys if runs[key].summary["fallback_round"]
    )
    production_rounds = len(production_keys)
    fallback_ratio = production_fallback_rounds / production_rounds if production_rounds else 0.0

    perf_cfg = RunConfig(
        **{
            **base.to_dict(),
            "n_parts": performance_parts,
            "micro_batch_size": 16,
            "order": "shuffle",
            "shuffle_seed": 2026,
        }
    )
    time_results = {}
    for micro_batch in (4, 16):
        cfg = RunConfig(**{**perf_cfg.to_dict(), "micro_batch_size": micro_batch})
        time_results[micro_batch] = run_time_benchmark(cfg, rounds=time_rounds, warmup=1)
    memory_results = {}
    for micro_batch in (4, 16):
        cfg = RunConfig(**{**perf_cfg.to_dict(), "micro_batch_size": micro_batch})
        memory_results[micro_batch] = run_memory_benchmark(cfg, rounds=memory_rounds)

    drill_cfg = RunConfig(
        **{
            **perf_cfg.to_dict(),
            "micro_batch_size": 16,
            "order": "shuffle",
        }
    )
    fallback_drill = run_fallback_time_drill(drill_cfg, rounds=time_rounds)
    drill_inference_cfg = RunConfig(
        **{
            **drill_cfg.to_dict(),
            "tolerance": fallback_drill["drill_tolerance"],
            "fallback": "surgical",
        }
    )
    drill_samples = make_dataset(drill_inference_cfg)
    drill_result = run_inference(
        drill_samples,
        drill_inference_cfg,
        weights=weights,
        compare_reference=True,
    )
    audits["fallback_drill"] = _audit(
        drill_result,
        audit_root,
        drill_samples,
        label="fallback_mechanism_drill",
        extra={"mechanism_drill": True, "drill_tolerance": fallback_drill["drill_tolerance"]},
    )
    fallback_drill["inference_round"] = drill_result.summary
    fallback_drill["inference_audit"] = audits["fallback_drill"]

    fallback_check = {
        "production_rounds": production_rounds,
        "production_fallback_rounds": production_fallback_rounds,
        "production_fallback_ratio": fallback_ratio,
        "all_rounds_including_drill": (production_rounds + 1),
        "all_rounds_fallback_ratio_including_drill": (
            (production_fallback_rounds + 1) / (production_rounds + 1)
            if production_rounds
            else 0.0
        ),
        "fallback_ratio_limit": 0.30,
        "production_fallback_budget_pass": fallback_ratio <= 0.30,
        "drill_triggered": drill_result.summary["fallback_round"],
        "drill_fallback_count": drill_result.summary["fallback_count"],
        "drill_alignment_max_abs_diff": drill_result.summary["max_abs_diff"],
        "drill_alignment_pass": drill_result.summary["max_abs_diff"] <= tolerance,
        "drill_time_pass": fallback_drill["time_pass"],
        "drill_performance_and_alignment_together": (
            fallback_drill["time_pass"]
            and fallback_drill["alignment_pass"]
            and drill_result.summary["max_abs_diff"] <= tolerance
        ),
        "drill": fallback_drill,
    }

    performance_check = {
        "n_parts": performance_parts,
        "time": {str(mb): result for mb, result in time_results.items()},
        "memory": {str(mb): result for mb, result in memory_results.items()},
        "time_pass": all(result["time_pass"] for result in time_results.values()),
        "alignment_pass": all(result["alignment_pass"] for result in time_results.values()),
        "memory_pass": all(result["memory_pass"] for result in memory_results.values()),
        "both_bounds_together": all(result["time_pass"] for result in time_results.values())
        and all(result["memory_pass"] for result in memory_results.values()),
    }

    overall = {
        "micro_batch_alignment": all(item["within_tolerance"] for item in micro_batch_checks)
        and all(item["within_tolerance"] for item in pairwise_checks),
        "shuffle_alignment": all(item["within_tolerance"] and item["fraction_pass"] for item in shuffle_checks),
        "padding": (
            padding_sweep_check["both_measured_together"]
            and padding_sweep_check["all_pad_positions_marked_and_excluded"]
            and padding_full_check["max_valid_score_abs_diff"] <= tolerance
            and padding_full_check["pad_mask_accuracy"] >= 0.999
            and padding_full_check["pad_positions_excluded"]
        ),
        "duplicate_extreme": duplicate_check["pass"],
        "fallback_policy": (
            fallback_check["production_fallback_budget_pass"]
            and fallback_check["drill_triggered"]
            and fallback_check["drill_performance_and_alignment_together"]
        ),
        "performance": performance_check["both_bounds_together"] and performance_check["alignment_pass"],
        "all_pass": False,
    }
    overall["all_pass"] = all(
        value for key, value in overall.items() if key != "all_pass"
    )

    report = {
        "schema_version": "aero-defect-acceptance/1.0",
        "config": base.to_dict(),
        "seeds": {
            "dataset_seed": base.seed,
            "weight_seed": base.weight_seed,
            "shuffle_seeds": [2026, 7777],
        },
        "tolerance": tolerance,
        "checks": {
            "micro_batch": micro_batch_checks,
            "micro_batch_pairwise": pairwise_checks,
            "shuffle": shuffle_checks,
            "padding_sweep": padding_sweep_check,
            "padding_full_batch": padding_full_check,
            "duplicate_extreme": duplicate_check,
            "fallback": fallback_check,
            "performance": performance_check,
        },
        "audits": audits,
        "overall": overall,
    }
    _write_json(report_root / "acceptance_report.json", report)
    _write_json(report_root / "diagnosis_report.json", run_diagnosis_safe(base))
    return report


def run_diagnosis_safe(base: RunConfig) -> dict:
    from .diagnostics import run_diagnosis

    diagnosis_cfg = RunConfig(**{**base.to_dict(), "n_parts": min(64, base.n_parts)})
    return run_diagnosis(diagnosis_cfg)

