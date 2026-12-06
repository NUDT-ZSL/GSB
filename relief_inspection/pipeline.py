"""Inspection pipeline: load/validate, depth, scale, measure, regions, holdout."""

import json
import os

import numpy as np

from .common import E_INPUT, FORMAT_VERSION, InputError, to_native
from .depth import estimate_relative_depth
from .holdout import verify_holdout
from .measure import measure_keypoints, measure_pairs
from .regions import align_keypoints, analyze_regions
from .scale import solve_scale
from .storage import save_record


def _load_json(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _check(cond, reason):
    if not cond:
        raise InputError(reason)


def load_inputs(data_dir, artwork_id, batch_id, photo_id):
    """Load and validate all inputs for one photo; raises InputError (E_INPUT)."""
    art_dir = os.path.join(data_dir, artwork_id)
    batch_dir = os.path.join(art_dir, "batches", batch_id)
    meta_path = os.path.join(batch_dir, "meta", f"{photo_id}.json")
    _check(os.path.isfile(meta_path), f"missing photo meta {meta_path}")
    meta = _load_json(meta_path)

    _check(meta.get("photo_id") == photo_id, f"meta photo_id mismatch: {meta.get('photo_id')} != {photo_id}")
    _check(meta.get("artwork_id") == artwork_id, "meta artwork_id mismatch")
    _check(meta.get("batch_id") == batch_id, "meta batch_id mismatch")

    image_path = os.path.join(batch_dir, meta.get("image_file", ""))
    _check(os.path.isfile(image_path), f"missing photo image {image_path}")
    image = np.load(image_path)
    _check(image.ndim == 2 and image.size > 0, f"invalid image shape {image.shape}")

    intr = meta.get("intrinsics")
    _check(isinstance(intr, dict), "missing intrinsics")
    for key in ("fx", "fy", "cx", "cy"):
        _check(key in intr and np.isfinite(intr[key]), f"invalid intrinsics.{key}")
    _check(intr["fx"] > 0 and intr["fy"] > 0, "non-positive focal length")

    pose = meta.get("pose")
    _check(isinstance(pose, dict) and "R" in pose and "t" in pose, "missing pose")
    r = np.array(pose["R"], dtype=np.float64)
    t = np.array(pose["t"], dtype=np.float64)
    _check(r.shape == (3, 3) and np.all(np.isfinite(r)), "invalid pose.R")
    _check(np.abs(r.T @ r - np.eye(3)).max() < 1e-6, "pose.R not orthogonal")
    _check(abs(np.linalg.det(r) - 1.0) < 1e-6, "pose.R determinant != 1")
    _check(t.shape == (3,) and np.all(np.isfinite(t)), "invalid pose.t")

    calib_path = os.path.join(art_dir, "calibration.json")
    _check(os.path.isfile(calib_path), f"missing calibration record {calib_path}")
    calib = _load_json(calib_path)
    _check(
        meta.get("calib_id") == calib.get("calib_id"),
        f"reference distance source mismatch: meta calib_id={meta.get('calib_id')} "
        f"calibration calib_id={calib.get('calib_id')}",
    )

    baseline_path = os.path.join(art_dir, "baseline.json")
    _check(os.path.isfile(baseline_path), f"missing baseline record {baseline_path}")
    baseline = _load_json(baseline_path)
    _check(
        baseline.get("format_version") == FORMAT_VERSION,
        f"baseline format_version {baseline.get('format_version')} unsupported",
    )
    base_depth_path = os.path.join(art_dir, baseline.get("depth_file", ""))
    _check(os.path.isfile(base_depth_path), f"missing baseline depth {base_depth_path}")
    baseline_depth = np.load(base_depth_path)
    _check(baseline_depth.shape == image.shape, "baseline depth shape mismatch with image")

    keypoints = meta.get("keypoints")
    _check(isinstance(keypoints, dict) and keypoints, "missing keypoints table")
    ref_ids = sorted(pid for pid, kp in keypoints.items() if kp.get("kind") == "reference")
    hold_ids = sorted(pid for pid, kp in keypoints.items() if kp.get("kind") == "holdout")
    overlap = set(ref_ids) & set(hold_ids)
    _check(not overlap, f"holdout set overlaps solve set: {sorted(overlap)}")

    calib_ref = {p["pair_id"]: p for p in calib.get("reference_pairs", [])}
    calib_hold = {p["pair_id"]: p for p in calib.get("holdout_pairs", [])}
    ref_pairs = []
    for pair_id in meta.get("reference_pairs", []):
        _check(pair_id in calib_ref, f"reference pair {pair_id} not in calibration record")
        pair = calib_ref[pair_id]
        _check(pair["a"] in keypoints and pair["b"] in keypoints, f"reference pair {pair_id} endpoint missing in photo keypoints")
        ref_pairs.append(pair)
    hold_pairs = []
    for pair_id in meta.get("holdout_pairs", []):
        _check(pair_id in calib_hold, f"holdout pair {pair_id} not in calibration record")
        pair = calib_hold[pair_id]
        _check(pair["a"] in keypoints and pair["b"] in keypoints, f"holdout pair {pair_id} endpoint missing in photo keypoints")
        hold_pairs.append(pair)
    hold_endpoints = {pid for pair in hold_pairs for pid in (pair["a"], pair["b"])}
    leak = hold_endpoints & set(ref_ids)
    _check(not leak, f"holdout endpoints overlap solve set: {sorted(leak)}")
    _check(len(ref_pairs) >= 2, "need at least 2 reference distance constraints")

    annotated_pairs = meta.get("annotated_pairs", [])
    for pair in annotated_pairs:
        _check(pair["a"] in keypoints and pair["b"] in keypoints, f"annotated pair {pair['pair_id']} endpoint missing")

    return {
        "photo_id": photo_id,
        "artwork_id": artwork_id,
        "batch_id": batch_id,
        "image": image,
        "intrinsics": intr,
        "pose": {"R": r, "t": t},
        "keypoints": keypoints,
        "reference_pairs": ref_pairs,
        "holdout_pairs": hold_pairs,
        "annotated_pairs": annotated_pairs,
        "baseline": baseline,
        "baseline_depth": baseline_depth,
    }


def run_photo(data_dir, artwork_id, batch_id, photo_id, store_dir):
    """Run the full pipeline for one photo and persist the record."""
    try:
        inputs = load_inputs(data_dir, artwork_id, batch_id, photo_id)
    except InputError as err:
        record = {
            "photo_id": photo_id,
            "artwork_id": artwork_id,
            "batch_id": batch_id,
            "status": "rejected",
            "errors": [{"code": err.code, "reason": err.reason}],
            "usable_for_repair": False,
        }
        path = save_record(store_dir, record)
        return record, path

    image = inputs["image"]
    intr = inputs["intrinsics"]
    keypoints = inputs["keypoints"]

    rel_depth, residual, low_texture, depth_diag = estimate_relative_depth(image)

    ref_points = {pid: (kp["u"], kp["v"]) for pid, kp in keypoints.items() if kp["kind"] == "reference"}
    scale = solve_scale(ref_points, inputs["reference_pairs"], rel_depth, intr, low_texture)

    measured, rejected_kps = measure_keypoints(
        keypoints, rel_depth, residual, low_texture, scale, intr, inputs["baseline"]["keypoints_3d"]
    )
    pair_table = measure_pairs(measured, inputs["annotated_pairs"])

    alignment = align_keypoints(measured, inputs["baseline"]["keypoints_3d"])
    scale_ref = {
        "pair_ids": sorted(p["pair_id"] for p in inputs["reference_pairs"]),
        "point_ids": scale["reference_point_ids"],
    }
    regions = analyze_regions(
        inputs["baseline"]["regions"], rel_depth, scale["factor"], inputs["baseline_depth"], intr, scale_ref
    )

    holdout = verify_holdout(measured, inputs["holdout_pairs"])
    usable = bool(holdout["usable"]) and not scale["warnings"]

    record = {
        "photo_id": photo_id,
        "artwork_id": artwork_id,
        "batch_id": batch_id,
        "status": "ok",
        "errors": [],
        "warnings": scale["warnings"],
        "depth": {
            "shape": list(rel_depth.shape),
            "diagnostics": depth_diag,
        },
        "scale": scale,
        "keypoints": [measured[pid] for pid in sorted(measured)],
        "rejected_keypoints": rejected_kps,
        "pairs": pair_table,
        "alignment": alignment,
        "regions": regions,
        "holdout": holdout,
        "usable_for_repair": usable,
    }
    arrays = {"reldepth": rel_depth, "residual": residual, "lowtex": low_texture}
    path = save_record(store_dir, record, arrays=arrays)
    return record, path


def run_batch(data_dir, batch_id, store_dir, artwork_id=None):
    """Run the pipeline for every photo of a batch listed in the manifest."""
    manifest = _load_json(os.path.join(data_dir, "manifest.json"))
    results = []
    for artwork in manifest["artworks"]:
        if artwork_id and artwork["artwork_id"] != artwork_id:
            continue
        if batch_id not in artwork["batches"]:
            continue
        for photo_id in artwork["photos"]:
            record, path = run_photo(data_dir, artwork["artwork_id"], batch_id, photo_id, store_dir)
            results.append((record, path))
    return results
