"""Persistent run artifacts, checkpoints, and run lookup."""

from __future__ import annotations

import csv
import json
import shutil
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from .data import DatasetBundle, validate_run_id
from .model import StudentModel
from .trainer import AdamOptimizer, TrainingResult


SCHEMA_VERSION = 1


def _json_ready(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _json_ready(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_ready(item) for item in value]
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.bool_,)):
        return bool(value)
    return value


def write_json(path: str | Path, payload: Any) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_text(
        json.dumps(
            _json_ready(payload),
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
            allow_nan=False,
        )
        + "\n",
        encoding="utf-8",
    )
    temporary.replace(target)
    return target


def write_csv(path: str | Path, rows: Sequence[Mapping[str, Any]], fieldnames: Sequence[str]) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(fieldnames))
        writer.writeheader()
        for row in rows:
            writer.writerow({name: row.get(name, "") for name in fieldnames})
    temporary.replace(target)
    return target


def prepare_run_directory(root: str | Path, run_id: str, *, overwrite: bool = True) -> Path:
    validate_run_id(run_id)
    run_dir = Path(root) / "runs" / run_id
    if run_dir.exists():
        if not overwrite:
            raise FileExistsError(f"run directory already exists: {run_dir}")
        shutil.rmtree(run_dir)
    (run_dir / "checkpoints").mkdir(parents=True, exist_ok=True)
    return run_dir


def save_checkpoint(
    run_dir: str | Path,
    epoch: int,
    model: StudentModel,
    optimizer: AdamOptimizer,
    history_entry: Mapping[str, Any],
    *,
    dataset_fingerprint: str,
    config: Mapping[str, Any],
) -> dict[str, Any]:
    target_dir = Path(run_dir) / "checkpoints"
    target_dir.mkdir(parents=True, exist_ok=True)
    name = f"epoch_{int(epoch):04d}"
    array_path = target_dir / f"{name}.npz"
    metadata_path = target_dir / f"{name}.json"
    arrays = {}
    arrays.update(model.state_arrays(prefix="param_"))
    arrays.update(optimizer.state_arrays(prefix="adam_"))
    np.savez_compressed(array_path, **arrays)
    metadata = {
        "epoch": int(epoch),
        "checkpoint_file": array_path.name,
        "dataset_fingerprint": dataset_fingerprint,
        "config": dict(config),
        "parameter_checksum": model.parameter_checksum(),
        "history": history_entry,
    }
    write_json(metadata_path, metadata)
    return {
        "kind": "periodic",
        "epoch": int(epoch),
        "file": str(array_path.relative_to(Path(run_dir))),
        "metadata_file": str(metadata_path.relative_to(Path(run_dir))),
        "parameter_checksum": metadata["parameter_checksum"],
    }


def save_best_checkpoint(
    run_dir: str | Path,
    task: str,
    epoch: int,
    params: Mapping[str, np.ndarray],
    *,
    accuracy: float,
    dataset_fingerprint: str,
    config: Mapping[str, Any],
) -> dict[str, Any]:
    target_dir = Path(run_dir) / "checkpoints"
    target_dir.mkdir(parents=True, exist_ok=True)
    name = f"best_{task}"
    array_path = target_dir / f"{name}.npz"
    metadata_path = target_dir / f"{name}.json"
    np.savez_compressed(
        array_path, **{f"param_{key}": value for key, value in params.items()}
    )
    metadata = {
        "task": task,
        "epoch": int(epoch),
        "parameter_checksum": StudentModel.parameter_checksum_from_mapping(params),
        "accuracy": float(accuracy),
        "dataset_fingerprint": dataset_fingerprint,
        "config": dict(config),
        "checkpoint_file": array_path.name,
    }
    write_json(metadata_path, metadata)
    return {
        "kind": "best",
        "task": task,
        "epoch": int(epoch),
        "accuracy": float(accuracy),
        "file": str(array_path.relative_to(Path(run_dir))),
        "metadata_file": str(metadata_path.relative_to(Path(run_dir))),
        "parameter_checksum": metadata["parameter_checksum"],
    }


def save_training_result(
    run_dir: str | Path,
    *,
    run_id: str,
    kind: str,
    bundle: DatasetBundle,
    result: TrainingResult,
    dataset_path: str,
    checkpoint_entries: Sequence[Mapping[str, Any]],
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    run_dir = Path(run_dir)
    best_entries = []
    for task in result.config.active_tasks:
        best_entries.append(
            save_best_checkpoint(
                run_dir,
                task,
                result.best_epoch[task],
                result.best_params[task],
                accuracy=result.best_accuracy[task],
                dataset_fingerprint=bundle.dataset_fingerprint,
                config=result.config.as_dict(),
            )
        )

    metrics = {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "kind": kind,
        "dataset": bundle.summary(),
        "dataset_path": str(dataset_path),
        "architecture": result.model.config(),
        "config": result.config.as_dict(),
        "initial_accuracy": result.initial_accuracy,
        "final_accuracy": result.final_accuracy,
        "best_accuracy": result.best_accuracy,
        "best_epoch": result.best_epoch,
        "target_entropy": result.target_entropy,
        "final_evaluation": result.final_evaluation,
        "final_parameter_checksum": result.final_parameter_checksum,
        "optimizer_state_checksum": _optimizer_checksum(result.optimizer_state),
        "first_epoch": result.first_epoch,
        "last_epoch": result.last_epoch,
        "resumed": result.resumed,
        "history": result.history,
        "checkpoints": [*checkpoint_entries, *best_entries],
        "extra": dict(extra or {}),
    }
    summary = {
        "run_id": run_id,
        "kind": kind,
        "dataset_fingerprint": bundle.dataset_fingerprint,
        "config": result.config.as_dict(),
        "initial_accuracy": result.initial_accuracy,
        "final_accuracy": result.final_accuracy,
        "best_accuracy": result.best_accuracy,
        "best_epoch": result.best_epoch,
        "target_entropy": result.target_entropy,
        "final_parameter_checksum": result.final_parameter_checksum,
        "epochs": [result.first_epoch, result.last_epoch],
        "checkpoint_count": len(metrics["checkpoints"]),
    }
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "kind": kind,
        "dataset_id": bundle.dataset_id,
        "dataset_fingerprint": bundle.dataset_fingerprint,
        "dataset_path": str(dataset_path),
        "config": result.config.as_dict(),
        "architecture": result.model.config(),
        "active_tasks": list(result.config.active_tasks),
        "files": {
            "metrics": "metrics.json",
            "summary": "summary.json",
            "checkpoints": "checkpoints/",
        },
    }
    write_json(run_dir / "metrics.json", metrics)
    write_json(run_dir / "summary.json", summary)
    write_json(run_dir / "manifest.json", manifest)
    write_json(
        run_dir / "tokenizer.json",
        {"vocabulary": bundle.vocabulary, "max_len": bundle.max_len},
    )
    write_json(
        run_dir / "checkpoints" / "index.json",
        {"run_id": run_id, "checkpoints": metrics["checkpoints"]},
    )
    return summary


def _optimizer_checksum(state: Mapping[str, np.ndarray]) -> str:
    import hashlib

    digest = hashlib.sha256()
    for name in sorted(state):
        value = np.ascontiguousarray(state[name])
        digest.update(name.encode("utf-8"))
        digest.update(str(value.shape).encode("utf-8"))
        digest.update(value.tobytes())
    return digest.hexdigest()


def load_run_summary(root: str | Path, run_id: str) -> dict[str, Any]:
    validate_run_id(run_id)
    path = Path(root) / "runs" / run_id / "metrics.json"
    if not path.exists():
        raise FileNotFoundError(f"unknown run_id {run_id!r}; expected {path}")
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def list_run_summaries(root: str | Path) -> list[dict[str, Any]]:
    summaries: list[dict[str, Any]] = []
    root_path = Path(root)
    index_path = root_path / "index.json"
    if index_path.exists():
        with index_path.open("r", encoding="utf-8") as handle:
            index = json.load(handle)
        for run_id in sorted(index.get("runs", {})):
            summary_path = root_path / "runs" / run_id / "summary.json"
            if summary_path.exists():
                with summary_path.open("r", encoding="utf-8") as handle:
                    summaries.append(json.load(handle))
        return summaries

    runs_dir = root_path / "runs"
    if not runs_dir.exists():
        return summaries
    for path in sorted(runs_dir.glob("*/summary.json")):
        with path.open("r", encoding="utf-8") as handle:
            summaries.append(json.load(handle))
    return summaries


def load_checkpoint(
    root: str | Path,
    run_id: str,
    checkpoint_file: str,
    *,
    bundle: DatasetBundle,
) -> tuple[StudentModel, AdamOptimizer, dict[str, Any]]:
    validate_run_id(run_id)
    run_dir = Path(root) / "runs" / run_id
    checkpoint_path = run_dir / checkpoint_file
    if not checkpoint_path.exists():
        raise FileNotFoundError(f"checkpoint does not exist: {checkpoint_path}")
    metadata_path = checkpoint_path.with_suffix(".json")
    with np.load(checkpoint_path, allow_pickle=False) as arrays:
        data = {name: arrays[name] for name in arrays.files}
    if metadata_path.exists():
        with metadata_path.open("r", encoding="utf-8") as handle:
            metadata = json.load(handle)
    else:
        metadata = {}
    expected_fingerprint = metadata.get("dataset_fingerprint")
    if expected_fingerprint is not None and expected_fingerprint != bundle.dataset_fingerprint:
        raise ValueError(
            "checkpoint dataset fingerprint does not match the supplied dataset"
        )

    config = metadata.get("config", {})
    model = StudentModel(
        len(bundle.vocabulary),
        {task: bundle.tasks[task]["num_classes"] for task in bundle.tasks},
        max_len=bundle.max_len,
        embedding_dim=int(config.get("embedding_dim", 32)),
        hidden_dim=int(config.get("hidden_dim", 48)),
        seed=int(config.get("seed", bundle.seed)),
    )
    model.load_state_arrays(data, prefix="param_")
    optimizer = AdamOptimizer(model.params, float(config.get("learning_rate", 0.01)))
    if any(name.startswith("adam_") for name in data):
        optimizer.load_state_arrays(data, model.params, prefix="adam_")
    expected_checksum = metadata.get("parameter_checksum")
    if expected_checksum is not None and model.parameter_checksum() != expected_checksum:
        raise ValueError("checkpoint parameter checksum does not match its metadata")
    return model, optimizer, metadata


def write_run_index(
    root: str | Path,
    *,
    run_summaries: Sequence[Mapping[str, Any]],
    dataset_summary: Mapping[str, Any],
    recommendation: Mapping[str, Any] | None = None,
) -> Path:
    index = {
        "schema_version": SCHEMA_VERSION,
        "dataset": dict(dataset_summary),
        "runs": {
            summary["run_id"]: {
                "kind": summary["kind"],
                "summary_file": f"runs/{summary['run_id']}/summary.json",
                "metrics_file": f"runs/{summary['run_id']}/metrics.json",
            }
            for summary in run_summaries
        },
        "recommendation_file": "recommendation.json" if recommendation else None,
    }
    return write_json(Path(root) / "index.json", index)
