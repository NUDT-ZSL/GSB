"""Configuration loading and sample-path resolution."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def repo_root() -> Path:
    """Return the repository root (parent of the ``kernel`` package)."""
    return Path(__file__).resolve().parent.parent


def load_config(samples_dir: str | Path | None = None) -> tuple[dict[str, Any], Path]:
    """Load ``samples/config.json`` and return ``(config, samples_dir)``."""
    base = Path(samples_dir) if samples_dir else repo_root() / "samples"
    base = base.resolve()
    config_path = base / "config.json"
    with config_path.open("r", encoding="utf-8") as handle:
        config = json.load(handle)
    config["_config_path"] = str(config_path)
    config["_samples_dir"] = str(base)
    return config, base


def sample_path(config: dict[str, Any], relative: str) -> Path:
    """Resolve a path declared relative to the samples directory."""
    base = Path(config["_samples_dir"])
    path = Path(relative)
    return path if path.is_absolute() else base / path


def exit_code(config: dict[str, Any], name: str, default: int) -> int:
    return int(config.get("exit_codes", {}).get(name, default))
