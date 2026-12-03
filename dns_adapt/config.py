"""Configuration loading, path resolution and deterministic fingerprinting."""

from __future__ import annotations

import hashlib
import json
import os
from copy import deepcopy

from .errors import ERR_CONFIG, PipelineError


def load_config(path: str) -> dict:
    if not os.path.exists(path):
        raise PipelineError(ERR_CONFIG, f"config file not found: {path}")
    with open(path, "r", encoding="utf-8") as handle:
        try:
            cfg = json.load(handle)
        except json.JSONDecodeError as exc:
            raise PipelineError(ERR_CONFIG, f"invalid JSON config: {exc}") from exc
    _validate(cfg)
    return cfg


def _validate(cfg: dict) -> None:
    required = ["seed", "paths", "generator", "data", "model", "train", "experiments"]
    for key in required:
        if key not in cfg:
            raise PipelineError(ERR_CONFIG, f"missing config section: {key}")
    if not isinstance(cfg["seed"], int):
        raise PipelineError(ERR_CONFIG, "seed must be an integer")
    for exp in cfg["experiments"]:
        if "name" not in exp or "window" not in exp or "k_list" not in exp:
            raise PipelineError(ERR_CONFIG, "each experiment needs name/window/k_list")
        if any(k < 1 for k in exp["k_list"]):
            raise PipelineError(ERR_CONFIG, "prediction step k must be >= 1")


def resolve_path(base_dir: str, value: str) -> str:
    if os.path.isabs(value):
        return value
    return os.path.normpath(os.path.join(base_dir, value))


def resolve_paths(cfg: dict, config_path: str) -> dict:
    cfg = deepcopy(cfg)
    base_dir = os.path.dirname(os.path.abspath(config_path))
    workspace = os.path.dirname(base_dir)
    for key, value in cfg["paths"].items():
        cfg["paths"][key] = resolve_path(workspace, value)
    return cfg


def stable_json(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def experiment_fingerprint(cfg: dict, experiment: dict) -> str:
    """Fingerprint of everything that must stay identical for resume to be valid."""
    payload = {
        "seed": cfg["seed"],
        "data": cfg["data"],
        "model": cfg["model"],
        # epochs is training progress (changes on resume), not a structural
        # hyperparameter, so it is excluded from the resume fingerprint.
        "train": {key: value for key, value in cfg["train"].items() if key != "epochs"},
        "scoring": cfg.get("scoring", {}),
        "experiment": experiment,
    }
    return hashlib.sha256(stable_json(payload).encode("ascii")).hexdigest()


def data_fingerprint(cfg: dict) -> str:
    payload = {"seed": cfg["seed"], "generator": cfg["generator"], "data": cfg["data"]}
    return hashlib.sha256(stable_json(payload).encode("ascii")).hexdigest()

