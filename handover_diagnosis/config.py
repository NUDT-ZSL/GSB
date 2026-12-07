from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

from .jsonutils import read_json
from .paths import DEFAULT_CONFIG_PATH

BUILTIN_CONFIG: dict[str, Any] = {
    "schema_version": "1.0",
    "seed": 20261208,
    "batch_id": "BATCH-QC-20261208",
    "clock_kind": "logical_event_sequence",
    "default_isolation": "read_committed",
    "priority_rank": {"P1": 1, "P2": 2, "P3": 3},
    "summary_metric": "submitted_count",
    "lock_policy": {
        "wait_timeout_ticks": 6,
        "holder_long_hold_ticks": 10,
        "victim_score_weights": {"priority": 100, "hold_duration": 1},
    },
}


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    config = deepcopy(BUILTIN_CONFIG)
    config_path = Path(path) if path else DEFAULT_CONFIG_PATH
    if config_path.exists():
        supplied = read_json(config_path)
        for key, value in supplied.items():
            if key == "lock_policy" and isinstance(value, dict):
                config["lock_policy"].update(value)
                weights = value.get("victim_score_weights")
                if isinstance(weights, dict):
                    config["lock_policy"]["victim_score_weights"].update(weights)
            else:
                config[key] = value
    return config
