"""Point-wise comparison of the kernel triangulation against the independent reference.

Instead of a single RMSE, each track discrepancy is attributed to matching bias,
pose bias, or triangulation numerical issues using diagnostic signatures.
"""

from __future__ import annotations

import numpy as np

from .geometry import reprojection_errors


def _reprojection_stats(coordinates: np.ndarray, observations: list, K: np.ndarray) -> dict:
    errors = reprojection_errors(coordinates, observations, K)
    return {
        "rms_px": float(np.sqrt(np.mean(errors**2))),
        "max_px": float(errors.max()),
        "per_view_px": [float(v) for v in errors],
    }


def attribute_differences(kernel_records: list, reference_entries: list, tracks: dict,
                          poses: dict, K: np.ndarray, thresholds: dict) -> list[dict]:
    reference_by_track = {entry["track_id"]: entry for entry in reference_entries}
    report = []
    for record in kernel_records:
        track_id = record.track_id
        ref = reference_by_track.get(track_id)
        frame_ids = record.frame_ids
        observations = [
            (fid, *poses[fid], tracks[track_id][fid])
            for fid in frame_ids if fid in poses
        ]
        entry = {
            "track_id": track_id,
            "frame_ids": frame_ids,
            "kernel_accepted": record.accepted,
            "kernel_reject_reasons": record.reject_reasons,
        }
        if ref is None or ref["coordinates_mm"] is None:
            entry["attribution"] = "triangulation_numerical_issue"
            entry["evidence"] = (
                f"reference solver failed: {ref['error'] if ref else 'missing track'}"
            )
            report.append(entry)
            continue

        ref_point = np.asarray(ref["coordinates_mm"], dtype=np.float64)
        kernel_point = record.coordinates_mm
        if np.any(np.isnan(kernel_point)):
            entry["attribution"] = "triangulation_numerical_issue"
            entry["evidence"] = "kernel DLT produced no finite point; " + "; ".join(record.reject_reasons)
            report.append(entry)
            continue

        discrepancy = float(np.linalg.norm(kernel_point - ref_point))
        kernel_stats = _reprojection_stats(kernel_point, observations, K)
        ref_stats = _reprojection_stats(ref_point, observations, K)
        ray_residual = ref["ray_residual_mm"]

        entry["coordinate_discrepancy_mm"] = discrepancy
        entry["kernel_reproj"] = kernel_stats
        entry["reference_reproj"] = ref_stats
        entry["reference_ray_residual_mm"] = ray_residual

        # Diagnostic signatures.
        reproj_gap = abs(kernel_stats["rms_px"] - ref_stats["rms_px"])
        if discrepancy <= thresholds["coordinate_mm"]:
            attribution = "agreement"
            evidence = f"discrepancy {discrepancy:.5f}mm within tolerance"
        elif (
            kernel_stats["max_px"] > thresholds["match_reproj_px"]
            and ref_stats["max_px"] > thresholds["match_reproj_px"]
            and reproj_gap < thresholds["reproj_gap_px"]
        ):
            attribution = "matching_bias"
            evidence = (
                "both solvers show large per-view reprojection on the same tracks; "
                "input correspondences are the shared error source"
            )
        elif ray_residual > thresholds["ray_residual_mm"] or reproj_gap >= thresholds["reproj_gap_px"]:
            attribution = "pose_bias"
            evidence = (
                f"inconsistent viewing geometry: reference ray residual {ray_residual:.5f}mm, "
                f"reprojection gap {reproj_gap:.3f}px indicate biased relative pose"
            )
        else:
            attribution = "triangulation_numerical_issue"
            evidence = (
                "low residuals with DLT/ray solver divergence; numerical conditioning issue"
            )
        entry["attribution"] = attribution
        entry["evidence"] = evidence
        report.append(entry)

    counts: dict[str, int] = {}
    for item in report:
        counts[item["attribution"]] = counts.get(item["attribution"], 0) + 1
    return report
