from __future__ import annotations

import copy
import json
import random
from pathlib import Path
from typing import Any

import numpy as np
import torch
import torch.nn as nn

from .config import (
    DatasetConfig,
    ModelConfig,
    read_json,
    sha256_file,
    stage_config_id,
    write_json,
)
from .dataset import (
    generate_dataset,
    load_image_array,
    load_manifest,
    manifest_samples,
)
from .db import ExperimentDB
from .distillation import (
    build_student_from_state,
    evaluate_accuracy,
    train_student_with_distillation,
)
from .metrics import evaluate_single_image_latency, public_evaluation
from .model import (
    build_model,
    load_artifact,
    make_model_id,
    model_from_baseline_payload,
    preprocess_arrays,
    save_baseline_artifact,
    sidecar_meta,
)
from .quantization import (
    dequantized_state_dict,
    load_quantized_float_model,
    load_quantized_payload,
    quantize_model_weights,
    save_quantized_artifact,
)


PIPELINE_ID = "plankton-compression-v1"


def set_determinism(seed: int, *, threads: int | None = None) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    torch.use_deterministic_algorithms(True, warn_only=True)
    if threads is not None:
        torch.set_num_threads(threads)


def load_split_tensors(
    manifest: dict[str, Any],
    split_dir: str | Path,
    input_size: int,
) -> tuple[torch.Tensor, torch.Tensor]:
    samples = manifest_samples(manifest, split_dir)
    arrays = [load_image_array(sample["absolute_path"]) for sample in samples]
    images = preprocess_arrays(arrays, input_size)
    labels = torch.tensor(
        [int(sample["class_id"]) for sample in samples], dtype=torch.long
    )
    return images, labels


def manifest_storage_fields(
    manifest: dict[str, Any], split_dir: str | Path
) -> dict[str, Any]:
    manifest_path = Path(split_dir) / "manifest.json"
    return {
        "dataset_id": manifest["dataset_id"],
        "dataset_manifest_path": str(manifest_path.resolve()),
        "dataset_manifest_sha256": sha256_file(manifest_path),
        "validation_samples": int(manifest["num_samples"]),
        "validation_manifest_json": json.dumps(
            manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ),
    }


def train_baseline(
    dataset_config: DatasetConfig,
    model_config: ModelConfig,
    train_manifest: dict[str, Any],
    train_dir: str | Path,
    val_manifest: dict[str, Any],
    val_dir: str | Path,
    output_path: str | Path,
    *,
    epochs: int = 16,
    batch_size: int = 64,
    learning_rate: float = 1e-3,
    seed: int = 0,
    verbose: bool = True,
) -> tuple[nn.Module, dict[str, Any]]:
    set_determinism(seed)
    train_images, train_labels = load_split_tensors(
        train_manifest, train_dir, model_config.input_size
    )
    val_images, val_labels = load_split_tensors(
        val_manifest, val_dir, model_config.input_size
    )
    model = build_model(model_config)
    optimizer = torch.optim.AdamW(
        model.parameters(), lr=learning_rate, weight_decay=1e-4
    )
    rng = np.random.default_rng(seed)
    best_state = copy.deepcopy(model.state_dict())
    best_accuracy = -1.0
    best_epoch = 0
    history: list[dict[str, Any]] = []
    for epoch in range(1, epochs + 1):
        model.train()
        permutation = rng.permutation(len(train_images))
        total_loss = 0.0
        for start in range(0, len(train_images), batch_size):
            indices = permutation[start : start + batch_size]
            index_tensor = torch.from_numpy(indices.astype(np.int64))
            images = train_images[index_tensor]
            labels = train_labels[index_tensor]
            optimizer.zero_grad(set_to_none=True)
            logits = model(images)
            loss = nn.functional.cross_entropy(logits, labels)
            loss.backward()
            optimizer.step()
            total_loss += float(loss.item()) * len(images)
        train_loss = total_loss / len(train_images)
        val_accuracy = evaluate_accuracy(model, val_images, val_labels)
        history.append(
            {"epoch": epoch, "train_loss": train_loss, "val_accuracy": val_accuracy}
        )
        if val_accuracy > best_accuracy:
            best_accuracy = val_accuracy
            best_epoch = epoch
            best_state = copy.deepcopy(model.state_dict())
        if verbose:
            print(
                f"  baseline epoch {epoch:02d}/{epochs:02d} "
                f"loss={train_loss:.4f} val_acc={val_accuracy:.4f}"
                + (" *" if best_epoch == epoch else "")
            )

    model.load_state_dict(best_state)
    model.eval()
    final_accuracy = evaluate_accuracy(model, val_images, val_labels)
    meta = {
        "stage": "baseline",
        "seed": seed,
        "epochs": epochs,
        "batch_size": batch_size,
        "learning_rate": learning_rate,
        "weight_decay": 1e-4,
        "best_epoch": best_epoch,
        "best_val_accuracy": best_accuracy,
        "final_val_accuracy": final_accuracy,
        "history": history,
        "train_dataset_id": train_manifest["dataset_id"],
        "validation_dataset_id": val_manifest["dataset_id"],
        "train_manifest_path": str(Path(train_dir) / "manifest.json"),
        "validation_manifest_path": str(Path(val_dir) / "manifest.json"),
    }
    model_id = make_model_id(
        "baseline", {key: value.cpu() for key, value in model.state_dict().items()}
    )
    document = save_baseline_artifact(
        model, output_path, meta=meta, model_id=model_id
    )
    return model, document


def evaluate_stage(
    model: nn.Module,
    *,
    stage: str,
    model_id: str,
    model_path: str | Path,
    model_size_bytes: int,
    manifest: dict[str, Any],
    split_dir: str | Path,
    db: ExperimentDB,
    pipeline_id: str,
    extra_metrics: dict[str, Any] | None = None,
    training_history: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], int]:
    torch.set_num_threads(1)
    evaluation = evaluate_single_image_latency(model, manifest, split_dir)
    evaluation_public = public_evaluation(evaluation)
    storage = manifest_storage_fields(manifest, split_dir)
    config_id = stage_config_id(pipeline_id, stage, model_id)
    metrics_document = {
        **evaluation_public,
        "stage": stage,
        "model_id": model_id,
        "dataset_id": manifest["dataset_id"],
        "manifest_sha256": storage["dataset_manifest_sha256"],
        **(extra_metrics or {}),
    }
    record = {
        "pipeline_id": pipeline_id,
        "config_id": config_id,
        "stage": stage,
        "model_id": model_id,
        "model_path": str(Path(model_path).resolve()),
        "model_size_bytes": int(model_size_bytes),
        "dataset_id": storage["dataset_id"],
        "dataset_manifest_path": storage["dataset_manifest_path"],
        "dataset_manifest_sha256": storage["dataset_manifest_sha256"],
        "validation_samples": storage["validation_samples"],
        "accuracy": evaluation["accuracy"],
        "avg_latency_ms": evaluation["avg_latency_ms"],
        "latency_p50_ms": evaluation["latency_p50_ms"],
        "latency_p95_ms": evaluation["latency_p95_ms"],
        "latency_p99_ms": evaluation["latency_p99_ms"],
        "metrics_json": json.dumps(
            metrics_document, ensure_ascii=False, sort_keys=True
        ),
        "validation_manifest_json": storage["validation_manifest_json"],
    }
    experiment_id = db.upsert_experiment(record)
    if training_history is not None:
        db.replace_epochs(experiment_id, training_history)

    sidecar_path = Path(model_path).with_suffix(".json")
    if sidecar_path.exists():
        sidecar = read_json(sidecar_path)
        sidecar["evaluation"] = {
            **evaluation_public,
            "dataset_id": manifest["dataset_id"],
            "dataset_manifest_path": storage["dataset_manifest_path"],
            "dataset_manifest_sha256": storage["dataset_manifest_sha256"],
            "validation_samples": storage["validation_samples"],
        }
        write_json(sidecar_path, sidecar)
    return evaluation, experiment_id


def run_quantization_stage(
    baseline_path: str | Path,
    output_path: str | Path,
    manifest: dict[str, Any],
    split_dir: str | Path,
    db: ExperimentDB,
    *,
    pipeline_id: str = PIPELINE_ID,
) -> tuple[nn.Module, dict[str, Any], dict[str, Any]]:
    baseline_payload = load_artifact(baseline_path)
    baseline_model = model_from_baseline_payload(baseline_payload)
    validation_manifest_path = str((Path(split_dir) / "manifest.json").resolve())
    meta = {
        "stage": "quantized",
        "source_model_id": baseline_payload["model_id"],
        "train_dataset_id": baseline_payload["meta"].get("train_dataset_id"),
        "validation_dataset_id": manifest["dataset_id"],
        "validation_manifest_path": validation_manifest_path,
    }
    payload = quantize_model_weights(
        baseline_model,
        model_id_prefix="int8",
        source_model_id=baseline_payload["model_id"],
        meta=meta,
    )
    document = save_quantized_artifact(payload, output_path)
    quantized_model, _ = load_quantized_float_model(output_path)
    evaluation, experiment_id = evaluate_stage(
        quantized_model,
        stage="quantized",
        model_id=document["model_id"],
        model_path=output_path,
        model_size_bytes=document["artifact_size_bytes"],
        manifest=manifest,
        split_dir=split_dir,
        db=db,
        pipeline_id=pipeline_id,
        extra_metrics={
            "source_model_id": baseline_payload["model_id"],
            "quantization": document["quantization"],
            "layers": document["layers"],
        },
    )
    sidecar = read_json(Path(output_path).with_suffix(".json"))
    sidecar["evaluation"] = public_evaluation(evaluation)
    write_json(Path(output_path).with_suffix(".json"), sidecar)
    return quantized_model, document, evaluation


def run_distillation_stage(
    baseline_path: str | Path,
    quantized_path: str | Path,
    output_path: str | Path,
    train_manifest: dict[str, Any],
    train_dir: str | Path,
    val_manifest: dict[str, Any],
    val_dir: str | Path,
    db: ExperimentDB,
    *,
    pipeline_id: str = PIPELINE_ID,
    epochs: int = 8,
    batch_size: int = 64,
    learning_rate: float = 5e-4,
    temperature: float = 3.0,
    soft_label_weight: float = 0.7,
    seed: int = 0,
    verbose: bool = True,
) -> tuple[nn.Module, dict[str, Any], dict[str, Any]]:
    set_determinism(seed)
    baseline_payload = load_artifact(baseline_path)
    teacher = model_from_baseline_payload(baseline_payload)
    teacher.eval()
    quantized_payload = load_quantized_payload(quantized_path)
    model_config = ModelConfig.from_dict(quantized_payload["arch"])
    initial_state = dequantized_state_dict(quantized_payload)
    student = build_student_from_state(model_config, initial_state)
    train_images, train_labels = load_split_tensors(
        train_manifest, train_dir, model_config.input_size
    )
    val_images, val_labels = load_split_tensors(
        val_manifest, val_dir, model_config.input_size
    )
    result = train_student_with_distillation(
        teacher,
        student,
        train_images,
        train_labels,
        val_images,
        val_labels,
        epochs=epochs,
        batch_size=batch_size,
        learning_rate=learning_rate,
        temperature=temperature,
        soft_label_weight=soft_label_weight,
        seed=seed,
        verbose=verbose,
    )
    best_state = result.pop("best_state_dict")
    student.load_state_dict(best_state)
    student.eval()
    meta = {
        "stage": "distilled",
        "teacher_model_id": baseline_payload["model_id"],
        "initial_student_model_id": quantized_payload["model_id"],
        "method": "knowledge_distillation_with_fake_int8_weights",
        "initial_val_accuracy": result["initial_val_accuracy"],
        "best_val_accuracy": result["best_val_accuracy"],
        "best_epoch": result["best_epoch"],
        "history": result["history"],
        "temperature": temperature,
        "soft_label_weight": soft_label_weight,
        "epochs": epochs,
        "batch_size": batch_size,
        "learning_rate": learning_rate,
    }
    payload = quantize_model_weights(
        student,
        model_id_prefix="distill-int8",
        source_model_id=quantized_payload["model_id"],
        meta=meta,
    )
    document = save_quantized_artifact(payload, output_path)
    distilled_model, _ = load_quantized_float_model(output_path)
    evaluation, experiment_id = evaluate_stage(
        distilled_model,
        stage="distilled",
        model_id=document["model_id"],
        model_path=output_path,
        model_size_bytes=document["artifact_size_bytes"],
        manifest=val_manifest,
        split_dir=val_dir,
        db=db,
        pipeline_id=pipeline_id,
        extra_metrics={
            "teacher_model_id": baseline_payload["model_id"],
            "initial_student_model_id": quantized_payload["model_id"],
            "training": {
                key: value for key, value in result.items() if key != "history"
            },
            "training_history": result["history"],
        },
        training_history=[
            {
                "epoch": item["epoch"],
                "train_loss": item["train_loss"],
                "val_accuracy": item["val_accuracy"],
                "extra": {
                    "temperature": item["temperature"],
                    "soft_label_weight": item["soft_label_weight"],
                },
            }
            for item in result["history"]
        ],
    )
    sidecar = read_json(Path(output_path).with_suffix(".json"))
    sidecar["evaluation"] = public_evaluation(evaluation)
    sidecar["training"] = {
        "temperature": temperature,
        "soft_label_weight": soft_label_weight,
        "epochs": epochs,
        "history": result["history"],
    }
    write_json(Path(output_path).with_suffix(".json"), sidecar)
    return distilled_model, document, evaluation


def prepare_dataset(
    dataset_config: DatasetConfig,
    dataset_dir: str | Path,
    *,
    force: bool = True,
) -> dict[str, dict[str, Any]]:
    manifests = generate_dataset(dataset_config, dataset_dir, force=force)
    return manifests
