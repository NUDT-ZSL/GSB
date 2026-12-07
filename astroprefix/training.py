"""Supervised prefix/adapter training with frozen-base and version audits."""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

import numpy as np
import torch
from torch import nn

from .base_model import (
    base_artifact_paths,
    count_changed_elements,
    ensure_base_model,
    maximum_parameter_delta,
    parameter_arrays,
    parameter_fingerprint,
)
from .config import (
    APP_VERSION,
    code_fingerprint,
    dataset_manifest_path,
    dataset_path,
    project_root,
    read_json,
    results_dir,
    sha256_json,
    split_path,
    write_json,
)
from .dataset import BatchStream, prepare_dataset
from .evaluation import (
    comparison_row,
    evaluate_predictions,
    predict_indices,
    prediction_rows,
    write_predictions,
)
from .persistence import ConfigStore
from .prefix_model import (
    ClassifierConfig,
    PrefixClassifier,
    parameter_delta_norm,
    parameter_norm,
    parameter_norm_range,
    snapshot_parameters,
    state_fingerprint,
)
from .tokenizer import load_tokenizer


def config_id_for(seed: int, prefix_length: int, training_steps: int) -> str:
    return f"seed-{seed}-p{prefix_length}-s{training_steps}"


def _split_records(
    all_records: list[dict[str, Any]],
    photo_ids: list[str],
) -> list[dict[str, Any]]:
    by_id = {record["photo_id"]: record for record in all_records}
    return [by_id[photo_id] for photo_id in photo_ids]


def _relative_workspace_path(path: Path, workspace: Path | None) -> str:
    root = workspace or project_root()
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def _tensor_round_payload(
    model: PrefixClassifier,
    anchor_metadata: torch.Tensor,
) -> dict[str, Any]:
    with torch.no_grad():
        anchor_prefix = model.prefix_encoder(anchor_metadata).squeeze(0).cpu()
    adapter_state = {
        name: value.detach().cpu().clone()
        for name, value in model.adapter.state_dict().items()
    }
    return {
        "prefix_anchor": anchor_prefix,
        "adapter_state_dict": adapter_state,
    }


def _tensor_hash(tensor: torch.Tensor) -> str:
    import hashlib

    contiguous = tensor.detach().cpu().float().contiguous()
    digest = hashlib.sha256()
    digest.update(str(tuple(contiguous.shape)).encode("ascii"))
    digest.update(contiguous.numpy().tobytes(order="C"))
    return digest.hexdigest()


def _tensor_norm_range(tensors: list[torch.Tensor]) -> tuple[float, float]:
    norms = [float(tensor.norm().item()) for tensor in tensors]
    if not norms:
        return 0.0, 0.0
    return min(norms), max(norms)


def _write_round_rows(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True))
            handle.write("\n")


def _check_frozen_preflight(
    base_model: torch.nn.Module,
    manifest_base_fingerprint: str,
    checkpoint_path: Path,
) -> dict[str, Any]:
    requires_grad_parameters = [
        name
        for name, parameter in base_model.named_parameters()
        if parameter.requires_grad
    ]
    current_fingerprint = parameter_fingerprint(base_model)
    checkpoint_state = torch.load(
        checkpoint_path,
        map_location="cpu",
        weights_only=True,
    )
    mismatch_count = 0
    maximum_checkpoint_delta = 0.0
    for name, parameter in base_model.named_parameters():
        expected = checkpoint_state[name].detach().to(device="cpu")
        current = parameter.detach().to(device="cpu")
        mismatch_count += int((expected != current).sum().item())
        maximum_checkpoint_delta = max(
            maximum_checkpoint_delta,
            float((expected - current).abs().max().item()),
        )
    return {
        "base_requires_grad_parameter_count": len(requires_grad_parameters),
        "base_requires_grad_parameter_names": requires_grad_parameters,
        "base_fingerprint_before": current_fingerprint,
        "base_manifest_fingerprint": manifest_base_fingerprint,
        "base_matches_checkpoint": current_fingerprint == manifest_base_fingerprint,
        "base_checkpoint_elementwise_mismatch_count": mismatch_count,
        "base_checkpoint_max_abs_delta": maximum_checkpoint_delta,
        "frozen_preflight_passed": (
            len(requires_grad_parameters) == 0
            and current_fingerprint == manifest_base_fingerprint
            and mismatch_count == 0
        ),
    }


def train_configuration(
    seed: int,
    prefix_length: int,
    training_steps: int,
    workspace: Path | None = None,
    batch_size: int = 32,
    learning_rate: float = 0.008,
    force: bool = False,
) -> tuple[dict[str, Any], bool]:
    config_id = config_id_for(seed, prefix_length, training_steps)
    store = ConfigStore(config_id, workspace)
    existing = store.load_record()

    dataset_file = dataset_path(seed, workspace)
    split_file = split_path(seed, workspace)
    dataset_manifest = read_json(dataset_manifest_path(seed, workspace))
    split_manifest = read_json(split_file)
    tokenizer = load_tokenizer(seed, workspace)
    all_records = [
        json.loads(line)
        for line in dataset_file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    base_model, base_manifest = ensure_base_model(seed, tokenizer, workspace)

    classifier_config = ClassifierConfig(
        prefix_length=prefix_length,
        training_steps=training_steps,
        batch_size=batch_size,
        learning_rate=learning_rate,
    )
    signature_payload = {
        "app_version": APP_VERSION,
        "code_fingerprint": code_fingerprint(),
        "dataset_sha256": dataset_manifest["dataset_sha256"],
        "split_id": split_manifest["split_id"],
        "tokenizer_fingerprint": tokenizer.fingerprint,
        "base_manifest_fingerprint": base_manifest["manifest_sha256"],
        "base_parameter_fingerprint": base_manifest["parameter_fingerprint"],
        "classifier_config": classifier_config.__dict__,
        "seed": seed,
    }
    input_signature = sha256_json(signature_payload)

    if existing is not None and existing.get("input_signature") == input_signature:
        if not force:
            if not store.existing_artifacts():
                raise RuntimeError(
                    f"Existing record for {config_id} is missing artifacts; "
                    "rerun with --force."
                )
            return existing, True

    record_version = store.prepare_write(input_signature, force=force)

    random.seed(seed + prefix_length * 97 + training_steps * 13)
    np.random.seed(seed + prefix_length * 97 + training_steps * 13)
    torch.manual_seed(seed + prefix_length * 97 + training_steps * 13)
    torch.set_num_threads(1)
    torch.use_deterministic_algorithms(True)

    train_records = _split_records(all_records, split_manifest["train"]["photo_ids"])
    validation_records = _split_records(
        all_records, split_manifest["validation"]["photo_ids"]
    )
    train_dataset = prepare_dataset(train_records, tokenizer)
    validation_dataset = prepare_dataset(validation_records, tokenizer)

    model = PrefixClassifier(base_model, prefix_length=prefix_length)
    model.eval()
    checkpoint_path, _ = base_artifact_paths(seed, workspace)
    preflight = _check_frozen_preflight(
        base_model,
        base_manifest["parameter_fingerprint"],
        checkpoint_path,
    )
    if not preflight["frozen_preflight_passed"]:
        raise RuntimeError("Frozen base-model preflight check failed")

    base_snapshot = parameter_arrays(base_model)
    trainable_parameters = model.trainable_parameters()
    trainable_names = [
        name for name, parameter in model.named_parameters() if parameter.requires_grad
    ]
    base_parameter_names = [
        name
        for name, parameter in model.named_parameters()
        if not parameter.requires_grad
    ]
    optimizer = torch.optim.AdamW(
        trainable_parameters,
        lr=classifier_config.learning_rate,
        weight_decay=0.0,
    )
    loss_function = nn.CrossEntropyLoss()
    batch_stream = BatchStream(
        size=len(train_dataset),
        batch_size=classifier_config.batch_size,
        seed=seed + prefix_length * 41 + training_steps * 7,
    )

    anchor_metadata = train_dataset.metadata[:1].clone()
    anchor_record_id = train_dataset.records[0]["photo_id"]
    prefix_anchor_before = model.prefix_encoder(anchor_metadata).detach().cpu().squeeze(0)

    round_rows: list[dict[str, Any]] = []
    tensor_rounds: list[dict[str, Any]] = []
    anomalies: list[dict[str, Any]] = []
    prefix_update_steps = 0
    base_changed_any = False

    for step in range(1, training_steps + 1):
        batch_indices = batch_stream.next_batch()
        batch = train_dataset.batch(batch_indices)
        prefix_before_snapshot = snapshot_parameters(model.prefix_parameters())
        adapter_before_snapshot = snapshot_parameters(model.adapter_parameters())
        prefix_norm_before_value = parameter_norm(model.prefix_parameters())
        adapter_norm_before_value = parameter_norm(model.adapter_parameters())
        prefix_min_before, prefix_max_before = _tensor_norm_range(
            prefix_before_snapshot
        )
        adapter_min_before, adapter_max_before = _tensor_norm_range(
            adapter_before_snapshot
        )

        model.train()
        model.base_model.eval()
        optimizer.zero_grad(set_to_none=True)
        logits, _ = model(
            batch["token_ids"],
            batch["attention_mask"],
            batch["metadata"],
        )
        loss = loss_function(logits, batch["labels"])
        loss.backward()
        torch.nn.utils.clip_grad_norm_(trainable_parameters, max_norm=1.0)
        optimizer.step()
        model.eval()

        prefix_delta = parameter_delta_norm(
            prefix_before_snapshot, model.prefix_parameters()
        )
        adapter_delta = parameter_delta_norm(
            adapter_before_snapshot, model.adapter_parameters()
        )
        prefix_update_steps += int(prefix_delta > 0.0)
        if prefix_delta == 0.0:
            anomalies.append(
                {
                    "step": step,
                    "code": "prefix_parameters_not_updated",
                    "prefix_delta_norm": 0.0,
                }
            )
        if adapter_delta == 0.0:
            anomalies.append(
                {
                    "step": step,
                    "code": "adapter_parameters_not_updated",
                    "adapter_delta_norm": 0.0,
                }
            )

        base_delta = maximum_parameter_delta(base_snapshot, base_model)
        base_changed_elements = count_changed_elements(base_snapshot, base_model)
        if base_delta > 0.0 or base_changed_elements > 0:
            base_changed_any = True
            anomalies.append(
                {
                    "step": step,
                    "code": "base_parameters_modified",
                    "base_max_abs_delta": base_delta,
                    "base_changed_element_count": base_changed_elements,
                }
            )

        round_prefix = _tensor_round_payload(model, anchor_metadata)
        tensor_rounds.append(
            {
                "step": step,
                "anchor_photo_id": anchor_record_id,
                "prefix_anchor": round_prefix["prefix_anchor"],
                "adapter_state_dict": round_prefix["adapter_state_dict"],
            }
        )
        prefix_min, prefix_max = parameter_norm_range(model.prefix_parameters())
        adapter_min, adapter_max = parameter_norm_range(model.adapter_parameters())
        round_rows.append(
            {
                "step": step,
                "loss": round(float(loss.detach().item()), 6),
                "prefix_norm_before": round(prefix_norm_before_value, 6),
                "prefix_norm_after": round(parameter_norm(model.prefix_parameters()), 6),
                "prefix_parameter_norm_min": round(prefix_min, 6),
                "prefix_parameter_norm_max": round(prefix_max, 6),
                "prefix_parameter_norm_before_min": round(prefix_min_before, 6),
                "prefix_parameter_norm_before_max": round(prefix_max_before, 6),
                "prefix_delta_norm": round(prefix_delta, 6),
                "prefix_parameters_changed": prefix_delta > 0.0,
                "prefix_state_fingerprint": state_fingerprint(model.prefix_parameters()),
                "adapter_norm_after": round(
                    parameter_norm(model.adapter_parameters()), 6
                ),
                "adapter_norm_before": round(adapter_norm_before_value, 6),
                "adapter_parameter_norm_min": round(adapter_min, 6),
                "adapter_parameter_norm_max": round(adapter_max, 6),
                "adapter_parameter_norm_before_min": round(adapter_min_before, 6),
                "adapter_parameter_norm_before_max": round(adapter_max_before, 6),
                "adapter_delta_norm": round(adapter_delta, 6),
                "adapter_parameters_changed": adapter_delta > 0.0,
                "base_max_abs_delta": base_delta,
                "base_changed_element_count": base_changed_elements,
                "prefix_anchor_norm": round(
                    float(round_prefix["prefix_anchor"].norm().item()), 6
                ),
                "prefix_anchor_sha256": _tensor_hash(
                    round_prefix["prefix_anchor"]
                ),
            }
        )

    final_base_fingerprint = parameter_fingerprint(base_model)
    final_base_delta = maximum_parameter_delta(base_snapshot, base_model)
    final_base_changed_elements = count_changed_elements(base_snapshot, base_model)
    base_unchanged = (
        not base_changed_any
        and final_base_delta == 0.0
        and final_base_changed_elements == 0
        and final_base_fingerprint == base_manifest["parameter_fingerprint"]
    )

    validation_indices = list(range(len(validation_dataset)))
    predicted = predict_indices(model, validation_dataset, validation_indices)
    metrics = evaluate_predictions(
        validation_records,
        predicted["predictions"],
        predicted["probabilities"],
    )
    rows = prediction_rows(
        validation_records,
        predicted["predictions"],
        predicted["probabilities"],
    )

    row = comparison_row(
        config_id=config_id,
        prefix_length=prefix_length,
        training_steps=training_steps,
        metrics=metrics,
        base_unchanged=base_unchanged,
        anomaly_count=len(anomalies),
        prefix_update_steps=prefix_update_steps,
    )

    checkpoint_path = store.artifact_path("final_checkpoint.pt")
    torch.save(
        {
            "prefix_encoder": {
                name: value.detach().cpu()
                for name, value in model.prefix_encoder.state_dict().items()
            },
            "adapter": {
                name: value.detach().cpu()
                for name, value in model.adapter.state_dict().items()
            },
            "prefix_length": prefix_length,
            "training_steps": training_steps,
            "config_id": config_id,
            "base_parameter_fingerprint": final_base_fingerprint,
        },
        checkpoint_path,
    )
    torch.save(
        {
            "anchor_photo_id": anchor_record_id,
            "rounds": tensor_rounds,
        },
        store.artifact_path("rounds.pt"),
    )
    _write_round_rows(store.artifact_path("rounds.jsonl"), round_rows)
    write_json(store.artifact_path("metrics.json"), metrics)
    write_json(store.artifact_path("comparison_row.json"), row)
    write_predictions(store.artifact_path("validation_predictions.jsonl"), rows)
    torch.save(
        {
            "photo_ids": [record["photo_id"] for record in validation_records],
            "prefixes": predicted["prefixes"],
            "prefix_length": prefix_length,
        },
        store.artifact_path("validation_prefixes.pt"),
    )

    record = {
        "config_id": config_id,
        "record_version": record_version,
        "config": {
            "seed": seed,
            "prefix_length": prefix_length,
            "training_steps": training_steps,
            "batch_size": classifier_config.batch_size,
            "learning_rate": classifier_config.learning_rate,
            "num_classes": classifier_config.num_classes,
        },
        "input_signature": input_signature,
        "signature_inputs": signature_payload,
        "split_reference": {
            "path": _relative_workspace_path(split_file, workspace),
            "split_id": split_manifest["split_id"],
            "dataset_path": _relative_workspace_path(dataset_file, workspace),
            "dataset_sha256": dataset_manifest["dataset_sha256"],
            "train_count": split_manifest["train"]["counts"]["total"],
            "validation_count": split_manifest["validation"]["counts"]["total"],
        },
        "base_model": {
            "parameter_fingerprint_before": base_manifest["parameter_fingerprint"],
            "parameter_fingerprint_after": final_base_fingerprint,
            "frozen": True,
            "base_parameter_names": base_parameter_names,
            "trainable_parameter_names": trainable_names,
            "preflight": preflight,
            "max_abs_delta_after_training": final_base_delta,
            "changed_element_count_after_training": final_base_changed_elements,
            "unchanged": base_unchanged,
        },
        "training_audit": {
            "completed_steps": training_steps,
            "prefix_update_steps": prefix_update_steps,
            "adapter_update_steps": sum(
                int(row["adapter_parameters_changed"]) for row in round_rows
            ),
            "anomaly_count": len(anomalies),
            "anomalies": anomalies,
            "prefix_anchor_photo_id": anchor_record_id,
            "initial_prefix_anchor_sha256": _tensor_hash(prefix_anchor_before),
            "final_prefix_anchor_sha256": round_rows[-1]["prefix_anchor_sha256"],
            "prefix_anchor_initial_norm": round(
                float(prefix_anchor_before.norm().item()), 6
            ),
            "prefix_anchor_final_norm": round_rows[-1]["prefix_anchor_norm"],
        },
        "comparison_row": row,
        "metrics": metrics,
        "artifacts": {
            "final_checkpoint": "final_checkpoint.pt",
            "rounds_tensor_archive": "rounds.pt",
            "rounds_log": "rounds.jsonl",
            "metrics": "metrics.json",
            "validation_predictions": "validation_predictions.jsonl",
            "validation_prefixes": "validation_prefixes.pt",
        },
    }
    saved = store.write_record(record)
    return saved, False


def training_artifact_root(workspace: Path | None = None) -> Path:
    return results_dir(workspace) / "configs"

