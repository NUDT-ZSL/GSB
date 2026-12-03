"""Configuration snapshots and same-version rerun verification."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import numpy as np

from . import IMPLEMENTATION_VERSION
from .json_utils import canonical_json_bytes, read_json, rounded, sha256_json, write_json


SNAPSHOT_SCHEMA = "auditory-lab-snapshot-v1"


def _version_payload(snapshot: dict[str, Any]) -> dict[str, Any]:
    return {
        "implementation_version": IMPLEMENTATION_VERSION,
        "snapshot_schema": SNAPSHOT_SCHEMA,
        "experiment_id": snapshot["experiment_id"],
        "sample": {
            "sample_id": snapshot["sample"]["sample_id"],
            "sample_rate_hz": snapshot["sample"]["sample_rate_hz"],
            "sample_count": snapshot["sample"]["sample_count"],
            "sample_dtype": snapshot["sample"]["sample_dtype"],
            "fingerprint_sha256": snapshot["sample"]["fingerprint_sha256"],
            "events": snapshot["sample"]["events"],
        },
        "candidate": snapshot["candidate"],
        "model": snapshot["model"],
        "transform_metadata": snapshot["transform_metadata"],
        "critical_bands": snapshot["critical_bands"],
    }


def build_snapshot(result: dict[str, Any]) -> dict[str, Any]:
    mask = result["mask"]
    allocation = result["allocation"]
    snapshot: dict[str, Any] = {
        "snapshot_schema": SNAPSHOT_SCHEMA,
        "implementation_version": IMPLEMENTATION_VERSION,
        "experiment_id": result["experiment_id"],
        "sample": {
            "sample_id": result["sample"]["sample_id"],
            "path": result["sample"]["path"],
            "sample_rate_hz": result["sample"]["sample_rate_hz"],
            "sample_count": result["sample"]["sample_count"],
            "sample_dtype": result["sample"]["sample_dtype"],
            "fingerprint_sha256": result["sample"]["fingerprint_sha256"],
            "events": result["events"],
        },
        "candidate": copy.deepcopy(result["candidate"]),
        "model": copy.deepcopy(result["model"]),
        "transform_metadata": copy.deepcopy(result["transform_metadata"]),
        "critical_bands": [band.as_dict() for band in result["bands"]],
        "frame_count": int(result["real"].shape[0]),
        "frame_length": int(result["real"].shape[1]),
        "frame_start_sample": result["frame_start_sample"].copy(),
        "valid_samples": result["valid_samples"].copy(),
        "thresholds": {
            "total_threshold_db_spl": np.round(
                mask["total_threshold_db_spl"], 10
            ),
            "absolute_threshold_db_spl": np.round(
                mask["absolute_threshold_db_spl"], 10
            ),
            "simultaneous_mask_db_spl": np.round(
                mask["simultaneous_mask_db_spl"], 10
            ),
            "temporal_mask_db_spl": np.round(mask["temporal_mask_db_spl"], 10),
            "band_energy_db_spl": np.round(mask["band_energy_db_spl"], 10),
        },
        "allocation": {
            "bits": allocation.bits.copy(),
            "component_bits": allocation.component_bits.copy(),
            "desired_bits": allocation.desired_bits.copy(),
            "quant_step": np.round(allocation.quant_step, 12),
            "noise_db_spl": np.round(allocation.noise_db_spl, 10),
            "degraded": allocation.degraded.copy(),
            "forced_step_increase": allocation.forced_step_increase.copy(),
            "discarded": allocation.discarded.copy(),
            "frame_bit_budget": int(allocation.frame_bit_budget),
            "frame_bits_total": allocation.frame_bits_total.copy(),
        },
        "distortion_summary": {
            "audible_distortion_ratio": rounded(
                result["distortion"]["audible_distortion_ratio"], 12
            ),
            "perceptual_distortion_score": rounded(
                result["distortion"]["perceptual_distortion_score"], 12
            ),
            "audible_band_count": int(result["distortion"]["audible_band_count"]),
            "worst_frame": int(result["distortion"]["worst_frame"]),
            "worst_band": int(result["distortion"]["worst_band"]),
            "worst_excess_db": rounded(
                result["distortion"]["worst_excess_db"], 12
            ),
        },
        "validation_checks": copy.deepcopy(result["checks"]),
        "reference_summary": {
            "tolerance_db": result["reference_comparison"]["tolerance_db"],
            "max_abs_error_db": result["reference_comparison"]["max_abs_error_db"],
            "frames_exceeding_tolerance_count": result["reference_comparison"][
                "frames_exceeding_tolerance_count"
            ],
            "threshold_mismatch_band_count": result["reference_comparison"][
                "threshold_mismatch_band_count"
            ],
            "passed": result["reference_comparison"]["passed"],
        },
        "roundtrip": copy.deepcopy(result["roundtrip"]),
    }
    snapshot["version_hash"] = sha256_json(_version_payload(snapshot))
    return snapshot


def _flatten_differences(
    expected: Any,
    actual: Any,
    path: str = "",
    tolerance: float = 1e-10,
) -> list[dict[str, Any]]:
    if isinstance(expected, np.ndarray):
        expected = expected.tolist()
    if isinstance(actual, np.ndarray):
        actual = actual.tolist()
    differences: list[dict[str, Any]] = []
    if isinstance(expected, dict) and isinstance(actual, dict):
        all_keys = sorted(set(expected) | set(actual))
        for key in all_keys:
            if key not in expected or key not in actual:
                differences.append(
                    {
                        "path": f"{path}.{key}" if path else key,
                        "reason": "missing_or_extra_field",
                    }
                )
                continue
            differences.extend(
                _flatten_differences(
                    expected[key],
                    actual[key],
                    f"{path}.{key}" if path else key,
                    tolerance,
                )
            )
        return differences
    if isinstance(expected, list) and isinstance(actual, list):
        if len(expected) != len(actual):
            differences.append(
                {
                    "path": path,
                    "reason": "length_mismatch",
                    "expected": len(expected),
                    "actual": len(actual),
                }
            )
            return differences
        for index, (expected_item, actual_item) in enumerate(
            zip(expected, actual, strict=True)
        ):
            differences.extend(
                _flatten_differences(
                    expected_item,
                    actual_item,
                    f"{path}[{index}]",
                    tolerance,
                )
            )
        return differences
    if isinstance(expected, (int, float, bool)) and isinstance(
        actual, (int, float, bool)
    ):
        if isinstance(expected, bool) or isinstance(actual, bool):
            if expected != actual:
                differences.append(
                    {"path": path, "expected": expected, "actual": actual}
                )
        elif isinstance(expected, int) and isinstance(actual, int):
            if expected != actual:
                differences.append(
                    {"path": path, "expected": expected, "actual": actual}
                )
        elif not np.isfinite(float(expected)) or not np.isfinite(float(actual)):
            if expected != actual:
                differences.append(
                    {"path": path, "expected": expected, "actual": actual}
                )
        elif abs(float(expected) - float(actual)) > tolerance:
            differences.append(
                {
                    "path": path,
                    "expected": expected,
                    "actual": actual,
                    "absolute_error": abs(float(expected) - float(actual)),
                }
            )
        return differences
    if expected != actual:
        differences.append({"path": path, "expected": expected, "actual": actual})
    return differences


def _snapshot_arrays(snapshot: dict[str, Any]) -> dict[str, Any]:
    return {
        "thresholds": snapshot["thresholds"],
        "allocation": snapshot["allocation"],
        "distortion_summary": snapshot["distortion_summary"],
        "validation_checks": snapshot["validation_checks"],
    }


def verify_snapshot(
    snapshot_path: Path,
    sample_path: Path | None,
    root: Path,
    current_experiment: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Re-run a saved snapshot, refusing version-mismatched conclusions."""

    snapshot = read_json(snapshot_path)
    if snapshot.get("snapshot_schema") != SNAPSHOT_SCHEMA:
        return {
            "status": "rejected",
            "reason": "unsupported_snapshot_schema",
            "snapshot_path": str(snapshot_path),
            "passed": False,
        }
    computed_hash = sha256_json(_version_payload(snapshot))
    if snapshot.get("version_hash") != computed_hash:
        return {
            "status": "rejected",
            "reason": "version_mismatch",
            "detail": (
                "configuration, model parameters, implementation version, or "
                "critical-band definition changed relative to the saved snapshot"
            ),
            "stored_version_hash": snapshot.get("version_hash"),
            "computed_version_hash": computed_hash,
            "snapshot_path": str(snapshot_path),
            "passed": False,
        }
    if snapshot.get("implementation_version") != IMPLEMENTATION_VERSION:
        return {
            "status": "rejected",
            "reason": "implementation_version_mismatch",
            "stored": snapshot.get("implementation_version"),
            "current": IMPLEMENTATION_VERSION,
            "snapshot_path": str(snapshot_path),
            "passed": False,
        }

    if current_experiment is not None:
        mismatches: list[dict[str, Any]] = []
        if current_experiment.get("experiment_id") != snapshot.get("experiment_id"):
            mismatches.append(
                {
                    "field": "experiment_id",
                    "snapshot": snapshot.get("experiment_id"),
                    "current": current_experiment.get("experiment_id"),
                }
            )
        current_candidate = next(
            (
                item
                for item in current_experiment.get("candidates", [])
                if item.get("id") == snapshot["candidate"]["id"]
            ),
            None,
        )
        if current_candidate is None:
            mismatches.append(
                {
                    "field": "candidate",
                    "snapshot": snapshot["candidate"],
                    "current": None,
                    "reason": "candidate_missing",
                }
            )
        else:
            for field in ("transform", "frame_length", "target_bitrate_bps"):
                if current_candidate.get(field) != snapshot["candidate"].get(field):
                    mismatches.append(
                        {
                            "field": f"candidate.{field}",
                            "snapshot": snapshot["candidate"].get(field),
                            "current": current_candidate.get(field),
                        }
                    )
        if canonical_json_bytes(current_experiment.get("model")) != canonical_json_bytes(
            snapshot["model"]
        ):
            mismatches.append(
                {
                    "field": "model",
                    "snapshot_hash": sha256_json(snapshot["model"]),
                    "current_hash": sha256_json(current_experiment.get("model")),
                }
            )
        if current_experiment.get("sample_id") != snapshot["sample"]["sample_id"]:
            mismatches.append(
                {
                    "field": "sample_id",
                    "snapshot": snapshot["sample"]["sample_id"],
                    "current": current_experiment.get("sample_id"),
                }
            )
        if int(current_experiment.get("sample_rate_hz", -1)) != int(
            snapshot["sample"]["sample_rate_hz"]
        ):
            mismatches.append(
                {
                    "field": "sample_rate_hz",
                    "snapshot": snapshot["sample"]["sample_rate_hz"],
                    "current": current_experiment.get("sample_rate_hz"),
                }
            )
        if current_experiment.get("events") != snapshot["sample"]["events"]:
            mismatches.append(
                {
                    "field": "events",
                    "snapshot_hash": sha256_json(snapshot["sample"]["events"]),
                    "current_hash": sha256_json(current_experiment.get("events")),
                }
            )
        if mismatches:
            return {
                "status": "rejected",
                "reason": "current_experiment_version_mismatch",
                "mismatches": mismatches,
                "snapshot_path": str(snapshot_path),
                "passed": False,
            }

    from . import analysis
    from .data import ensure_sample_file
    from .masking import MaskingModelConfig

    candidate = snapshot["candidate"]
    sample_info = snapshot["sample"]
    selected_sample_path = sample_path
    if selected_sample_path is None:
        stored_path = Path(sample_info["path"])
        selected_sample_path = stored_path if stored_path.is_absolute() else root / stored_path
    sample_experiment = {
        "sample_file": str(selected_sample_path),
        "sample_id": sample_info["sample_id"],
        "sample_rate_hz": sample_info["sample_rate_hz"],
        "duration_seconds": sample_info["sample_count"]
        / float(sample_info["sample_rate_hz"]),
        "events": sample_info["events"],
        "model": snapshot["model"],
        "candidates": [candidate],
        "experiment_id": snapshot["experiment_id"],
    }
    samples, sample_metadata = ensure_sample_file(sample_experiment, root=Path("/"))
    if sample_metadata["fingerprint_sha256"] != sample_info["fingerprint_sha256"]:
        return {
            "status": "rejected",
            "reason": "sample_fingerprint_mismatch",
            "stored": sample_info["fingerprint_sha256"],
            "current": sample_metadata["fingerprint_sha256"],
            "snapshot_path": str(snapshot_path),
            "passed": False,
        }

    model = MaskingModelConfig.from_dict(snapshot["model"])
    rerun = analysis.run_candidate(
        sample_experiment,
        candidate,
        samples,
        sample_metadata,
        model,
    )
    rerun_snapshot = build_snapshot(rerun)
    differences = _flatten_differences(
        _snapshot_arrays(snapshot),
        _snapshot_arrays(rerun_snapshot),
        tolerance=1e-10,
    )
    verification = {
        "status": "verified_same_version" if not differences else "failed_rerun_mismatch",
        "reason": None if not differences else "item_by_item_mismatch",
        "snapshot_path": str(snapshot_path),
        "version_hash": computed_hash,
        "thresholds_match": not any(
            item["path"].startswith("thresholds") for item in differences
        ),
        "allocation_match": not any(
            item["path"].startswith("allocation") for item in differences
        ),
        "difference_count": len(differences),
        "differences": differences[:200],
        "differences_truncated": len(differences) > 200,
        "passed": not differences,
        "bit_budget_respected": bool(
            np.all(rerun["allocation"].frame_bits_total <= rerun["allocation"].frame_bit_budget)
        ),
    }
    return verification

