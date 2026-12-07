"""Photo disagreement scoring, image uncertainty, and action recommendations."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from typing import Any

from .config import AnalysisConfig
from .geometry import box_iou
from .models import Box, Dataset, Photo


def _normalized_entropy(counts: Counter[str], class_count: int) -> float:
    total = sum(counts.values())
    if total <= 1 or class_count <= 1:
        return 0.0
    entropy = 0.0
    for count in counts.values():
        if count <= 0:
            continue
        probability = count / total
        entropy -= probability * math.log2(probability)
    maximum = math.log2(class_count)
    return min(1.0, entropy / maximum) if maximum > 0 else 0.0


def appearance_uncertainty(photo: Photo, class_count: int) -> float:
    """Normalized appearance-model entropy, falling back to a stored score."""

    if photo.appearance_probabilities:
        total = sum(photo.appearance_probabilities.values())
        if total <= 0:
            return 0.0
        entropy = 0.0
        for probability in photo.appearance_probabilities.values():
            if probability <= 0:
                continue
            normalized = probability / total
            entropy -= normalized * math.log2(normalized)
        candidate_count = max(2, len(photo.appearance_probabilities), class_count)
        return min(1.0, entropy / math.log2(candidate_count))
    if photo.appearance_uncertainty is not None:
        return max(0.0, min(1.0, float(photo.appearance_uncertainty)))
    return 0.0


def annotation_category_entropy(
    boxes: list[Box],
    class_count: int,
    iou_threshold: float = 0.10,
) -> float:
    """Entropy of labels within spatially corresponding multi-annotator groups.

    Spatially disconnected insects are grouped separately before entropy is
    computed, so a photo containing several different taxa is not mistaken for
    annotator disagreement. Groups without at least two annotators carry no
    independent agreement evidence and are ignored.
    """

    if class_count <= 1 or len(boxes) < 2:
        return 0.0
    parent = list(range(len(boxes)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(first: int, second: int) -> None:
        first_root = find(first)
        second_root = find(second)
        if first_root != second_root:
            parent[max(first_root, second_root)] = min(first_root, second_root)

    for first_index, first in enumerate(boxes):
        for second_index in range(first_index + 1, len(boxes)):
            second = boxes[second_index]
            if first.annotator_id == second.annotator_id:
                continue
            if box_iou(first, second) + 1e-12 >= iou_threshold:
                union(first_index, second_index)
    groups: dict[int, list[Box]] = defaultdict(list)
    for index, box in enumerate(boxes):
        groups[find(index)].append(box)
    entropies: list[float] = []
    for group in groups.values():
        if len({box.annotator_id for box in group}) < 2:
            continue
        entropies.append(_normalized_entropy(Counter(box.label for box in group), class_count))
    if not entropies:
        return 0.0
    return sum(entropies) / len(entropies)


def build_photo_rankings(
    dataset: Dataset,
    photo_metrics: list[dict[str, Any]],
    confusion_pairs: list[dict[str, Any]],
    clusters: list[dict[str, Any]],
    config: AnalysisConfig,
) -> dict[str, Any]:
    """Combine annotation disagreement and appearance uncertainty into a rank."""

    metrics_by_photo = {
        row["photo_id"]: row for row in photo_metrics
    }
    confusion_by_photo: dict[str, Counter[tuple[str, str]]] = defaultdict(Counter)
    for item in confusion_pairs:
        confusion_by_photo[item["photo_id"]][
            (item["baseline_label"], item["peer_label"])
        ] += 1
    clusters_by_photo: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for cluster in clusters:
        for photo_id in cluster["photo_ids"]:
            clusters_by_photo[photo_id].append(cluster)

    weight_total = config.annotation_weight + config.appearance_weight
    annotation_weight = config.annotation_weight / weight_total
    appearance_weight = config.appearance_weight / weight_total
    rows: list[dict[str, Any]] = []
    for photo_id in sorted(dataset.loaded_photo_ids):
        photo = dataset.photos[photo_id]
        boxes = dataset.boxes_by_photo[photo_id]
        annotator_ids = sorted(
            set(dataset.valid_annotators_by_photo.get(photo_id, []))
            | {box.annotator_id for box in boxes}
        )
        metric = metrics_by_photo[photo_id]
        consistency = metric["consistency_rate"]
        category_entropy = annotation_category_entropy(
            boxes, len(dataset.classes), config.confusion_iou_threshold
        )
        continuity_component = 0.0 if consistency is None else 1.0 - float(consistency)
        annotation_disagreement = min(
            1.0,
            0.55 * continuity_component + 0.45 * category_entropy,
        )
        image_uncertainty = appearance_uncertainty(photo, len(dataset.classes))
        joint_score = (
            annotation_weight * annotation_disagreement
            + appearance_weight * image_uncertainty
        )

        photo_clusters = clusters_by_photo.get(photo_id, [])
        systematic_clusters = [
            cluster
            for cluster in photo_clusters
            if cluster["attribution"] == "systematic_caliber_disagreement"
        ]
        random_clusters = [
            cluster
            for cluster in photo_clusters
            if cluster["attribution"] == "random_typo"
        ]
        unmatched_ids = {
            member["box_id"]
            for cluster in photo_clusters
            for member in cluster["members"]
            if member["photo_id"] == photo_id
        }
        confusion_counts = confusion_by_photo.get(photo_id, Counter())
        triggers: list[dict[str, Any]] = []
        if len(annotator_ids) == 1:
            triggers.append(
                {
                    "source": "single_annotator",
                    "detail": "仅有一位有效标注者，无法形成独立一致性证据",
                }
            )
        for cluster in systematic_clusters:
            triggers.append(
                {
                    "source": "systematic_caliber_cluster",
                    "cluster_id": cluster["cluster_id"],
                    "detail": (
                        f"跨 {cluster['distinct_photo_count']} 张照片重复的"
                        f"{'、'.join(cluster['class_labels'])}模式"
                    ),
                }
            )
        for (baseline_label, peer_label), count in sorted(confusion_counts.items()):
            triggers.append(
                {
                    "source": "category_confusion",
                    "baseline_label": baseline_label,
                    "peer_label": peer_label,
                    "count": count,
                    "detail": f"{baseline_label} 与 {peer_label} 的重叠框类别冲突",
                }
            )
        if random_clusters:
            triggers.append(
                {
                    "source": "isolated_unmatched_boxes",
                    "cluster_ids": [cluster["cluster_id"] for cluster in random_clusters],
                    "box_count": len(unmatched_ids),
                    "detail": "存在未落入跨照片重复模式的孤立未匹配框",
                }
            )
        if consistency is not None and float(consistency) < 0.60:
            triggers.append(
                {
                    "source": "low_consistency",
                    "value": round(float(consistency), 9),
                    "detail": "匹配一致率低于 0.60",
                }
            )
        if category_entropy >= 0.50:
            triggers.append(
                {
                    "source": "high_category_entropy",
                    "value": round(category_entropy, 9),
                    "detail": "照片内标注类别分布熵较高",
                }
            )
        if image_uncertainty >= config.expert_uncertainty_threshold:
            triggers.append(
                {
                    "source": "high_appearance_uncertainty",
                    "value": round(image_uncertainty, 9),
                    "detail": "外观分类概率的归一化熵较高",
                }
            )

        expert = False
        if systematic_clusters:
            expert = True
        if (
            annotation_disagreement >= config.expert_disagreement_threshold
            and image_uncertainty >= config.expert_uncertainty_threshold
        ):
            expert = True
        if (
            len(confusion_counts) >= 2
            and annotation_disagreement >= 0.45
        ):
            expert = True
        if len(annotator_ids) == 1:
            action = "supplemental_labeling"
        elif expert:
            action = "expert_arbitration"
        elif (
            unmatched_ids
            or confusion_counts
            or category_entropy > 0
            or (consistency is not None and consistency < 1.0)
            or image_uncertainty >= config.expert_uncertainty_threshold
        ):
            action = "supplemental_labeling"
        else:
            action = "accept"
        if not triggers:
            triggers.append(
                {
                    "source": "no_material_disagreement",
                    "detail": "未触发明显分歧或外观不确定性阈值",
                }
            )
        action_labels = {
            "expert_arbitration": "专家仲裁",
            "supplemental_labeling": "补充标注",
            "accept": "可直接入库",
        }
        rows.append(
            {
                "photo_id": photo_id,
                "annotator_count": len(annotator_ids),
                "baseline_annotator": metric["baseline_annotator"],
                "consistency_rate": consistency,
                "denominator_mode": metric["denominator_mode"],
                "category_entropy": round(category_entropy, 9),
                "annotation_disagreement": round(annotation_disagreement, 9),
                "appearance_uncertainty": round(image_uncertainty, 9),
                "joint_uncertainty_score": round(joint_score, 9),
                "matched_pairs": int(metric["numerator_matched_pairs"]),
                "unmatched_box_count": len(unmatched_ids),
                "category_confusion_pair_count": sum(confusion_counts.values()),
                "systematic_cluster_ids": [
                    cluster["cluster_id"] for cluster in systematic_clusters
                ],
                "random_typo_cluster_ids": [
                    cluster["cluster_id"] for cluster in random_clusters
                ],
                "suggested_action": action,
                "suggested_action_zh": action_labels[action],
                "trigger_sources": triggers,
                "is_difficult": action != "accept",
            }
        )
    rows.sort(
        key=lambda item: (
            -item["joint_uncertainty_score"],
            0 if item["suggested_action"] == "expert_arbitration" else 1,
            item["photo_id"],
        )
    )
    for rank, row in enumerate(rows, start=1):
        row["difficulty_rank"] = rank
    difficult = [dict(row) for row in rows if row["is_difficult"]]
    return {
        "photo_rankings": rows,
        "difficult_photos": difficult,
    }
