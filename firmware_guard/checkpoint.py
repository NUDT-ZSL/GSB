from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from .model import (
    ModelParams,
    params_from_npz_dict,
    params_to_npz_dict,
)


def validate_version_name(version: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9._-]+", version):
        raise ValueError("version may only contain letters, digits, dot, underscore, and hyphen")
    return version


def resolve_checkpoint_dir(base_dir: str | Path, version: str) -> Path:
    return Path(base_dir) / validate_version_name(version)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def save_checkpoint(
    checkpoint_dir: Path,
    config: dict[str, Any],
    report: dict[str, Any],
    histories: dict[str, Any],
    old_params: ModelParams,
    updated_params: ModelParams,
    baseline_params: ModelParams,
    fisher: ModelParams,
    scaler_mean: np.ndarray,
    scaler_std: np.ndarray,
    feature_names: list[str],
    old_mode_names: list[str],
    new_mode_names: list[str],
    fingerprint: str,
) -> dict[str, str]:
    checkpoint_dir.mkdir(parents=True, exist_ok=True)
    checkpoint_path = checkpoint_dir / "checkpoint.npz"
    report_path = checkpoint_dir / "report.json"
    history_path = checkpoint_dir / "training_history.json"

    arrays: dict[str, np.ndarray] = {}
    arrays.update(params_to_npz_dict("old", old_params))
    arrays.update(params_to_npz_dict("updated", updated_params))
    arrays.update(params_to_npz_dict("baseline", baseline_params))
    arrays.update(params_to_npz_dict("fisher", fisher))
    arrays["scaler_mean"] = np.asarray(scaler_mean, dtype=np.float64)
    arrays["scaler_std"] = np.asarray(scaler_std, dtype=np.float64)
    arrays["feature_names"] = np.asarray(feature_names, dtype=np.str_)
    arrays["old_mode_names"] = np.asarray(old_mode_names, dtype=np.str_)
    arrays["new_mode_names"] = np.asarray(new_mode_names, dtype=np.str_)
    arrays["fingerprint"] = np.asarray(fingerprint, dtype=np.str_)
    arrays["config_json"] = np.asarray(json.dumps(config, sort_keys=True, ensure_ascii=False))
    arrays["report_json"] = np.asarray(json.dumps(report, sort_keys=True, ensure_ascii=False))
    arrays["histories_json"] = np.asarray(json.dumps(histories, sort_keys=True, ensure_ascii=False))
    np.savez_compressed(checkpoint_path, **arrays)

    report_text = json.dumps(report, sort_keys=True, ensure_ascii=False, indent=2)
    history_text = json.dumps(histories, sort_keys=True, ensure_ascii=False, indent=2)
    report_path.write_text(report_text + "\n", encoding="utf-8")
    history_path.write_text(history_text + "\n", encoding="utf-8")

    checkpoint_sha = _sha256_file(checkpoint_path)
    latest_path = checkpoint_dir.parent / "latest.json"
    latest = {
        "version": report.get("version", checkpoint_dir.name),
        "checkpoint_dir": str(checkpoint_dir),
        "checkpoint_path": str(checkpoint_path),
        "report_path": str(report_path),
        "training_history_path": str(history_path),
        "checkpoint_sha256": checkpoint_sha,
        "data_fingerprint": fingerprint,
        "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    latest_path.write_text(
        json.dumps(latest, sort_keys=True, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return {
        "checkpoint_path": str(checkpoint_path),
        "report_path": str(report_path),
        "training_history_path": str(history_path),
        "latest_path": str(latest_path),
        "checkpoint_sha256": checkpoint_sha,
    }


def load_checkpoint(checkpoint_path: Path) -> dict[str, Any]:
    with np.load(checkpoint_path, allow_pickle=False) as data:
        payload: dict[str, Any] = {key: data[key].copy() for key in data.files}
    payload["old_params"] = params_from_npz_dict("old", payload)
    payload["updated_params"] = params_from_npz_dict("updated", payload)
    payload["baseline_params"] = params_from_npz_dict("baseline", payload)
    payload["fisher"] = params_from_npz_dict("fisher", payload)
    payload["scaler_mean"] = np.asarray(payload["scaler_mean"], dtype=np.float64)
    payload["scaler_std"] = np.asarray(payload["scaler_std"], dtype=np.float64)
    payload["feature_names"] = [str(value) for value in payload["feature_names"]]
    payload["old_mode_names"] = [str(value) for value in payload["old_mode_names"]]
    payload["new_mode_names"] = [str(value) for value in payload["new_mode_names"]]
    payload["fingerprint"] = str(payload["fingerprint"])
    payload["config"] = json.loads(str(payload["config_json"]))
    payload["report"] = json.loads(str(payload["report_json"]))
    payload["histories"] = json.loads(str(payload["histories_json"]))
    return payload


def find_checkpoint_from_version(
    base_dir: str | Path,
    version: str | None,
) -> tuple[Path, str]:
    base_path = Path(base_dir)
    if version is None:
        latest = base_path / "latest.json"
        if latest.exists():
            metadata = json.loads(latest.read_text(encoding="utf-8"))
            version = str(metadata["version"])
        else:
            raise FileNotFoundError(f"No latest checkpoint metadata found at {latest}")
    checkpoint_path = resolve_checkpoint_dir(base_path, version) / "checkpoint.npz"
    if not checkpoint_path.exists():
        raise FileNotFoundError(f"Checkpoint not found: {checkpoint_path}")
    return checkpoint_path, version
