"""Acceptance checks against the generator-embedded metric ground truth."""

import json
import os

import numpy as np

from .storage import iter_records, record_dir

SCALE_TOL = 0.05
PAIR_REL_TOL = 0.06
THICKNESS_TOL = 0.004
POINT_ABS_TOL = 0.05


def _load_json(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def verify_batch(data_dir, batch_id, store_dir, artwork_id=None):
    """Compare stored results with embedded truth; returns (ok, report_lines)."""
    lines = []
    all_ok = True
    for path, record in iter_records(store_dir, artwork_id, batch_id):
        photo_id = record["photo_id"]
        if record["status"] != "ok":
            lines.append(f"[FAIL] {photo_id}: status={record['status']} errors={record.get('errors')}")
            all_ok = False
            continue
        truth_dir = os.path.join(data_dir, record["artwork_id"], "truth", batch_id)
        truth = _load_json(os.path.join(truth_dir, f"{photo_id}.json"))
        z_true = np.load(os.path.join(truth_dir, truth["depth_file"]))
        rec_dir = record_dir(store_dir, record["artwork_id"], batch_id)
        rel_depth = np.load(os.path.join(rec_dir, record["arrays"]["reldepth"]))

        num = float(np.sum(rel_depth * z_true))
        den = float(np.sum(rel_depth * rel_depth))
        s_oracle = num / den
        s_est = record["scale"]["factor"]
        s_rel = abs(s_est - s_oracle) / s_oracle
        ok = s_rel <= SCALE_TOL
        all_ok &= ok
        lines.append(
            f"[{'OK' if ok else 'FAIL'}] {photo_id} scale={s_est:.6f} oracle={s_oracle:.6f} rel_err={s_rel:.4f} (tol {SCALE_TOL})"
        )

        truth_pairs = {p["pair_id"]: p["distance_m"] for p in truth["annotated_pairs"]}
        worst = 0.0
        pairs_ok = True
        for pair in record["pairs"]:
            if pair["status"] != "ok" or pair["pair_id"] not in truth_pairs:
                continue
            rel = abs(pair["distance_m"] - truth_pairs[pair["pair_id"]]) / truth_pairs[pair["pair_id"]]
            worst = max(worst, rel)
            pairs_ok &= rel <= PAIR_REL_TOL
        all_ok &= pairs_ok
        lines.append(
            f"[{'OK' if pairs_ok else 'FAIL'}] {photo_id} annotated pair worst rel_err={worst:.4f} (tol {PAIR_REL_TOL})"
        )

        truth_kp = truth["keypoints_3d"]
        worst_p = 0.0
        pts_ok = True
        for kp in record["keypoints"]:
            pid = kp["id"]
            if pid not in truth_kp:
                continue
            err = float(np.linalg.norm(np.array([kp["x"], kp["y"], kp["z"]]) - np.array(truth_kp[pid])))
            worst_p = max(worst_p, err)
            pts_ok &= err <= POINT_ABS_TOL
        all_ok &= pts_ok
        lines.append(
            f"[{'OK' if pts_ok else 'FAIL'}] {photo_id} keypoint worst abs_err={worst_p * 1000:.2f}mm (tol {POINT_ABS_TOL * 1000:.0f}mm)"
        )

        truth_regions = {r["region_id"]: r for r in truth["regions"]}
        regions_ok = True
        for region in record["regions"]:
            t = truth_regions[region["region_id"]]
            if region["exceeded"] != t["deformed"]:
                regions_ok = False
            if region["exceeded"]:
                thick_err = abs(region["mean_displacement_m"] - t["mean_displacement_m"])
                regions_ok &= thick_err <= THICKNESS_TOL
                lines.append(
                    f"       {photo_id} region {region['region_id']} kind={region['kind']} "
                    f"thickness={region['thickness_m'] * 1000:.2f}mm truth={t['mean_displacement_m'] * 1000:.2f}mm "
                    f"area={region['area_m2'] * 1e4:.1f}cm2"
                )
        all_ok &= regions_ok
        lines.append(f"[{'OK' if regions_ok else 'FAIL'}] {photo_id} region detection matches truth")

        holdout = record["holdout"]
        h_ok = bool(holdout["usable"]) == bool(record["usable_for_repair"]) and holdout["usable"]
        all_ok &= h_ok
        lines.append(
            f"[{'OK' if h_ok else 'FAIL'}] {photo_id} holdout bias={holdout.get('bias', 0):.4f} "
            f"rms={holdout.get('rms_rel_error', 0):.4f} usable_for_repair={record['usable_for_repair']}"
        )

    lines.append(f"ACCEPTANCE: {'PASS' if all_ok else 'FAIL'}")
    return all_ok, lines
