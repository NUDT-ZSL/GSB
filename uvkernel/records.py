"""Persist the per-video result record and verify readback aggregation.

All bulky arrays are stored as uncompressed ``.npy`` files (no zip timestamps,
so repeated runs with the same configuration keep byte-identical arrays);
the human-readable record is ``result_record.json``. The readback check
reloads the record and arrays from disk and re-aggregates layer ratios, the
phase id sequence and per-joint trajectory point counts, comparing them with
the values written before serialization.
"""

from __future__ import annotations

import hashlib
import os
from typing import Any

import numpy as np

from .config import write_json

RECORD_SCHEMA = "uvkernel.result_record/v1"


def sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def save_npy(path: str, array: np.ndarray) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    np.save(path, np.asarray(array), allow_pickle=False)
    return path


def load_npy(path: str) -> np.ndarray:
    return np.load(path, allow_pickle=False)


def record_path(result_dir: str) -> str:
    return os.path.join(result_dir, "result_record.json")


def write_result_record(result_dir: str, record: dict[str, Any]) -> str:
    path = record_path(result_dir)
    write_json(path, record)
    return path


def load_result_record(result_dir: str) -> dict[str, Any]:
    import json
    with open(record_path(result_dir), "r", encoding="utf-8") as handle:
        return json.load(handle)


def reaggregate_from_disk(result_dir: str,
                          record: dict[str, Any]) -> dict[str, Any]:
    """Recompute the key aggregates from the persisted arrays."""
    files = record["files"]
    layers = load_npy(os.path.join(result_dir, files["layers"]))
    n_frames = layers.shape[0]
    ratios = []
    for t in range(n_frames):
        counts = np.bincount(layers[t].ravel(), minlength=3)
        total = float(counts.sum())
        ratios.append({
            "background": round(float(counts[0] / total), 9),
            "particle": round(float(counts[1] / total), 9),
            "diver": round(float(counts[2] / total), 9),
        })

    traj_points = load_npy(os.path.join(result_dir, files["traj_points"]))
    joint_names = record["trajectories"]["joint_names"]
    point_counts = {
        name: int(traj_points.shape[0]) for name in joint_names
    }

    # Rebuild the phase-id sequence from the persisted timeline phases.
    timeline = record["gesture_timeline"]
    phase_sequence = [None] * n_frames
    for phase in timeline["phases"]:
        for f in range(phase["start_frame"], phase["end_frame"] + 1):
            phase_sequence[f] = int(phase["phase_id"])
    phase_sequence = [int(x) for x in phase_sequence]

    return {
        "layer_ratios_per_frame": ratios,
        "phase_sequence": phase_sequence,
        "trajectory_point_counts": point_counts,
        "trajectory_array_shape": list(traj_points.shape),
    }


def verify_record_readback(result_dir: str) -> dict[str, Any]:
    """Load the record, re-aggregate and compare against written values."""
    record = load_result_record(result_dir)
    agg = reaggregate_from_disk(result_dir, record)
    checks = []

    stored_ratios = record["layer_ratios_per_frame"]
    max_ratio_diff = 0.0
    for t, (a, b) in enumerate(zip(stored_ratios, agg["layer_ratios_per_frame"])):
        for key in ("background", "particle", "diver"):
            max_ratio_diff = max(max_ratio_diff, abs(float(a[key]) - b[key]))
    checks.append({
        "name": "layer_ratios",
        "consistent": bool(max_ratio_diff < 1e-6),
        "max_abs_diff": max_ratio_diff,
        "frames": len(stored_ratios),
    })

    stored_seq = record["gesture_timeline"]["phase_sequence"]
    seq_match = stored_seq == agg["phase_sequence"]
    checks.append({
        "name": "phase_sequence",
        "consistent": bool(seq_match),
        "stored_length": len(stored_seq),
        "reaggregated_length": len(agg["phase_sequence"]),
        "mismatch_frames": [i for i, (a, b) in enumerate(
            zip(stored_seq, agg["phase_sequence"])) if a != b][:20],
    })

    stored_counts = {j["name"]: int(j["point_count"])
                     for j in record["trajectories"]["joints"]}
    count_ok = all(stored_counts.get(name) == cnt
                   for name, cnt in agg["trajectory_point_counts"].items())
    checks.append({
        "name": "trajectory_point_counts",
        "consistent": bool(count_ok),
        "stored": stored_counts,
        "reaggregated": agg["trajectory_point_counts"],
        "array_shape": agg["trajectory_array_shape"],
    })

    # Video id scoping: a record always describes exactly one video.
    video_id = record.get("video_id")
    checks.append({
        "name": "video_scoping",
        "consistent": bool(isinstance(video_id, str) and video_id),
        "video_id": video_id,
    })

    consistent = all(c["consistent"] for c in checks)
    result = {
        "schema": "uvkernel.readback_check/v1",
        "result_dir": os.path.abspath(result_dir),
        "record": os.path.basename(record_path(result_dir)),
        "video_id": video_id,
        "consistent": consistent,
        "checks": checks,
    }
    write_json(os.path.join(result_dir, "readback_check.json"), result)
    return result
