"""Training, hard-negative mining and deterministic model selection."""

from __future__ import annotations

import math
from collections import Counter
from typing import Any

import numpy as np

from .model import (
    AdamState,
    DualTowerEncoder,
    masked_info_nce,
    tower_backward,
    tower_forward,
)
from .pairs import CONFUSION_TYPES
from .utils import safe_float


def _entry_index(entries: list[dict[str, Any]]) -> dict[str, int]:
    return {row["entry_id"]: index for index, row in enumerate(entries)}


def _masks_for_paragraphs(
    paragraphs: list[dict[str, Any]],
    entry_index: dict[str, int],
    entry_count: int,
) -> tuple[np.ndarray, np.ndarray]:
    allowed = np.ones((len(paragraphs), entry_count), dtype=bool)
    positive_mask = np.zeros((len(paragraphs), entry_count), dtype=bool)
    for row, paragraph in enumerate(paragraphs):
        for related_id in paragraph["related_entry_ids"]:
            column = entry_index[related_id]
            allowed[row, column] = True
            positive_mask[row, column] = True
    return allowed, positive_mask


def _confusion_category(
    paragraph: dict[str, Any],
    entry: dict[str, Any],
) -> str:
    if entry["entry_type"] != "event":
        return "background"
    if (
        entry["place_id"] == paragraph["place_id"]
        and entry["person_id"] != paragraph["person_id"]
    ):
        return "same_place_diff_person"
    if (
        entry["person_id"] == paragraph["person_id"]
        and entry["event_id"] != paragraph["event_id"]
    ):
        return "same_person_diff_event"
    return "background"


def _apply_pseudo_negative_threshold(
    paragraph_embeddings: np.ndarray,
    entry_embeddings: np.ndarray,
    paragraphs: list[dict[str, Any]],
    entry_index: dict[str, int],
    threshold: float,
    allowed: np.ndarray,
) -> tuple[np.ndarray, int, int, list[float], list[float]]:
    """Exclude generator pseudo-negatives and audit those above the threshold."""

    filtered = allowed.copy()
    excluded_count = 0
    above_threshold_count = 0
    excluded_scores: list[float] = []
    above_threshold_scores: list[float] = []
    for row, paragraph in enumerate(paragraphs):
        for pseudo_id in paragraph["generator_pseudo_negative_entry_ids"]:
            column = entry_index[pseudo_id]
            similarity = float(paragraph_embeddings[row] @ entry_embeddings[column])
            # A generator-marked duplicate is never a trustworthy negative. The
            # threshold additionally records how often it would have been a
            # confident false negative had the flag been unavailable.
            filtered[row, column] = False
            excluded_count += 1
            excluded_scores.append(similarity)
            if similarity >= threshold:
                above_threshold_count += 1
                above_threshold_scores.append(similarity)
    return (
        filtered,
        excluded_count,
        above_threshold_count,
        excluded_scores,
        above_threshold_scores,
    )


def mine_hard_negatives(
    paragraph_embeddings: np.ndarray,
    entry_embeddings: np.ndarray,
    positive_mask: np.ndarray,
    allowed: np.ndarray,
    paragraphs: list[dict[str, Any]],
    entries: list[dict[str, Any]],
    count: int,
) -> tuple[np.ndarray, np.ndarray, dict[str, Any], np.ndarray]:
    """Select the most similar allowed non-related entry for every anchor."""

    similarities = paragraph_embeddings @ entry_embeddings.T
    negative_mask = allowed & ~positive_mask
    hard_columns = np.full((len(positive_mask), count), -1, dtype=np.int64)
    hard_similarities = np.full((len(positive_mask), count), np.nan, dtype=np.float64)
    type_counts: Counter[str] = Counter()
    anchors_by_type: Counter[str] = Counter()
    seen_hard_ids: set[str] = set()
    for row in range(len(positive_mask)):
        candidates = np.flatnonzero(negative_mask[row])
        if candidates.size == 0:
            continue
        # lexsort's final key is primary: similarity desc, then column id asc.
        order = np.lexsort((candidates, -similarities[row, candidates]))
        chosen = candidates[order[:count]]
        hard_columns[row, : len(chosen)] = chosen
        hard_similarities[row, : len(chosen)] = similarities[row, chosen]
        row_types: set[str] = set()
        for column in chosen:
            category = _confusion_category(paragraphs[row], entries[int(column)])
            type_counts[category] += 1
            row_types.add(category)
            seen_hard_ids.add(entries[int(column)]["entry_id"])
        for category in row_types:
            anchors_by_type[category] += 1
    selected_count = int(np.sum(hard_columns >= 0))
    shares = {
        category: safe_float(type_counts[category] / selected_count) if selected_count else 0.0
        for category in ("same_place_diff_person", "same_person_diff_event", "background")
    }
    stats = {
        "selected_count": selected_count,
        "selected_counts": dict(sorted(type_counts.items())),
        "selected_shares": shares,
        "anchors_with_type": dict(sorted(anchors_by_type.items())),
        "unique_entry_count": len(seen_hard_ids),
        "mean_hard_negative_similarity": safe_float(
            float(np.nanmean(hard_similarities)) if selected_count else 0.0
        ),
    }
    return hard_columns, hard_similarities, stats, similarities


def train_configuration(
    config: dict[str, Any],
    dimension: int,
    temperature: float,
    train_paragraphs: list[dict[str, Any]],
    val_paragraphs: list[dict[str, Any]],
    entries: list[dict[str, Any]],
    paragraph_token_rows: list[dict[str, Any]],
    entry_token_rows: list[dict[str, Any]],
    vocab: list[str],
) -> tuple[DualTowerEncoder, list[dict[str, Any]]]:
    """Train one (dimension, temperature) pair and return its per-epoch history."""

    training_cfg = config["training"]
    max_length = int(config["data"]["max_length"])
    seed = int(config["seed"])
    entry_index = _entry_index(entries)
    paragraph_index = {
        row["paragraph_id"]: index for index, row in enumerate(paragraph_token_rows)
    }
    train_ids = [row["paragraph_id"] for row in train_paragraphs]
    train_rows = [paragraph_token_rows[paragraph_index[pid]] for pid in train_ids]
    val_rows = [paragraph_token_rows[paragraph_index[row["paragraph_id"]]] for row in val_paragraphs]
    entry_ids_np = np.asarray([row["token_ids"] for row in entry_token_rows], dtype=np.int64)
    train_token_ids = np.asarray([row["token_ids"] for row in train_rows], dtype=np.int64)
    val_token_ids = np.asarray([row["token_ids"] for row in val_rows], dtype=np.int64)
    labels_all = np.asarray([entry_index[row["primary_entry_id"]] for row in train_paragraphs], dtype=np.int64)
    allowed_all, positive_mask_all = _masks_for_paragraphs(
        train_paragraphs, entry_index, len(entries)
    )

    model = DualTowerEncoder.create(
        vocab=vocab,
        dimension=dimension,
        max_length=max_length,
        seed=seed + dimension * 1009,
        init_scale=float(training_cfg["init_scale"]),
    )
    optimizer = AdamState(
        model.params,
        learning_rate=float(training_cfg["learning_rate"]),
        weight_decay=float(training_cfg["weight_decay"]),
    )
    history: list[dict[str, Any]] = []
    batch_size = int(training_cfg["batch_size"])
    epochs = int(training_cfg["epochs"])
    hard_count = int(training_cfg["hard_negative_count"])
    hard_weight = float(training_cfg["hard_negative_weight"])
    pseudo_threshold = float(training_cfg["pseudo_negative_similarity_threshold"])

    for epoch in range(epochs):
        epoch_rng = np.random.default_rng(seed + dimension * 31 + epoch * 7919)
        order = epoch_rng.permutation(len(train_paragraphs))
        loss_standard_sum = 0.0
        loss_reweighted_sum = 0.0
        sample_count = 0
        positive_similarity_sum = 0.0
        epoch_type_counts: Counter[str] = Counter()
        epoch_type_anchors: Counter[str] = Counter()
        epoch_hard_selected = 0
        epoch_pseudo_filtered = 0
        epoch_pseudo_above_threshold = 0
        epoch_pseudo_scores: list[float] = []
        epoch_pseudo_above_scores: list[float] = []
        epoch_hard_sims: list[float] = []

        for start in range(0, len(order), batch_size):
            batch_indices = np.asarray(order[start : start + batch_size], dtype=np.int64)
            batch_paragraphs = [train_paragraphs[int(index)] for index in batch_indices]
            paragraph_ids = train_token_ids[batch_indices]
            paragraph_embeddings, paragraph_cache = tower_forward(
                model.params, "paragraph", paragraph_ids, model.position_encoding, model.pad_id
            )
            entry_embeddings, entry_cache = tower_forward(
                model.params, "entry", entry_ids_np, model.position_encoding, model.pad_id
            )
            labels = labels_all[batch_indices]
            positive_mask = positive_mask_all[batch_indices]
            (
                allowed,
                pseudo_filtered,
                pseudo_above_threshold,
                pseudo_scores,
                pseudo_above_scores,
            ) = _apply_pseudo_negative_threshold(
                paragraph_embeddings,
                entry_embeddings,
                batch_paragraphs,
                entry_index,
                pseudo_threshold,
                allowed_all[batch_indices],
            )
            epoch_pseudo_filtered += pseudo_filtered
            epoch_pseudo_above_threshold += pseudo_above_threshold
            epoch_pseudo_scores.extend(pseudo_scores)
            epoch_pseudo_above_scores.extend(pseudo_above_scores)

            hard_columns, hard_sims, hard_stats, _ = mine_hard_negatives(
                paragraph_embeddings,
                entry_embeddings,
                positive_mask,
                allowed,
                batch_paragraphs,
                entries,
                hard_count,
            )
            epoch_hard_selected += hard_stats["selected_count"]
            for category, value in hard_stats["selected_counts"].items():
                epoch_type_counts[category] += value
            for category, value in hard_stats["anchors_with_type"].items():
                epoch_type_anchors[category] += value
            valid_hard_similarities = hard_sims[np.isfinite(hard_sims)]
            epoch_hard_sims.extend(valid_hard_similarities.tolist())

            logit_adjustment = np.zeros_like(hard_columns, dtype=np.float64)
            selected_hard = hard_columns >= 0
            logit_adjustment[selected_hard] = math.log(hard_weight)
            adjustment = np.zeros((len(labels), len(entries)), dtype=np.float64)
            rows = np.repeat(np.arange(len(labels), dtype=np.int64), hard_columns.shape[1])
            adjustment[rows[selected_hard.ravel()], hard_columns[selected_hard]] = logit_adjustment[selected_hard]

            standard = masked_info_nce(
                paragraph_embeddings,
                entry_embeddings,
                positive_mask,
                allowed,
                temperature,
                logit_adjustment=None,
                need_gradients=False,
            )
            reweighted = masked_info_nce(
                paragraph_embeddings,
                entry_embeddings,
                positive_mask,
                allowed,
                temperature,
                logit_adjustment=adjustment,
                need_gradients=True,
            )
            grad_paragraph, grad_entry = blocked_tower_backward(
                model,
                paragraph_cache,
                entry_cache,
                reweighted["grad_paragraph_embeddings"],
                reweighted["grad_entry_embeddings"],
            )
            optimizer.update(model.params, {**grad_paragraph, **grad_entry}, float(training_cfg["grad_clip"]))

            batch_n = len(batch_indices)
            loss_standard_sum += standard["loss"] * batch_n
            loss_reweighted_sum += reweighted["loss"] * batch_n
            positive_similarity_sum += float(
                np.sum(
                    paragraph_embeddings[np.arange(batch_n), :]
                    * entry_embeddings[labels, :]
                )
            )
            sample_count += batch_n

        selected_total = epoch_hard_selected
        shares = {
            category: safe_float(epoch_type_counts[category] / selected_total)
            if selected_total
            else 0.0
            for category in (*CONFUSION_TYPES, "background")
        }
        history.append(
            {
                "epoch": epoch + 1,
                "loss": safe_float(loss_reweighted_sum / max(sample_count, 1)),
                "loss_before_reweight": safe_float(loss_standard_sum / max(sample_count, 1)),
                "loss_after_reweight": safe_float(loss_reweighted_sum / max(sample_count, 1)),
                "loss_change": safe_float(
                    (loss_reweighted_sum - loss_standard_sum) / max(sample_count, 1)
                ),
                "positive_mean_similarity": safe_float(
                    positive_similarity_sum / max(sample_count, 1)
                ),
                "hard_negative_stats": {
                    "selected_count": selected_total,
                    "selected_counts": dict(sorted(epoch_type_counts.items())),
                    "selected_shares": shares,
                    "anchors_with_type": dict(sorted(epoch_type_anchors.items())),
                    "mean_similarity": safe_float(
                        float(np.mean(epoch_hard_sims)) if epoch_hard_sims else 0.0
                    ),
                    "pseudo_negative_threshold": pseudo_threshold,
                    "pseudo_negative_pairs_filtered": epoch_pseudo_filtered,
                    "pseudo_negative_pairs_above_threshold": epoch_pseudo_above_threshold,
                    "pseudo_negative_mean_similarity_when_filtered": safe_float(
                        float(np.mean(epoch_pseudo_scores)) if epoch_pseudo_scores else 0.0
                    ),
                    "pseudo_negative_mean_similarity_above_threshold": safe_float(
                        float(np.mean(epoch_pseudo_above_scores))
                        if epoch_pseudo_above_scores
                        else 0.0
                    ),
                },
                "trainable_parameter_count": int(
                    sum(array.size for array in model.params.values())
                ),
            }
        )

    # Compute terminal representations once for validation; this is not part of
    # the training loss but keeps model selection explicit and auditable.
    val_metrics = evaluate_retrieval(
        model,
        val_paragraphs,
        entries,
        val_token_ids,
        entry_ids_np,
        pseudo_threshold=pseudo_threshold,
    )
    for row in history:
        row["validation"] = val_metrics
    return model, history


def blocked_tower_backward(
    model: DualTowerEncoder,
    paragraph_cache: dict[str, Any],
    entry_cache: dict[str, Any],
    grad_paragraph_embeddings: np.ndarray,
    grad_entry_embeddings: np.ndarray,
) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray]]:
    grad_paragraph = tower_backward(
        model.params,
        "paragraph",
        paragraph_cache,
        grad_paragraph_embeddings,
        model.pad_id,
    )
    grad_entry = tower_backward(
        model.params,
        "entry",
        entry_cache,
        grad_entry_embeddings,
        model.pad_id,
    )
    return grad_paragraph, grad_entry


def evaluate_retrieval(
    model: DualTowerEncoder,
    paragraphs: list[dict[str, Any]],
    entries: list[dict[str, Any]],
    paragraph_token_ids: np.ndarray,
    entry_token_ids: np.ndarray,
    pseudo_threshold: float,
) -> dict[str, Any]:
    """Event-entry retrieval accuracy with per-confusion discrimination groups."""

    paragraph_embeddings = model.encode_token_ids(paragraph_token_ids, "paragraph")
    entry_embeddings = model.encode_token_ids(entry_token_ids, "entry")
    event_columns = [
        index
        for index, row in enumerate(entries)
        if row["entry_type"] == "event" and not row.get("generator_pseudo_negative", False)
    ]
    event_ids = [entries[index]["entry_id"] for index in event_columns]
    event_index = {entry_id: position for position, entry_id in enumerate(event_ids)}
    scores = paragraph_embeddings @ entry_embeddings[event_columns].T
    all_columns = [
        index
        for index, row in enumerate(entries)
        if not row.get("generator_pseudo_negative", False)
    ]
    all_ids = [entries[index]["entry_id"] for index in all_columns]
    all_type_by_id = {
        entries[index]["entry_id"]: entries[index]["entry_type"]
        for index in all_columns
    }
    all_scores = paragraph_embeddings @ entry_embeddings[all_columns].T

    top1 = 0
    top5 = 0
    reciprocal_rank_sum = 0.0
    confusion_support: Counter[str] = Counter()
    confusion_correct: Counter[str] = Counter()
    confusion_top5: Counter[str] = Counter()
    any_related_top1 = 0
    any_related_top5 = 0
    type_top1: Counter[str] = Counter()
    type_top5: Counter[str] = Counter()
    type_samples: Counter[str] = Counter()
    rank_rows: list[dict[str, Any]] = []
    excluded_pseudo_count = 0

    for row, paragraph in enumerate(paragraphs):
        target = event_index[paragraph["primary_entry_id"]]
        # Stable ranking: score descending, catalogue position ascending.
        order = np.lexsort((np.arange(len(event_columns)), -scores[row]))
        rank = int(np.flatnonzero(order == target)[0])
        rank_rows.append(
            {
                "paragraph_id": paragraph["paragraph_id"],
                "target_entry_id": paragraph["primary_entry_id"],
                "rank": rank + 1,
                "top1": rank == 0,
                "top5": rank < 5,
                "score": safe_float(scores[row, target]),
            }
        )
        top1 += int(rank == 0)
        top5 += int(rank < 5)
        reciprocal_rank_sum += 1.0 / (rank + 1)
        all_order = np.lexsort((np.arange(len(all_columns)), -all_scores[row]))
        related_ranks = {
            related_id: int(np.flatnonzero(all_order == all_ids.index(related_id))[0]) + 1
            for related_id in paragraph["related_entry_ids"]
        }
        best_related_rank = min(related_ranks.values())
        any_related_top1 += int(best_related_rank <= 1)
        any_related_top5 += int(best_related_rank <= 5)
        for related_id, related_rank in related_ranks.items():
            related_type = all_type_by_id[related_id]
            type_samples[related_type] += 1
            type_top1[related_type] += int(related_rank <= 1)
            type_top5[related_type] += int(related_rank <= 5)

        paragraph_pseudo = paragraph.get("generator_pseudo_negative_entry_ids", [])
        if paragraph_pseudo:
            for pseudo_id in paragraph_pseudo:
                pseudo_idx = next(
                    (idx for idx, entry in enumerate(entries) if entry["entry_id"] == pseudo_id),
                    None,
                )
                if pseudo_idx is not None:
                    excluded_pseudo_count += 1

        for category in CONFUSION_TYPES:
            candidate_ranks: list[int] = []
            for position, entry_id in enumerate(event_ids):
                entry = entries[event_columns[position]]
                if category == "same_place_diff_person":
                    belongs = (
                        entry["place_id"] == paragraph["place_id"]
                        and entry["person_id"] != paragraph["person_id"]
                    )
                else:
                    belongs = (
                        entry["person_id"] == paragraph["person_id"]
                        and entry["event_id"] != paragraph["event_id"]
                    )
                if belongs:
                    candidate_ranks.append(int(np.flatnonzero(order == position)[0]))
            if candidate_ranks:
                confusion_support[category] += 1
                if rank < min(candidate_ranks):
                    confusion_correct[category] += 1
                if rank < 5 and rank < min(candidate_ranks):
                    confusion_top5[category] += 1

    metric = {
        "top1": safe_float(top1 / max(len(paragraphs), 1)),
        "top5": safe_float(top5 / max(len(paragraphs), 1)),
        "mrr": safe_float(reciprocal_rank_sum / max(len(paragraphs), 1)),
        "samples": len(paragraphs),
        "candidate_count": len(event_columns),
        "association_any_related": {
            "top1": safe_float(any_related_top1 / max(len(paragraphs), 1)),
            "top5": safe_float(any_related_top5 / max(len(paragraphs), 1)),
            "candidate_count": len(all_columns),
            "by_related_entry_type": {
                entry_type: {
                    "samples": type_samples[entry_type],
                    "top1": safe_float(type_top1[entry_type] / max(type_samples[entry_type], 1)),
                    "top5": safe_float(type_top5[entry_type] / max(type_samples[entry_type], 1)),
                }
                for entry_type in sorted(type_samples)
            },
        },
        "pseudo_negative_threshold": pseudo_threshold,
        "pseudo_negative_entries_excluded_from_ranking": excluded_pseudo_count,
        "by_confusion_type": {
            category: {
                "samples_with_candidates": confusion_support[category],
                "top1_above_all_candidates": safe_float(
                    confusion_correct[category] / max(confusion_support[category], 1)
                ),
                "top5_above_all_candidates": safe_float(
                    confusion_top5[category] / max(confusion_support[category], 1)
                ),
            }
            for category in CONFUSION_TYPES
        },
        "rank_details": rank_rows,
    }
    return metric

