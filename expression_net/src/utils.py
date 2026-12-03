"""Shared helpers: config IO, elementwise error metrics and report writing."""

import json
import os

import numpy as np


ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_DIR = os.path.join(ROOT_DIR, "configs")
ARTIFACT_DIR = os.path.join(ROOT_DIR, "artifacts")


def resolve_config_path(name):
    """Accept either a path, a config basename or a config keyword."""
    if os.path.isfile(name):
        return name
    candidate = name if name.endswith(".json") else name + ".json"
    path = os.path.join(CONFIG_DIR, candidate)
    if os.path.isfile(path):
        return path
    default = os.path.join(CONFIG_DIR, "default.json")
    print("[utils] config '%s' not found, falling back to %s" % (name, default))
    return default


def load_config(name="default"):
    with open(resolve_config_path(name), "r", encoding="utf-8") as handle:
        return json.load(handle)


def ensure_dir(path):
    os.makedirs(path, exist_ok=True)
    return path


def elementwise_error(reference, candidate):
    """Return max abs/rel error and the flat index of the largest abs error."""
    reference = np.asarray(reference, dtype=np.float64)
    candidate = np.asarray(candidate, dtype=np.float64)
    if reference.shape != candidate.shape:
        raise ValueError("shape mismatch: %s vs %s" % (reference.shape, candidate.shape))
    abs_err = np.abs(reference - candidate)
    denom = np.maximum(np.abs(reference), 1e-12)
    rel_err = abs_err / denom
    flat_idx = int(np.argmax(abs_err))
    unravel = np.unravel_index(flat_idx, reference.shape)
    return {
        "shape": list(reference.shape),
        "max_abs_error": float(np.max(abs_err)),
        "max_rel_error": float(np.max(rel_err)),
        "mean_abs_error": float(np.mean(abs_err)),
        "worst_element_flat_index": flat_idx,
        "worst_element_position": [int(coord) for coord in unravel],
        "reference_value": float(reference.ravel()[flat_idx]),
        "candidate_value": float(candidate.ravel()[flat_idx]),
    }


def check_finite(name, array):
    array = np.asarray(array)
    return {
        "tensor": name,
        "shape": list(array.shape),
        "has_nan": bool(np.isnan(array).any()),
        "has_inf": bool(np.isinf(array).any()),
        "min": float(np.nanmin(array)) if array.size else 0.0,
        "max": float(np.nanmax(array)) if array.size else 0.0,
        "all_finite": bool(np.isfinite(array).all()),
    }


def write_json(path, payload):
    ensure_dir(os.path.dirname(path))
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, ensure_ascii=False)
    return path


def write_text(path, text):
    ensure_dir(os.path.dirname(path))
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


def format_error_block(title, stats):
    lines = [
        "== %s ==" % title,
        "  shape             : %s" % stats["shape"],
        "  max abs error     : %.6e" % stats["max_abs_error"],
        "  max rel error     : %.6e" % stats["max_rel_error"],
        "  mean abs error    : %.6e" % stats["mean_abs_error"],
        "  worst position    : %s (flat %d)"
        % (stats["worst_element_position"], stats["worst_element_flat_index"]),
        "  reference/candidate: %.10f / %.10f"
        % (stats["reference_value"], stats["candidate_value"]),
    ]
    return "\n".join(lines)
