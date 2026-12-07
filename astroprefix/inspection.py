"""Misclassification, prefix-encoding, prediction, and influence inspection view."""

from __future__ import annotations

import hashlib
import json
import math
from collections import defaultdict
from pathlib import Path
from typing import Any

import torch

from .base_model import ensure_base_model, parameter_fingerprint
from .config import (
    CATEGORIES,
    CATEGORY_LABELS,
    dataset_path,
    read_json,
    results_dir,
    split_path,
    write_json,
)
from .dataset import prepare_dataset
from .evaluation import predict_indices, prediction_rows
from .persistence import ConfigStore
from .prefix_model import PrefixClassifier
from .tokenizer import load_tokenizer
from .training import config_id_for


def _tensor_hash(tensor: torch.Tensor) -> str:
    contiguous = tensor.detach().cpu().float().contiguous()
    digest = hashlib.sha256()
    digest.update(str(tuple(contiguous.shape)).encode("ascii"))
    digest.update(contiguous.numpy().tobytes(order="C"))
    return digest.hexdigest()


def _prefix_view(prefix: torch.Tensor) -> dict[str, Any]:
    tensor = prefix.detach().cpu().float()
    preview_rows = min(3, tensor.shape[0])
    preview_columns = min(8, tensor.shape[1])
    return {
        "shape": list(tensor.shape),
        "l2_norm": round(float(tensor.norm().item()), 6),
        "mean": round(float(tensor.mean().item()), 6),
        "std": round(float(tensor.std(unbiased=False).item()), 6),
        "sha256": _tensor_hash(tensor),
        "preview": [
            [round(float(value), 6) for value in row[:preview_columns]]
            for row in tensor[:preview_rows]
        ],
        "preview_note": (
            f"showing first {preview_rows} prefix tokens and first "
            f"{preview_columns} hidden dimensions"
        ),
    }


def _cosine(left: torch.Tensor, right: torch.Tensor) -> float:
    denominator = float(left.norm().item()) * float(right.norm().item())
    if denominator == 0.0:
        return 0.0
    return float(torch.dot(left.flatten(), right.flatten()).item() / denominator)


def _coordinate_distance(left: dict[str, Any], right: dict[str, Any]) -> float:
    ra_delta = abs(float(left["ra_deg"]) - float(right["ra_deg"]))
    ra_delta = min(ra_delta, 360.0 - ra_delta)
    dec_delta = abs(float(left["dec_deg"]) - float(right["dec_deg"]))
    return round(math.sqrt(ra_delta * ra_delta + dec_delta * dec_delta), 6)


def _load_classifier(
    seed: int,
    record: dict[str, Any],
    workspace: Path | None,
) -> PrefixClassifier:
    tokenizer = load_tokenizer(seed, workspace)
    base_model, base_manifest = ensure_base_model(seed, tokenizer, workspace)
    prefix_length = int(record["config"]["prefix_length"])
    model = PrefixClassifier(base_model, prefix_length=prefix_length)
    checkpoint = torch.load(
        ConfigStore(record["config_id"], workspace).artifact_path(
            record["artifacts"]["final_checkpoint"]
        ),
        map_location="cpu",
        weights_only=True,
    )
    model.prefix_encoder.load_state_dict(checkpoint["prefix_encoder"], strict=True)
    model.adapter.load_state_dict(checkpoint["adapter"], strict=True)
    final_fingerprint = parameter_fingerprint(base_model)
    if final_fingerprint != base_manifest["parameter_fingerprint"]:
        raise RuntimeError("Base model changed between training and inspection")
    model.eval()
    return model


def _records_for_ids(
    all_records: dict[str, dict[str, Any]],
    photo_ids: list[str],
) -> list[dict[str, Any]]:
    return [all_records[photo_id] for photo_id in photo_ids]


def build_inspection(
    seed: int,
    prefix_length: int,
    training_steps: int,
    workspace: Path | None = None,
    limit: int = 20,
    pool: str = "disagreement",
) -> dict[str, Any]:
    config_id = config_id_for(seed, prefix_length, training_steps)
    store = ConfigStore(config_id, workspace)
    record = store.load_record()
    if record is None:
        raise FileNotFoundError(
            f"No persisted record for {config_id}; run training first"
        )
    if pool not in ("disagreement", "consistent", "all"):
        raise ValueError("pool must be disagreement, consistent, or all")

    tokenizer = load_tokenizer(seed, workspace)
    all_records = {
        item["photo_id"]: item
        for item in (
            json.loads(line)
            for line in dataset_path(seed, workspace)
            .read_text(encoding="utf-8")
            .splitlines()
            if line.strip()
        )
    }
    split_manifest = read_json(split_path(seed, workspace))
    validation_records = _records_for_ids(
        all_records, split_manifest["validation"]["photo_ids"]
    )
    train_records = _records_for_ids(
        all_records, split_manifest["train"]["photo_ids"]
    )
    validation_dataset = prepare_dataset(validation_records, tokenizer)
    train_dataset = prepare_dataset(train_records, tokenizer)
    model = _load_classifier(seed, record, workspace)

    validation_prediction = predict_indices(
        model, validation_dataset, list(range(len(validation_dataset)))
    )
    rows = prediction_rows(
        validation_records,
        validation_prediction["predictions"],
        validation_prediction["probabilities"],
    )
    selected_rows: list[dict[str, Any]] = []
    for index, row in enumerate(rows):
        if pool != "all":
            expected = pool == "disagreement"
            if bool(row["disagreement_label"]) != expected:
                continue
        if row["correct"]:
            continue
        selected_rows.append({**row, "index": index})

    train_prediction = predict_indices(
        model, train_dataset, list(range(len(train_dataset)))
    )
    train_prefixes = train_prediction["prefixes"]
    val_prefixes = validation_prediction["prefixes"]

    candidates_by_pair: dict[tuple[str, str], list[int]] = defaultdict(list)
    for train_index, train_record in enumerate(train_records):
        if not train_record["disagreement_label"]:
            continue
        actual = train_record["hidden_class"]
        for category in CATEGORIES:
            if actual != category:
                candidates_by_pair[(actual, category)].append(train_index)
                candidates_by_pair[(category, actual)].append(train_index)

    misclassifications: list[dict[str, Any]] = []
    for row in selected_rows:
        val_index = row.pop("index")
        target_record = validation_records[val_index]
        target_prefix = val_prefixes[val_index]
        actual = row["actual_class"]
        predicted = row["predicted_class"]
        candidate_indices = candidates_by_pair.get((actual, predicted), [])
        scored: list[tuple[tuple[Any, ...], int, float, str]] = []
        for train_index in candidate_indices:
            candidate = train_records[train_index]
            prefix_cosine = _cosine(target_prefix, train_prefixes[train_index])
            same_region = candidate["sky_region"] == target_record["sky_region"]
            same_site = candidate["site_code"] == target_record["site_code"]
            pair_match = candidate["confusion_pair"] in (
                f"{actual}__{predicted}",
                f"{predicted}__{actual}",
            )
            distance = _coordinate_distance(target_record, candidate)
            if same_region:
                reason = "same_sky_region"
            elif pair_match:
                reason = "same_confusion_pair"
            elif same_site:
                reason = "same_site"
            else:
                reason = "class_pair_only"
            scored.append(
                (
                    (
                        same_region,
                        pair_match,
                        same_site,
                        prefix_cosine,
                        -distance,
                    ),
                    train_index,
                    prefix_cosine,
                    reason,
                )
            )
        scored.sort(key=lambda item: item[0], reverse=True)
        influences = []
        for _, train_index, prefix_cosine, reason in scored[:6]:
            candidate = train_records[train_index]
            influences.append(
                {
                    "photo_id": candidate["photo_id"],
                    "hidden_class": candidate["hidden_class"],
                    "hidden_display": CATEGORY_LABELS[candidate["hidden_class"]],
                    "confusion_pair": candidate["confusion_pair"],
                    "sky_region": candidate["sky_region"],
                    "coordinate_distance_deg": _coordinate_distance(
                        target_record, candidate
                    ),
                    "disagreement_degree": candidate["disagreement_degree"],
                    "volunteer_annotations": candidate["volunteer_annotations"],
                    "volunteer_vote_counts": candidate["volunteer_vote_counts"],
                    "prefix_cosine_similarity": round(prefix_cosine, 6),
                    "match_reason": reason,
                }
            )
        misclassifications.append(
            {
                **row,
                "sky_region": target_record["sky_region"],
                "site_code": target_record["site_code"],
                "site_name": target_record["site_name"],
                "ra_deg": target_record["ra_deg"],
                "dec_deg": target_record["dec_deg"],
                "confusion_direction": f"{actual}->{predicted}",
                "prefix_encoding": _prefix_view(target_prefix),
                "training_influences": influences,
            }
        )

    bounded = misclassifications if limit <= 0 else misclassifications[:limit]
    region_groups: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for item in misclassifications:
        region_groups[
            (
                item["sky_region"],
                item["actual_class"],
                item["predicted_class"],
            )
        ].append(item)
    region_confusions = []
    for (region, actual, predicted), items in sorted(region_groups.items()):
        region_confusions.append(
            {
                "sky_region": region,
                "actual_class": actual,
                "predicted_class": predicted,
                "confusion_direction": f"{actual}->{predicted}",
                "misclassification_count": len(items),
                "photo_ids": [item["photo_id"] for item in items],
                "mean_disagreement_degree": round(
                    sum(item["disagreement_degree"] for item in items) / len(items),
                    6,
                ),
            }
        )

    return {
        "config_id": config_id,
        "config": record["config"],
        "split_id": split_manifest["split_id"],
        "pool_filter": pool,
        "selection_rule": "incorrect held-out predictions only",
        "available_misclassification_count": len(misclassifications),
        "displayed_misclassification_count": len(bounded),
        "region_confusion_count": len(region_confusions),
        "region_confusions": region_confusions,
        "misclassifications": bounded,
        "influence_method": {
            "candidate_pool": "training disagreement records involving actual or predicted class",
            "ranking": (
                "same sky region first, then same confusion pair, same site, "
                "prefix cosine similarity, and coordinate proximity"
            ),
            "interpretation": (
                "These are annotation-level influence candidates for manual review, "
                "not claimed gradient-level causal attributions."
            ),
        },
        "full_prefix_archive": record["artifacts"]["validation_prefixes"],
    }


def write_inspection(
    seed: int,
    prefix_length: int,
    training_steps: int,
    workspace: Path | None = None,
    limit: int = 20,
    pool: str = "disagreement",
) -> tuple[dict[str, Any], Path]:
    view = build_inspection(
        seed=seed,
        prefix_length=prefix_length,
        training_steps=training_steps,
        workspace=workspace,
        limit=limit,
        pool=pool,
    )
    path = results_dir(workspace) / "inspections" / f"{view['config_id']}.json"
    write_json(path, view)
    return view, path

