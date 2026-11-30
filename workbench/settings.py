"""Configuration and filesystem helpers for the workbench."""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any


REPOSITORY_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = REPOSITORY_ROOT / "data" / "config" / "generation.json"
DEFAULT_DATA_ROOT = REPOSITORY_ROOT / "data"


def canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def load_generation_config(path: str | Path | None = None) -> dict[str, Any]:
    config_path = Path(path) if path else DEFAULT_CONFIG_PATH
    with config_path.open("r", encoding="utf-8") as handle:
        config = json.load(handle)
    validate_config(config)
    return config


def validate_config(config: dict[str, Any]) -> None:
    required = {
        "schema_version",
        "version",
        "seed",
        "resolution",
        "reference_size",
        "weights",
        "latent",
        "style",
        "consistency",
        "concurrency",
    }
    missing = required.difference(config)
    if missing:
        raise ValueError(f"generation config missing keys: {sorted(missing)}")
    width, height = config["resolution"]
    if width < 64 or height < 64:
        raise ValueError("resolution must be at least 64x64")
    weights = config["weights"]
    if not all(isinstance(weights.get(key), (int, float)) for key in ("text", "reference", "style")):
        raise ValueError("weights.text/reference/style must be numeric")
    if sum(max(0.0, float(weights[key])) for key in ("text", "reference", "style")) <= 0:
        raise ValueError("at least one condition weight must be positive")
    if int(config["concurrency"]["task_workers"]) < 1:
        raise ValueError("concurrency.task_workers must be positive")


def condition_config_payload(config: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": config["schema_version"],
        "version": config["version"],
        "resolution": config["resolution"],
        "reference_size": config["reference_size"],
        "weights": config["weights"],
        "condition_dim": config.get("condition_dim", 32),
        "latent": config["latent"],
        "style": config["style"],
        "consistency": config["consistency"],
    }


@dataclass(frozen=True)
class WorkbenchPaths:
    repository_root: Path
    data_root: Path
    runtime_root: Path
    database_path: Path
    output_root: Path
    storyboard_root: Path
    reference_root: Path

    def ensure(self) -> "WorkbenchPaths":
        self.runtime_root.mkdir(parents=True, exist_ok=True)
        self.output_root.mkdir(parents=True, exist_ok=True)
        return self


def build_paths(
    repository_root: str | Path | None = None,
    data_root: str | Path | None = None,
    runtime_root: str | Path | None = None,
) -> WorkbenchPaths:
    repository = Path(repository_root) if repository_root else REPOSITORY_ROOT
    data = Path(data_root) if data_root else Path(
        os.environ.get("WORKBENCH_DATA", DEFAULT_DATA_ROOT)
    )
    runtime = Path(runtime_root) if runtime_root else Path(
        os.environ.get("WORKBENCH_HOME", repository / "runtime")
    )
    database = Path(os.environ.get("WORKBENCH_DB", runtime / "workbench.sqlite3"))
    outputs = Path(os.environ.get("WORKBENCH_OUTPUT", runtime / "outputs"))
    paths = WorkbenchPaths(
        repository_root=repository,
        data_root=data,
        runtime_root=runtime,
        database_path=database,
        output_root=outputs,
        storyboard_root=data / "storyboards",
        reference_root=data / "references",
    )
    paths.ensure()
    database.parent.mkdir(parents=True, exist_ok=True)
    return paths
