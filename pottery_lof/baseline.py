"""Per-group robust LOF baseline and ranked outlier candidates.

The robust center is the median LOF; the robust dispersion is the scaled
MAD (``1.4826 * median(|lof - median|)``) with a std fallback for groups
where the MAD collapses to zero.  A shard is a candidate when its robust
z-score clears the configured threshold *and* its LOF is above the floor.
Groups smaller than ``min_group_size`` are flagged sparse and receive no
candidate ranking (requirement 3).
"""

from __future__ import annotations
from typing import Any

import numpy as np

from .lof import GroupLofResult


def build_baselines(
    group_results: list[GroupLofResult],
    params: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    baseline_cfg = params.get("baseline", {})
    z_threshold = float(baseline_cfg.get("z_threshold", 2.5))
    lof_floor = float(baseline_cfg.get("lof_floor", 1.05))
    # LOF is a density ratio: ~1 means neighborhood-equivalent density.
    # The absolute significance floor guards against a collapsed MAD making
    # ordinary right-tail LOF values look "significant" in very tight groups.
    lof_absolute_threshold = float(baseline_cfg.get("lof_absolute_threshold", 1.5))
    lof_cut = max(lof_floor, lof_absolute_threshold)
    mad_factor = float(baseline_cfg.get("robust_scale_factor", 1.4826))
    min_group_size = int(params.get("min_group_size", 8))
    eps = float(params.get("distance", {}).get("eps", 1e-12))

    group_baselines: list[dict[str, Any]] = []
    candidate_entries: list[dict[str, Any]] = []

    for group_result in group_results:
        evidences = group_result.evidence
        group_size = len(group_result.positions)
        sparse = group_size < min_group_size
        lofs = np.array([ev["lof"] for ev in evidences], dtype=np.float64)

        if lofs.size:
            center = float(np.median(lofs))
            mad = float(np.median(np.abs(lofs - center)))
            dispersion = mad_factor * mad
            dispersion_method = "scaled_mad"
            if dispersion <= eps:
                std_value = float(np.std(lofs, ddof=0))
                if std_value > eps:
                    dispersion = std_value
                    dispersion_method = "std_fallback_mad_zero"
                else:
                    dispersion = 1.0
                    dispersion_method = "constant_fallback"
        else:
            center = None
            mad = 0.0
            dispersion = None
            dispersion_method = "no_scored_shards"

        for ev in evidences:
            if center is None or dispersion is None:
                ev["robust_z"] = None
                ev["is_candidate"] = False
                ev["candidate_rank"] = None
                ev["sparse_group"] = sparse
                continue
            robust_z = (ev["lof"] - center) / dispersion
            ev["robust_z"] = float(robust_z)
            ev["baseline_center"] = center
            ev["baseline_dispersion"] = dispersion
            ev["dispersion_method"] = dispersion_method
            ev["sparse_group"] = sparse
            is_candidate = (
                not sparse
                and robust_z >= z_threshold
                and ev["lof"] >= lof_cut
            )
            ev["is_candidate"] = bool(is_candidate)
            ev["candidate_rank"] = None
            if is_candidate:
                candidate_entries.append(
                    {
                        "shard_id": ev["shard_id"],
                        "line": ev["line"],
                        "group": ev["group"],
                        "vessel_label": ev["vessel_label"],
                        "group_size": ev["group_size"],
                        "k": ev["k"],
                        "lof": ev["lof"],
                        "robust_z": ev["robust_z"],
                        "baseline_center": center,
                        "baseline_dispersion": dispersion,
                        "nearest_distance": ev["nearest_distance"],
                        "classification": None,
                        "classification_basis": None,
                    }
                )

        group_candidates = [c for c in candidate_entries if c["group"] == group_result.group_key]
        group_candidates.sort(key=lambda c: (-c["robust_z"], -c["lof"], c["shard_id"]))
        for rank_in_group, candidate in enumerate(group_candidates, start=1):
            candidate["rank_in_group"] = rank_in_group

        group_baselines.append(
            {
                "group": group_result.group_key,
                "vessel_label": evidences[0]["vessel_label"] if evidences else None,
                "group_size": group_size,
                "n_scored": int(lofs.size),
                "k_requested": group_result.k_requested,
                "k_effective": group_result.k_effective,
                "estimable": not sparse,
                "sparse": sparse,
                "sparse_reason": (
                    f"组内样本量 {group_size} 低于可估计下限 min_group_size={min_group_size}"
                    if sparse
                    else None
                ),
                "robust_center_lof": center,
                "mad": float(mad) if lofs.size else None,
                "robust_dispersion": dispersion,
                "dispersion_method": dispersion_method,
                "z_threshold": z_threshold,
                "lof_floor": lof_floor,
                "lof_absolute_threshold": lof_absolute_threshold,
                "lof_cut": lof_cut,
                "candidate_count": len(group_candidates),
                "lof_min": float(np.min(lofs)) if lofs.size else None,
                "lof_max": float(np.max(lofs)) if lofs.size else None,
            }
        )

    candidate_entries.sort(key=lambda c: (-c["robust_z"], -c["lof"], c["shard_id"]))
    for global_rank, candidate in enumerate(candidate_entries, start=1):
        candidate["rank"] = global_rank
        evidence_ref = None
        for group_result in group_results:
            for ev in group_result.evidence:
                if ev["shard_id"] == candidate["shard_id"]:
                    ev["candidate_rank"] = global_rank
                    evidence_ref = ev
                    break
        if evidence_ref is not None:
            candidate["within_group_neighbors"] = evidence_ref["neighbors"]

    return group_baselines, candidate_entries
