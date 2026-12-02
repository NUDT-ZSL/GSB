"""Persistence for colour buffers, motion vectors and sampling aggregation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from .generator import sha256_file

ARRAY_FILES = {
    "blur": "blur.npy",
    "color": "color.npy",
    "motion_vectors": "motion_vectors.npy",
    "motion_confidence": "motion_confidence.npy",
    "motion_roundtrip": "motion_roundtrip.npy",
    "sampling_counts": "sampling_counts.npy",
    "plan_signature": "plan_signature.npy",
    "path_length": "path_length.npy",
    "accum_color": "accum_color.npy",
    "weight_sum": "weight_sum.npy",
}

MANIFEST_NAME = "store_manifest.json"


class RunStore:
    def __init__(self, out_dir: str | Path):
        self.dir = Path(out_dir)
        self.dir.mkdir(parents=True, exist_ok=True)

    @property
    def manifest_path(self) -> Path:
        return self.dir / MANIFEST_NAME

    def exists(self) -> bool:
        return self.manifest_path.is_file()

    def load_manifest(self) -> dict[str, Any]:
        with self.manifest_path.open("r", encoding="utf-8") as handle:
            return json.load(handle)

    def write_manifest(self, document: dict[str, Any]) -> Path:
        path = self.manifest_path
        path.write_text(json.dumps(document, ensure_ascii=False, indent=2,
                                   sort_keys=True) + "\n", encoding="utf-8")
        return path

    def save_arrays(self, arrays: dict[str, np.ndarray]) -> None:
        for key, filename in ARRAY_FILES.items():
            if key in arrays and arrays[key] is not None:
                np.save(self.dir / filename, np.asarray(arrays[key]))

    def load_arrays(self, keys: list[str] | None = None) -> dict[str, np.ndarray]:
        keys = list(ARRAY_FILES) if keys is None else keys
        return {key: np.load(self.dir / ARRAY_FILES[key], allow_pickle=False)
                for key in keys}

    def file_index(self) -> dict[str, dict[str, Any]]:
        index: dict[str, dict[str, Any]] = {}
        for key, filename in ARRAY_FILES.items():
            path = self.dir / filename
            if path.is_file():
                array = np.load(path, mmap_mode="r")
                index[key] = {
                    "file": filename,
                    "shape": list(array.shape),
                    "dtype": str(array.dtype),
                    "sha256": sha256_file(path),
                }
        if self.manifest_path.is_file():
            index[MANIFEST_NAME] = {
                "file": MANIFEST_NAME,
                "sha256": sha256_file(self.manifest_path),
            }
        return index


def compare_run_dirs(dir_a: str | Path, dir_b: str | Path) -> dict[str, Any]:
    """Pixel-wise comparison of two run stores (used by incremental checks)."""
    comparison: dict[str, Any] = {"arrays": {}, "pixel_identical": True,
                                 "all_close": True}
    for key, filename in ARRAY_FILES.items():
        path_a = Path(dir_a) / filename
        path_b = Path(dir_b) / filename
        if not path_a.is_file() or not path_b.is_file():
            comparison["arrays"][key] = {"present": False}
            comparison["pixel_identical"] = False
            continue
        array_a = np.load(path_a, allow_pickle=False)
        array_b = np.load(path_b, allow_pickle=False)
        identical = bool(array_a.shape == array_b.shape
                         and np.array_equal(array_a, array_b))
        max_diff = 0.0
        if array_a.shape == array_b.shape and np.issubdtype(array_a.dtype, np.floating):
            max_diff = float(np.max(np.abs(array_a.astype(np.float64)
                                           - array_b.astype(np.float64))))
        comparison["arrays"][key] = {
            "shape": list(array_a.shape),
            "identical": identical,
            "max_abs_diff": max_diff,
        }
        if not identical:
            comparison["pixel_identical"] = False
        if max_diff > 0:
            comparison["all_close"] = False
    return comparison
