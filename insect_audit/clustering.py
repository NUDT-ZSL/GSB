"""Unmatched-box similarity, deterministic clustering, and attribution."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from typing import Any

import numpy as np

from .config import AnalysisConfig
from .geometry import box_iou, normalized_box
from .models import Box, Dataset


def _category_support(
    dataset: Dataset, confusion_pairs: list[dict[str, Any]]
) -> tuple[Counter[tuple[str, str]], Counter[tuple[str, str]]]:
    cooccurrence: Counter[tuple[str, str]] = Counter()
    for photo_id in dataset.loaded_photo_ids:
        labels = sorted({box.label for box in dataset.boxes_by_photo[photo_id]})
        for first_index, first in enumerate(labels):
            for second in labels[first_index:]:
                cooccurrence[(first, second)] += 1
    confusion: Counter[tuple[str, str]] = Counter()
    for item in confusion_pairs:
        pair = tuple(sorted((item["baseline_label"], item["peer_label"])))
        confusion[pair] += 1
    return cooccurrence, confusion


def _category_similarity(
    first: str,
    second: str,
    cooccurrence: Counter[tuple[str, str]],
    confusion: Counter[tuple[str, str]],
) -> float:
    if first == second:
        return 1.0
    pair = tuple(sorted((first, second)))
    cooccurrence_score = min(cooccurrence.get(pair, 0) / 2.0, 1.0)
    confusion_score = min(confusion.get(pair, 0) / 3.0, 1.0)
    return min(0.95, 0.10 + 0.35 * cooccurrence_score + 0.55 * confusion_score)


def _similarity(
    first: dict[str, Any],
    second: dict[str, Any],
    weights: dict[str, float],
    cooccurrence: Counter[tuple[str, str]],
    confusion: Counter[tuple[str, str]],
) -> float:
    if not (
        set(first.get("_signatures", []))
        & set(second.get("_signatures", []))
    ):
        return 0.0
    first_geometry = first["_geometry"]
    second_geometry = second["_geometry"]
    position_distance = (
        (first_geometry["center_x"] - second_geometry["center_x"]) ** 2
        + (first_geometry["center_y"] - second_geometry["center_y"]) ** 2
    )
    position_similarity = math.exp(-position_distance / (2.0 * 0.16**2))
    size_distance = (
        (first_geometry["width"] - second_geometry["width"]) ** 2
        + (first_geometry["height"] - second_geometry["height"]) ** 2
    )
    size_similarity = math.exp(-size_distance / (2.0 * 0.10**2))
    aspect_distance = (first_geometry["log_aspect"] - second_geometry["log_aspect"]) ** 2
    aspect_similarity = math.exp(-aspect_distance / (2.0 * 0.30**2))
    category_similarity = _category_similarity(
        first["label"], second["label"], cooccurrence, confusion
    )
    return min(
        1.0,
        weights["position"] * position_similarity
        + weights["size"] * size_similarity
        + weights["aspect"] * aspect_similarity
        + weights["category"] * category_similarity,
    )


def _dbscan(similarity: np.ndarray, eps: float, min_samples: int) -> list[int]:
    """Deterministic density-based clustering; noise remains label -1."""

    size = int(similarity.shape[0])
    labels = [-1] * size
    visited = [False] * size
    cluster_id = 0
    for point in range(size):
        if visited[point]:
            continue
        visited[point] = True
        neighbors = [
            other
            for other in range(size)
            if other != point and float(similarity[point, other]) + 1e-12 >= eps
        ]
        if len(neighbors) < min_samples:
            continue
        labels[point] = cluster_id
        queue = list(neighbors)
        queued = set(neighbors)
        cursor = 0
        while cursor < len(queue):
            current = queue[cursor]
            cursor += 1
            if not visited[current]:
                visited[current] = True
                current_neighbors = [
                    other
                    for other in range(size)
                    if other != current
                    and float(similarity[current, other]) + 1e-12 >= eps
                ]
                if len(current_neighbors) >= min_samples:
                    for other in current_neighbors:
                        if other not in queued:
                            queue.append(other)
                            queued.add(other)
            if labels[current] == -1:
                labels[current] = cluster_id
        cluster_id += 1
    return labels


def cluster_unmatched_boxes(
    dataset: Dataset,
    unmatched_nodes: list[dict[str, Any]],
    confusion_pairs: list[dict[str, Any]],
    config: AnalysisConfig,
) -> list[dict[str, Any]]:
    """Cluster unique unmatched boxes and attribute systematic vs isolated errors."""

    weights = config.normalized_weights()
    cooccurrence, confusion = _category_support(dataset, confusion_pairs)
    nodes: dict[str, dict[str, Any]] = {}
    for item in unmatched_nodes:
        box = item["_box"]
        photo = dataset.photos[box.photo_id]
        existing = nodes.get(box.box_id)
        is_new = existing is None
        if is_new:
            existing = {
                "box_id": box.box_id,
                "photo_id": box.photo_id,
                "annotator_id": box.annotator_id,
                "label": box.label,
                "x1": box.x1,
                "y1": box.y1,
                "x2": box.x2,
                "y2": box.y2,
                "_geometry": normalized_box(box, photo.width, photo.height),
                "_box": box,
                "contexts": [],
            }
            nodes[box.box_id] = existing
        context = {
            "baseline_annotator": item["baseline_annotator"],
            "peer_annotator": item["peer_annotator"],
            "side": item["side"],
        }
        if context not in existing["contexts"]:
            existing["contexts"].append(context)
    ordered = sorted(
        nodes.values(),
        key=lambda item: (
            item["photo_id"],
            item["annotator_id"],
            item["box_id"],
        ),
    )
    for node in ordered:
        node["_signatures"] = []
    for node in ordered:
        own_box: Box = node["_box"]
        for context in node["contexts"]:
            candidates = [
                other
                for other in ordered
                if other["photo_id"] == node["photo_id"]
                and other["box_id"] != node["box_id"]
                and {
                    (item["baseline_annotator"], item["peer_annotator"], item["side"])
                    for item in other["contexts"]
                }
                & {
                    (
                        context["baseline_annotator"],
                        context["peer_annotator"],
                        "peer" if context["side"] == "baseline" else "baseline",
                    )
                }
            ]
            matched_candidates = [
                other
                for other in candidates
                if box_iou(own_box, other["_box"]) >= 0.03
            ]
            if matched_candidates:
                for other in matched_candidates:
                    signature = (
                        "cross_side",
                        context["baseline_annotator"],
                        context["peer_annotator"],
                        *sorted((node["label"], other["label"])),
                    )
                    if signature not in node["_signatures"]:
                        node["_signatures"].append(signature)
                    if signature not in other["_signatures"]:
                        other["_signatures"].append(signature)
            elif not any(item[0] == "unpaired" for item in node["_signatures"]):
                node["_signatures"].append(
                    (
                        "unpaired",
                        context["baseline_annotator"],
                        context["peer_annotator"],
                        node["label"],
                        context["side"],
                    )
                )
    count = len(ordered)
    similarity = np.eye(count, dtype=float)
    for first in range(count):
        for second in range(first + 1, count):
            value = _similarity(ordered[first], ordered[second], weights, cooccurrence, confusion)
            similarity[first, second] = value
            similarity[second, first] = value
    labels = _dbscan(similarity, config.cluster_eps, config.cluster_min_samples)

    grouped: dict[int, list[dict[str, Any]]] = defaultdict(list)
    noise: list[dict[str, Any]] = []
    for index, label in enumerate(labels):
        if label < 0:
            noise.append(ordered[index])
        else:
            grouped[label].append(ordered[index])
    groups = list(grouped.values()) + [[node] for node in noise]

    def public_member(node: dict[str, Any]) -> dict[str, Any]:
        return {
            key: value
            for key, value in node.items()
            if not key.startswith("_")
        }

    cluster_rows: list[dict[str, Any]] = []
    for members in groups:
        members = sorted(
            members,
            key=lambda item: (
                item["photo_id"],
                item["annotator_id"],
                item["box_id"],
            ),
        )
        photo_ids = sorted({item["photo_id"] for item in members})
        annotators = sorted({item["annotator_id"] for item in members})
        labels_present = sorted({item["label"] for item in members})
        systematic = (
            len(photo_ids) >= config.cluster_min_photos and len(members) >= 2
        )
        attribution = (
            "systematic_caliber_disagreement" if systematic else "random_typo"
        )
        explanation = (
            "未匹配框在跨照片重复位置/尺寸/类别模式下成簇，判为标注口径系统性分歧，"
            "建议专家核对类群边界。"
            if systematic
            else "未匹配框缺少跨照片重复证据，判为孤立随机笔误，建议补标核验。"
        )
        contexts = sorted(
            {
                (
                    context["baseline_annotator"],
                    context["peer_annotator"],
                    context["side"],
                )
                for member in members
                for context in member["contexts"]
            }
        )
        cluster_rows.append(
            {
                "cluster_id": "",
                "attribution": attribution,
                "conclusion": explanation,
                "member_count": len(members),
                "distinct_photo_count": len(photo_ids),
                "photo_ids": photo_ids,
                "annotators": annotators,
                "class_labels": labels_present,
                "pair_contexts": [
                    {
                        "baseline_annotator": baseline,
                        "peer_annotator": peer,
                        "side": side,
                    }
                    for baseline, peer, side in contexts
                ],
                "members": [public_member(item) for item in members],
                "_sort_key": (
                    attribution,
                    photo_ids[0],
                    members[0]["annotator_id"],
                    members[0]["box_id"],
                    len(members),
                ),
            }
        )
    cluster_rows.sort(key=lambda item: item["_sort_key"])
    for index, row in enumerate(cluster_rows, start=1):
        row["cluster_id"] = f"C{index:04d}"
        del row["_sort_key"]
    return cluster_rows
