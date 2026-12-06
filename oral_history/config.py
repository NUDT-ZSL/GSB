"""Configuration loading and stable fingerprinting."""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any, Mapping


DEFAULT_CONFIG: dict[str, Any] = {
    "seed": 20261207,
    "output_dir": "artifacts/oral_history",
    "data": {
        "num_people": 30,
        "num_places": 15,
        "num_events": 150,
        "paragraphs_per_event": 2,
        "train_ratio": 0.70,
        "val_ratio": 0.15,
        "max_length": 48,
        "min_frequency": 1,
        "filler_rate": 0.70,
        "pseudo_negative_rate": 0.10,
    },
    "training": {
        "dimensions": [32, 48],
        "temperatures": [0.06, 0.10],
        "epochs": 100,
        "batch_size": 32,
        "learning_rate": 0.02,
        "weight_decay": 0.0001,
        "hard_negative_count": 3,
        "hard_negative_weight": 1.8,
        "pseudo_negative_similarity_threshold": 0.60,
        "grad_clip": 5.0,
        "init_scale": 0.08,
    },
    "retrieval": {
        "top_k": 5,
        "index_dir": "index",
    },
}


def _deep_merge(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(dict(base))
    for key, value in override.items():
        if (
            key in merged
            and isinstance(merged[key], Mapping)
            and isinstance(value, Mapping)
        ):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def merge_config(overrides: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Return a complete config without mutating the defaults."""

    return _deep_merge(DEFAULT_CONFIG, overrides or {})


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    """Load JSON config, filling omitted values with defaults."""

    if path is None:
        return merge_config()
    config_path = Path(path)
    with config_path.open("r", encoding="utf-8") as handle:
        parsed = json.load(handle)
    if not isinstance(parsed, dict):
        raise ValueError(f"config root must be an object: {config_path}")
    return merge_config(parsed)


def canonical_json(value: Any) -> str:
    """Canonical JSON is also used as the byte-stability contract."""

    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def config_fingerprint(config: Mapping[str, Any], selected: Mapping[str, Any] | None = None) -> str:
    """Fingerprint every input that can change an embedding or candidate list."""

    payload = {
        "config": dict(config),
        "selected": dict(selected or {}),
    }
    return sha256_text(canonical_json(payload))


def data_model_fingerprint(
    config: Mapping[str, Any],
    selected: Mapping[str, Any],
    vocab_sha256: str,
) -> str:
    """Fingerprint used by persisted paragraph/candidate index records."""

    payload = {
        "seed": config["seed"],
        "data": config["data"],
        "training": {
            "dimensions": selected["dimensions"],
            "temperature": selected["temperature"],
            "epochs": config["training"]["epochs"],
            "batch_size": config["training"]["batch_size"],
            "learning_rate": config["training"]["learning_rate"],
            "weight_decay": config["training"]["weight_decay"],
            "hard_negative_count": config["training"]["hard_negative_count"],
            "hard_negative_weight": config["training"]["hard_negative_weight"],
            "pseudo_negative_similarity_threshold": config["training"][
                "pseudo_negative_similarity_threshold"
            ],
            "init_scale": config["training"]["init_scale"],
        },
        "vocab_sha256": vocab_sha256,
    }
    return sha256_text(canonical_json(payload))

