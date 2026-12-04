"""管段样本载入。"""
import csv
import json
import os

import numpy as np


def _read_csv(path):
    with open(path, newline="") as f:
        reader = csv.reader(f)
        header = next(reader)
        rows = [row for row in reader if row]
    return header, rows


def load_sample(sample_dir):
    """载入管段样本目录，返回统一字典。"""
    with open(os.path.join(sample_dir, "meta.json")) as f:
        meta = json.load(f)

    _, frame_rows = _read_csv(os.path.join(sample_dir, "video_frames.csv"))
    frames = {
        "frame_idx": np.array([int(r[0]) for r in frame_rows], dtype=np.int64),
        "brightness": np.array([float(r[1]) for r in frame_rows],
                               dtype=np.float64),
        "motion": np.array([int(r[2]) for r in frame_rows], dtype=np.int64),
    }

    _, accel_rows = _read_csv(os.path.join(sample_dir, "accel_samples.csv"))
    accel = {
        "sample_idx": np.array([int(r[0]) for r in accel_rows],
                               dtype=np.int64),
        "xyz": np.array([[float(r[1]), float(r[2]), float(r[3])]
                         for r in accel_rows], dtype=np.float64),
    }

    truth_path = os.path.join(sample_dir, "ground_truth.json")
    ground_truth = None
    if os.path.exists(truth_path):
        with open(truth_path) as f:
            ground_truth = json.load(f)

    return {
        "meta": meta,
        "frames": frames,
        "accel": accel,
        "ground_truth": ground_truth,
    }
