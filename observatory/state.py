"""Atomic local state persistence for encoding, model, and review queue."""

from __future__ import annotations

import hashlib
import os
import pickle
import tempfile
from pathlib import Path
from typing import Any

from .errors import BusinessError
from .queue import write_queue_reports
from .reports import write_csv, write_json

STATE_VERSION = 1


def file_digest(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_pickle(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    os.close(descriptor)
    try:
        with Path(temporary).open("wb") as handle:
            pickle.dump(payload, handle, protocol=4)
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def _serializable_model_params(model: Any) -> dict[str, Any]:
    def clean(value: Any) -> Any:
        if isinstance(value, (str, int, float, bool)) or value is None:
            return value
        if isinstance(value, (list, tuple)):
            return [clean(item) for item in value]
        if isinstance(value, dict):
            return {str(key): clean(item) for key, item in value.items()}
        return str(value)

    return {
        "class_names": list(model.class_names),
        "selected_features": list(model.selected_features),
        "random_forest": clean(model.rf.get_params(deep=False)),
        "gradient_boosting": clean(model.gb.get_params(deep=False)),
        "random_forest_trees": int(len(model.rf.estimators_)),
        "gradient_boosting_stages": int(len(model.gb.estimators_)),
    }


def save_state(
    state_dir: str | Path,
    reports_dir: str | Path,
    bundle: dict[str, Any],
) -> dict[str, Any]:
    """Persist the complete local workbench and return its metadata."""

    state_path = Path(state_dir)
    report_path = Path(reports_dir)
    state_path.mkdir(parents=True, exist_ok=True)
    report_path.mkdir(parents=True, exist_ok=True)
    encoder = bundle["encoder"]
    model = bundle["model"]
    queue = bundle["queue"]
    scored = bundle["scored"]

    encoder_files = encoder.save(state_path, report_path)
    write_csv(state_path / "queue.csv", queue)
    write_csv(state_path / "scored_queue.csv", scored)
    write_queue_reports(queue, scored, report_path, prefix="queue")
    _atomic_pickle(state_path / "encoder.pkl", encoder)
    _atomic_pickle(state_path / "classifier.pkl", model)

    persisted_bundle = dict(bundle)
    persisted_bundle["state_version"] = STATE_VERSION
    persisted_bundle["encoder_files"] = encoder_files
    _atomic_pickle(state_path / "model_bundle.pkl", persisted_bundle)

    evaluation = bundle["evaluation"]
    metadata = {
        "schema_version": STATE_VERSION,
        "status": "ready",
        "seed": int(bundle["settings"].seed),
        "data_path": str(bundle["data_path"]),
        "data_sha256": bundle["data_hash"],
        "config": bundle["settings"].to_dict(),
        "selected_features": list(bundle["selected_features"]),
        "selected_cross_features": list(bundle["screening"].selected_cross_features),
        "classifier_parameters": _serializable_model_params(model),
        "validation": {
            "macro_f1": evaluation["macro_f1"],
            "evaluated_classes": evaluation["evaluated_classes"],
            "confusion_matrix": evaluation["confusion_matrix"],
        },
        "split": bundle["split"].as_dict(),
        "queue": {
            "path": str(state_path / "queue.csv"),
            "rows": int(len(queue)),
            "top_observation_ids": queue["observation_id"].head(10).tolist() if len(queue) else [],
        },
        "artifacts": {
            "encoder_pickle": str(state_path / "encoder.pkl"),
            "classifier_pickle": str(state_path / "classifier.pkl"),
            "bundle_pickle": str(state_path / "model_bundle.pkl"),
            "encoding_mapping_csv": encoder_files["mapping_csv"],
            "queue_csv": str(state_path / "queue.csv"),
            "scored_queue_csv": str(state_path / "scored_queue.csv"),
        },
    }
    write_json(state_path / "state.json", metadata)
    return metadata


def load_state(state_dir: str | Path) -> dict[str, Any]:
    state_path = Path(state_dir)
    bundle_path = state_path / "model_bundle.pkl"
    metadata_path = state_path / "state.json"
    if not bundle_path.exists() or not metadata_path.exists():
        raise BusinessError(
            "STATE_001",
            "本地状态不存在，请先运行 train 或 pipeline",
            {"state_dir": str(state_path)},
        )
    try:
        with bundle_path.open("rb") as handle:
            bundle = pickle.load(handle)
    except Exception as exc:
        raise BusinessError(
            "STATE_002",
            "本地状态无法读取",
            {"state_dir": str(state_path), "detail": str(exc)},
        ) from exc
    version = bundle.get("state_version")
    if version != STATE_VERSION:
        raise BusinessError(
            "STATE_003",
            "本地状态版本不兼容",
            {"expected": STATE_VERSION, "actual": version},
        )
    if bundle.get("queue") is None or bundle.get("encoder") is None or bundle.get("model") is None:
        raise BusinessError("STATE_002", "本地状态缺少必要构件", {"state_dir": str(state_path)})
    return bundle


def status_payload(state_dir: str | Path) -> dict[str, Any]:
    state_path = Path(state_dir)
    metadata_path = state_path / "state.json"
    if not metadata_path.exists():
        return {
            "status": "not_initialized",
            "state_dir": str(state_path),
            "code": "STATE_001",
        }
    import json

    try:
        payload = json.loads(metadata_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return {
            "status": "corrupt",
            "state_dir": str(state_path),
            "code": "STATE_002",
            "message": str(exc),
        }
    return {
        "status": payload.get("status", "ready"),
        "state_dir": str(state_path),
        "seed": payload.get("seed"),
        "selected_feature_count": len(payload.get("selected_features", [])),
        "queue_rows": payload.get("queue", {}).get("rows"),
        "top_observation_ids": payload.get("queue", {}).get("top_observation_ids"),
    }

