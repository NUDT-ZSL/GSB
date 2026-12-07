"""Automated acceptance run: determinism, truth, and independent recomputation."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Mapping

from .generator import (
    compare_tree_bytes,
    generate_sample,
    load_config,
)
from .pipeline import analyze_sample, load_sample
from .jsonio import read_json, write_json


def _expected_pair_events(sample: Mapping[str, Any]) -> list[str]:
    meteor_ids = [str(meteor["id"]) for meteor in sample["truth"]["meteors"]]
    expected = []
    for meteor_id in meteor_ids:
        visible_in_all = True
        for station in sample["truth"]["stations"]:
            rendered = [
                observation
                for observation in station["observations"]
                if str(observation["meteor_id"]) == meteor_id
                and observation["rendered"]
            ]
            if not rendered:
                visible_in_all = False
                break
        if visible_in_all:
            expected.append(meteor_id)
    return expected


def _injected_missing_frames(sample: Mapping[str, Any], station_id: str) -> list[int]:
    station = sample["stations"][station_id]
    frame_count = int(sample["manifest"]["frame_sequence"]["count"])
    frames: set[int] = set()
    for start, stop in station.get("missing_frame_ranges", []):
        frames.update(range(max(0, int(start)), min(frame_count, int(stop))))
    return sorted(frames)


def run_acceptance(
    work_dir: str | Path,
    *,
    config_path: str | Path | None = None,
    seed: int | None = None,
    overwrite: bool = False,
    position_rms_limit_m: float = 50.0,
    position_max_limit_m: float = 120.0,
    direction_limit_deg: float = 0.5,
    independent_tolerance_m: float = 1.0,
) -> dict[str, Any]:
    work = Path(work_dir)
    if work.exists():
        if not overwrite:
            raise FileExistsError(f"acceptance work directory exists: {work}")
        shutil.rmtree(work)
    work.mkdir(parents=True, exist_ok=True)
    config = load_config(config_path, seed=seed)
    run_a = work / "samples" / "run_a"
    run_b = work / "samples" / "run_b"
    generate_sample(config, run_a)
    generate_sample(config, run_b)
    determinism = compare_tree_bytes(run_a, run_b)

    results_dir = work / "results"
    analysis = analyze_sample(
        run_a,
        results_dir,
        position_rms_limit_m=position_rms_limit_m,
        position_max_limit_m=position_max_limit_m,
        direction_limit_deg=direction_limit_deg,
        independent_tolerance_m=independent_tolerance_m,
    )
    sample = load_sample(run_a)
    expected_events = _expected_pair_events(sample)
    truth_validation = read_json(results_dir / "truth_validation.json")
    independent = read_json(results_dir / "independent_verification.json")
    candidates = read_json(results_dir / "candidates.json")
    pairs = read_json(results_dir / "pairings.json")["pairs"]

    paired_truth_events = [
        pair["truth_event_id"]
        for pair in pairs
        if pair.get("truth_event_id") is not None
    ]
    expected_pair_count_matched = bool(
        sorted(paired_truth_events) == sorted(expected_events)
        and len(pairs) == len(expected_events)
    )
    pair_truth_consistent = all(
        validation.get("available")
        and validation.get("pairing_truth_consistent")
        for validation in truth_validation["pair_validations"]
    ) if truth_validation["pair_validations"] else False
    truth_errors_within_limit = all(
        validation.get("trajectory_position_error_rms_m") is not None
        and validation["trajectory_position_error_rms_m"] <= position_rms_limit_m
        and validation.get("trajectory_position_error_max_m") is not None
        and validation["trajectory_position_error_max_m"] <= position_max_limit_m
        and validation.get("direction_error_deg") is not None
        and validation["direction_error_deg"] <= direction_limit_deg
        for validation in truth_validation["pair_validations"]
    ) if truth_validation["pair_validations"] else False
    no_low_quality_pairs = (
        truth_validation["summary"]["low_quality_pair_count"] == 0
    )
    timestamps_corrected = all(
        validation.get("timestamp", {}).get("correction_residual_ms", 1e9)
        <= validation.get("timestamp", {}).get("residual_limit_ms", 0.0)
        for validation in truth_validation["pair_validations"]
    ) if truth_validation["pair_validations"] else False

    missing_frame_checks = []
    pair_candidate_map = {
        station_id: {
            candidate["candidate_id"]: candidate
            for candidate in candidates["stations"][station_id]["candidates"]
        }
        for station_id in sample["station_ids"]
    }
    for pair in pairs:
        for station_id, field in (
            (sample["station_ids"][0], "station_A_candidate_id"),
            (sample["station_ids"][1], "station_B_candidate_id"),
        ):
            candidate = pair_candidate_map[station_id][pair[field]]
            expected_missing = [
                frame
                for frame in _injected_missing_frames(sample, station_id)
                if int(candidate["start_frame"]) <= frame <= int(candidate["end_frame"])
            ]
            actual_missing = [
                frame
                for frame in candidate["missing_frames"]
                if int(candidate["start_frame"]) <= frame <= int(candidate["end_frame"])
            ]
            missing_frame_checks.append(
                {
                    "pair_id": pair["pair_id"],
                    "station_id": station_id,
                    "expected_missing_frames": expected_missing,
                    "reconstructed_missing_frames": actual_missing,
                    "matched": expected_missing == actual_missing,
                }
            )
    missing_frames_reconstructed = all(
        check["matched"] for check in missing_frame_checks
    )
    deterministic_identical = bool(determinism["identical"])
    independent_passed = bool(independent["all_pairs_passed"])
    passed = all(
        (
            deterministic_identical,
            expected_pair_count_matched,
            pair_truth_consistent,
            truth_errors_within_limit,
            no_low_quality_pairs,
            timestamps_corrected,
            missing_frames_reconstructed,
            independent_passed,
        )
    )
    report = {
        "schema_version": "1.0",
        "sample_id": analysis["sample_id"],
        "seed": analysis["seed"],
        "checks": {
            "deterministic_rerun_identical": deterministic_identical,
            "expected_pair_count_matched": expected_pair_count_matched,
            "pair_truth_consistent": pair_truth_consistent,
            "truth_errors_within_limit": truth_errors_within_limit,
            "no_low_quality_pairs": no_low_quality_pairs,
            "timestamps_corrected": timestamps_corrected,
            "missing_frames_reconstructed": missing_frames_reconstructed,
            "independent_recompute_passed": independent_passed,
        },
        "passed": passed,
        "expected_pair_truth_events": expected_events,
        "paired_truth_events": paired_truth_events,
        "determinism": determinism,
        "missing_frame_checks": missing_frame_checks,
        "pair_count": len(pairs),
        "pair_validation_summary": truth_validation["summary"],
        "independent_verification": {
            "all_pairs_passed": independent["all_pairs_passed"],
            "pair_verifications": [
                {
                    key: verification.get(key)
                    for key in (
                        "pair_id",
                        "passed",
                        "points_checked",
                        "failed_point_count",
                        "max_difference_m",
                        "tolerance_m",
                    )
                }
                for verification in independent["pair_verifications"]
            ],
        },
        "thresholds": {
            "position_rms_limit_m": round(float(position_rms_limit_m), 6),
            "position_max_limit_m": round(float(position_max_limit_m), 6),
            "direction_limit_deg": round(float(direction_limit_deg), 9),
            "independent_tolerance_m": round(
                float(independent_tolerance_m), 9
            ),
        },
        "artifacts": {
            "generated_run_a": "samples/run_a",
            "generated_run_b": "samples/run_b",
            "analysis_results": "results",
            "report": "acceptance_report.json",
        },
    }
    write_json(work / "acceptance_report.json", report)
    return report
