"""End-to-end inspection orchestration and deterministic result persistence."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import math
import os

import numpy as np
from PIL import Image

from .features import TYPE_LABELS, classify_features, compute_features
from .generator import generate_sample_dataset as _generate_sample_dataset
from .mask_utils import (
    atomic_write_json,
    ensure_dir,
    mask_area_pixels,
    mask_summary,
    read_json,
    save_mask_png,
)
from .reference_check import compare_reference
from .segmentation import segment_image


SEVERITY_ORDER = {"critical": 4, "major": 3, "minor": 2, "normal": 1}
CAVITATION_TYPES = ("independent_pit", "cluster")


def generate_sample_dataset(config, output_dir=None):
    """Generate the fixed-seed benchmark images and embedded truth."""

    return _generate_sample_dataset(config, output_dir=output_dir)


def _safe_float(value):
    return round(float(value), 6)


def _mask_sha256(mask):
    return hashlib.sha256(
        np.asarray(mask, dtype=np.uint8).tobytes(order="C")
    ).hexdigest()


def _iou(first, second):
    intersection = int(np.logical_and(first, second).sum())
    union = int(np.logical_or(first, second).sum())
    return intersection / float(max(union, 1))


def _pixels_yx(mask):
    return mask_area_pixels(mask)


def _surface_coordinates(calibration, centroid_xy, area_px):
    focal_x, focal_y = [float(v) for v in calibration["focal_px"]]
    principal_x, principal_y = [
        float(v) for v in calibration["principal_point_px"]
    ]
    distance = float(calibration["distance_mm"])
    offset_x, offset_y = [float(v) for v in calibration["camera_offset_mm"]]
    surface_x = offset_x + (float(centroid_xy[0]) - principal_x) * distance / focal_x
    surface_y = offset_y + (float(centroid_xy[1]) - principal_y) * distance / focal_y
    area_mm2 = float(area_px) * (distance / focal_x) * (distance / focal_y)
    return {
        "centroid_mm": [round(surface_x, 6), round(surface_y, 6)],
        "area_mm2": round(area_mm2, 6),
        "camera_offset_mm": [offset_x, offset_y],
        "distance_mm": distance,
    }


def _align_truth(instances, truth_instances, truth_masks):
    pairs = []
    for instance_index, instance in enumerate(instances):
        for truth in truth_instances:
            overlap = _iou(instance["mask"], truth_masks[truth["truth_id"]])
            if overlap > 0:
                pairs.append(
                    (
                        float(overlap),
                        instance["local_instance_id"],
                        truth["truth_id"],
                        instance_index,
                        truth,
                    )
                )
    pairs.sort(key=lambda item: (-item[0], item[1], item[2]))
    assigned_instances = set()
    assigned_truth = set()
    matches = {}
    for overlap, local_id, truth_id, instance_index, truth in pairs:
        if overlap < 0.25:
            continue
        if instance_index in assigned_instances or truth_id in assigned_truth:
            continue
        assigned_instances.add(instance_index)
        assigned_truth.add(truth_id)
        matches[instance_index] = {
            "truth_id": truth_id,
            "physical_id": truth["physical_id"],
            "truth_kind": truth["kind"],
            "truth_cavitation_type": truth["cavitation_type"],
            "truth_degradations": truth.get("degradations", []),
            "iou": round(float(overlap), 6),
            "alignment_method": "greedy_one_to_one_max_iou",
        }

    cavitation_truth = [
        truth for truth in truth_instances if truth["kind"] == "cavitation"
    ]
    matched_cavitation_truth = {
        match["truth_id"]
        for match in matches.values()
        if match["truth_kind"] == "cavitation"
    }
    matched_cavitation_instances = sum(
        1 for match in matches.values() if match["truth_kind"] == "cavitation"
    )
    matched_indexes = {
        instance_index
        for instance_index, match in matches.items()
        if match["truth_kind"] == "cavitation"
    }
    false_positive_count = sum(
        1 for instance_index in range(len(instances)) if instance_index not in matched_indexes
    )
    ious = [
        match["iou"]
        for match in matches.values()
        if match["truth_kind"] == "cavitation"
    ]
    return matches, {
        "truth_cavitation_instance_count": len(cavitation_truth),
        "segmentation_instance_count": len(instances),
        "matched_cavitation_instance_count": int(matched_cavitation_instances),
        "matched_cavitation_truth_count": len(matched_cavitation_truth),
        "missed_cavitation_truth_ids": sorted(
            truth["truth_id"]
            for truth in cavitation_truth
            if truth["truth_id"] not in matched_cavitation_truth
        ),
        "false_positive_or_artifact_match_count": int(false_positive_count),
        "mean_matched_iou": (
            round(float(np.mean(ious)), 6) if ious else 0.0
        ),
        "alignment_threshold": 0.25,
    }


def _grade_by_ratio(ratio, config):
    severity = config["severity"]
    if ratio >= float(severity["component_critical_ratio"]):
        return "critical"
    if ratio >= float(severity["component_major_ratio"]):
        return "major"
    if ratio >= float(severity["component_minor_ratio"]):
        return "minor"
    return "normal"


def _instance_grade(area_px, area_ratio, instance_type, config):
    severity = config["severity"]
    order = {"normal": 1, "minor": 2, "major": 3, "critical": 4}
    if area_px >= int(severity["instance_critical_area_px"]):
        area_grade = "critical"
    elif area_px >= int(severity["instance_major_area_px"]):
        area_grade = "major"
    elif area_px >= int(severity["instance_minor_area_px"]):
        area_grade = "minor"
    else:
        area_grade = "normal"
    if area_ratio >= float(severity["instance_critical_ratio"]):
        ratio_grade = "critical"
    elif area_ratio >= float(severity["instance_major_ratio"]):
        ratio_grade = "major"
    elif area_ratio >= float(severity["instance_minor_ratio"]):
        ratio_grade = "minor"
    else:
        ratio_grade = "normal"
    grade = (
        area_grade
        if order[area_grade] >= order[ratio_grade]
        else ratio_grade
    )
    source = "instance_area_and_ratio_thresholds"
    if instance_type == "cluster" and grade in ("normal", "minor"):
        grade = "major" if grade == "minor" else "minor"
        source = "instance_area_ratio_with_cluster_type_upgrade"
    return {
        "grade": grade,
        "area_ratio": _safe_float(area_ratio),
        "type": instance_type,
        "rule_source": source,
        "thresholds_px": {
            "minor": int(severity["instance_minor_area_px"]),
            "major": int(severity["instance_major_area_px"]),
            "critical": int(severity["instance_critical_area_px"]),
        },
        "thresholds_ratio": {
            "minor": float(severity["instance_minor_ratio"]),
            "major": float(severity["instance_major_ratio"]),
            "critical": float(severity["instance_critical_ratio"]),
        },
        "area_grade": area_grade,
        "ratio_grade": ratio_grade,
    }


def _associate_suppressed(suppressed, instances):
    public_suppressed = []
    for item in suppressed:
        evidence_mask = item.pop("_evidence_mask", None)
        record = dict(item)
        if evidence_mask is not None and evidence_mask.any():
            evidence_summary = mask_summary(evidence_mask)
            record["evidence_summary"] = evidence_summary
            best_instance = None
            best_distance = None
            for instance in instances:
                ix, iy = instance["centroid_xy"]
                sx, sy = evidence_summary["centroid_xy"]
                distance = math.sqrt((ix - sx) ** 2 + (iy - sy) ** 2)
                overlap = int(
                    np.logical_and(evidence_mask, instance["_mask"]).sum()
                )
                if overlap > 0 or distance <= 16.0:
                    if best_instance is None or (
                        distance,
                        -overlap,
                        instance["instance_id"],
                    ) < best_distance:
                        best_instance = instance
                        best_distance = (
                            distance,
                            -overlap,
                            instance["instance_id"],
                        )
            if best_instance is not None:
                overlap = int(
                    np.logical_and(evidence_mask, best_instance["_mask"]).sum()
                )
                record["nearest_instance_id"] = best_instance["instance_id"]
                record["distance_to_instance_px"] = _safe_float(
                    best_distance[0]
                )
                record["overlap_with_instance_px"] = int(overlap)
                record["overlap_ratio_with_instance"] = _safe_float(
                    overlap / max(int(evidence_mask.sum()), 1)
                )
        public_suppressed.append(record)
    return public_suppressed


def _build_review_entries(
    instances,
    public_suppressed,
    classification_config,
):
    entries = []
    for instance in instances:
        reason_codes = []
        reason_messages = []
        if instance["confidence"] < float(
            classification_config["low_confidence_threshold"]
        ):
            reason_codes.append("low_confidence")
            reason_messages.append("类型置信度低于复核阈值")
        if instance.get("near_decision_boundary"):
            reason_codes.append("near_decision_boundary")
            reason_messages.append("形态特征贴近类型判定边界")
        if instance.get("alternative_type"):
            reason_codes.append("alternative_type_available")
            reason_messages.append("存在备选空蚀类型")
        if instance["type"] == "spall_confusion":
            reason_codes.append("possible_coating_spall_confusion")
            reason_messages.append("形态疑似涂层剥落混淆")
        if instance["evidence"]["oil_interaction"]:
            trim_ratio = instance["evidence"]["oil_trimmed_pixels_px"] / float(
                max(instance["evidence"]["original_area_px"], 1)
            )
            if (
                instance["evidence"]["trim_selection_strategy"]
                == "compact_nested_candidate"
                or trim_ratio > 0.35
            ):
                reason_codes.append("suspected_adjacent_coating_spall")
                reason_messages.append(
                    "大块邻近非空蚀区域被剔除，疑似涂层剥落相邻干扰"
                )
            else:
                reason_codes.append("suspected_oil_coverage")
                reason_messages.append("掩码形态或开运算提示油污覆盖")
        associated_suppressed = [
            item
            for item in public_suppressed
            if item.get("nearest_instance_id") == instance["instance_id"]
            and item.get("reason") == "oil_streak_elongated_no_compact_core"
        ]
        if associated_suppressed:
            reason_codes.append("suspected_oil_streak_adjacent")
            reason_messages.append("邻近候选呈细长油污形态并被抑制")
        reason_codes = sorted(set(reason_codes))
        if not reason_codes:
            continue
        evidence = {
            "area_px": instance["area_px"],
            "bbox_xyxy": instance["bbox_xyxy"],
            "centroid_xy": instance["centroid_xy"],
            "mean_contrast": instance["evidence"]["mean_contrast"],
            "max_contrast": instance["evidence"]["max_contrast"],
            "original_area_px": instance["evidence"]["original_area_px"],
            "oil_trimmed_pixels_px": instance["evidence"]["oil_trimmed_pixels_px"],
            "oil_trim_ratio": round(
                instance["evidence"]["oil_trimmed_pixels_px"]
                / float(max(instance["evidence"]["original_area_px"], 1)),
                6,
            ),
            "trim_selection_strategy": instance["evidence"][
                "trim_selection_strategy"
            ],
            "mask_sha256": instance["mask_sha256"],
        }
        entries.append(
            {
                "review_id": None,
                "instance_id": instance["instance_id"],
                "part_id": instance["part_id"],
                "view_id": instance["view_id"],
                "instance_type": instance["type"],
                "auto_grade": instance["severity"]["grade"],
                "final_grade": instance["severity"]["grade"],
                "confidence": instance["confidence"],
                "alternative_type": instance["alternative_type"],
                "trigger_reason_codes": reason_codes,
                "trigger_reason_messages": reason_messages,
                "boundary_reasons": instance["classification"]["boundary_reasons"],
                "mask_evidence": evidence,
                "feature_values": {
                    key: instance["features"][key]
                    for key in (
                        "area_px",
                        "edge_fractal_dimension",
                        "edge_roughness",
                        "radial_lobe_count",
                        "shadow_direction_gradient",
                        "shadow_gradient_energy",
                        "shadow_direction_deg",
                    )
                },
                "related_suppressed_candidates": [
                    {
                        "candidate_id": item["candidate_id"],
                        "reason": item["reason"],
                        "distance_to_instance_px": item.get(
                            "distance_to_instance_px"
                        ),
                        "overlap_with_instance_px": item.get(
                            "overlap_with_instance_px"
                        ),
                    }
                    for item in associated_suppressed
                ],
                "manual_override": {
                    "grade": None,
                    "type": None,
                    "note": None,
                    "reviewed_by": None,
                    "reviewed_at": None,
                },
                "requires_manual_adjustment": True,
                "suggested_action": "现场核对后在本清单调整类型或等级",
            }
        )
    entries.sort(key=lambda item: item["instance_id"])
    for index, entry in enumerate(entries, start=1):
        entry["review_id"] = "R%04d" % index
    return entries


def _process_view(task):
    config = task["config"]
    dataset_root = task["dataset_root"]
    view_entry = task["view_entry"]
    results_root = task["results_root"]
    dataset_view_id = view_entry["dataset_view_id"]
    part_id = view_entry["part_id"]
    view_id = view_entry["view_id"]
    namespace = "%s__%s" % (part_id, view_id)

    image_path = os.path.join(dataset_root, view_entry["image_path"])
    image = np.asarray(Image.open(image_path).convert("L"), dtype=np.uint8)
    segmentation = segment_image(image, config["segmentation"])
    candidates = segmentation["instances"]
    for index, candidate in enumerate(candidates, start=1):
        candidate["local_instance_id"] = "I%04d" % index
        candidate["instance_id"] = "%s__%s" % (namespace, candidate["local_instance_id"])

    truth_json_path = os.path.join(dataset_root, view_entry["truth_path"])
    truth_json = read_json(truth_json_path)
    truth_npz_path = os.path.join(dataset_root, truth_json["truth_mask_npz"])
    with np.load(truth_npz_path) as archive:
        truth_masks = {
            truth["truth_id"]: np.asarray(archive[truth["mask_npz_key"]], dtype=bool)
            for truth in truth_json["instances"]
        }
    matches, alignment_summary = _align_truth(
        candidates, truth_json["instances"], truth_masks
    )

    height, width = image.shape
    frame_area = float(width * height)
    enriched_instances = []
    for index, candidate in enumerate(candidates):
        mask = candidate["mask"]
        features = compute_features(image, mask)
        classification = classify_features(features, config["classification"])
        area = int(mask.sum())
        area_ratio = area / frame_area
        severity = _instance_grade(
            area, area_ratio, classification["type"], config
        )
        surface = _surface_coordinates(
            view_entry["calibration"], candidate["centroid_xy"], area
        )
        instance = {
            "instance_id": candidate["instance_id"],
            "local_instance_id": candidate["local_instance_id"],
            "id_namespace": namespace,
            "part_id": part_id,
            "view_id": view_id,
            "candidate_id": candidate["candidate_id"],
            "merged_candidate_ids": candidate.get("merged_candidate_ids", []),
            "nms_suppressed_candidate_ids": candidate.get(
                "nms_suppressed_candidates", []
            ),
            "mask_npz_key": candidate["instance_id"],
            "mask_png": "masks/%s.png" % candidate["instance_id"],
            "pixels_yx": _pixels_yx(mask),
            "bbox_xyxy": candidate["bbox_xyxy"],
            "centroid_xy": candidate["centroid_xy"],
            "area_px": area,
            "area_ratio_of_view": _safe_float(area_ratio),
            "features": features,
            "classification": classification,
            "type": classification["type"],
            "type_label_zh": TYPE_LABELS[classification["type"]],
            "confidence": classification["confidence"],
            "alternative_type": classification["alternative_type"],
            "alternative_type_label_zh": classification[
                "alternative_type_label_zh"
            ],
            "near_decision_boundary": classification["near_decision_boundary"],
            "severity": severity,
            "surface_coordinates": surface,
            "evidence": {
                "mean_contrast": _safe_float(candidate["mean_contrast"]),
                "max_contrast": _safe_float(candidate["max_contrast"]),
                "elongation": _safe_float(candidate["elongation"]),
                "fill_ratio": _safe_float(candidate["fill_ratio"]),
                "original_area_px": int(
                    candidate.get("original_area_px", candidate["area_px"])
                ),
                "oil_interaction": bool(candidate.get("oil_interaction", False)),
                "oil_trimmed_pixels_px": int(
                    candidate.get("trimmed_pixels_px", 0)
                ),
                "trim_selection_strategy": candidate.get(
                    "trim_selection_strategy", "none"
                ),
            },
            "truth_match": matches.get(index),
            "mask_sha256": _mask_sha256(mask),
            "_mask": mask,
        }
        enriched_instances.append(instance)

    public_suppressed = _associate_suppressed(
        segmentation["suppressed"], enriched_instances
    )
    review_entries = _build_review_entries(
        enriched_instances,
        public_suppressed,
        config["classification"],
    )
    reference_result = compare_reference(
        image,
        enriched_instances,
        truth_json["instances"],
        truth_masks,
        config["classification"],
        config["reference_tolerance"],
    )

    view_output_dir = ensure_dir(os.path.join(results_root, dataset_view_id))
    masks_dir = ensure_dir(os.path.join(view_output_dir, "masks"))
    label_map = np.zeros((height, width), dtype=np.uint16)
    mask_archive = {"label_map": label_map}
    for index, instance in enumerate(enriched_instances, start=1):
        label_map[instance["_mask"]] = index
        mask_archive[instance["instance_id"]] = instance["_mask"].astype(np.uint8)
        save_mask_png(
            os.path.join(masks_dir, "%s.png" % instance["instance_id"]),
            instance["_mask"],
        )
    np.savez_compressed(
        os.path.join(view_output_dir, "instance_masks.npz"), **mask_archive
    )

    serializable_instances = []
    for instance in enriched_instances:
        copy = dict(instance)
        copy.pop("_mask", None)
        serializable_instances.append(copy)
    instances_payload = {
        "schema_version": "1.0",
        "dataset_view_id": dataset_view_id,
        "part_id": part_id,
        "view_id": view_id,
        "id_namespace": namespace,
        "instance_count": len(serializable_instances),
        "instance_id_prefix": namespace,
        "mask_npz_path": "instance_masks.npz",
        "masks_png_directory": "masks",
        "instances": serializable_instances,
        "nms": {
            "raw_candidate_count": segmentation["candidate_count"],
            "prefiltered_small_candidate_count": segmentation[
                "prefiltered_small_candidate_count"
            ],
            "retained_after_nms": len(segmentation["instances"]),
            "overlap_log": segmentation["nms_logs"],
        },
        "suppressed_candidates": public_suppressed,
        "truth_alignment": alignment_summary,
    }
    instances_json_path = os.path.join(view_output_dir, "instances.json")
    atomic_write_json(instances_json_path, instances_payload)
    atomic_write_json(
        os.path.join(view_output_dir, "review_entries.json"),
        {"entries": review_entries, "entry_count": len(review_entries)},
    )
    atomic_write_json(
        os.path.join(view_output_dir, "reference_check.json"), reference_result
    )

    return {
        "dataset_view_id": dataset_view_id,
        "part_id": part_id,
        "part_name": view_entry.get("part_name", part_id),
        "view_id": view_id,
        "namespace": namespace,
        "instances": serializable_instances,
        "review_entries": review_entries,
        "reference_result": reference_result,
        "alignment": alignment_summary,
        "paths": {
            "instances_json": os.path.relpath(instances_json_path, results_root),
            "mask_npz": os.path.relpath(
                os.path.join(view_output_dir, "instance_masks.npz"), results_root
            ),
            "review_entries": os.path.relpath(
                os.path.join(view_output_dir, "review_entries.json"), results_root
            ),
            "reference_check": os.path.relpath(
                os.path.join(view_output_dir, "reference_check.json"), results_root
            ),
        },
    }


def _cross_view_groups(part_id, view_results, config):
    instances = []
    for view_result in view_results:
        instances.extend(view_result["instances"])
    eligible = [
        instance for instance in instances if instance["type"] in CAVITATION_TYPES
    ]
    eligible_by_id = {instance["instance_id"]: instance for instance in eligible}
    parent = {instance_id: instance_id for instance_id in eligible_by_id}

    def find(instance_id):
        root = instance_id
        while parent[root] != root:
            root = parent[root]
        while parent[instance_id] != instance_id:
            next_id = parent[instance_id]
            parent[instance_id] = root
            instance_id = next_id
        return root

    def union(first, second):
        first_root = find(first)
        second_root = find(second)
        if first_root != second_root:
            if first_root <= second_root:
                parent[second_root] = first_root
            else:
                parent[first_root] = second_root

    accepted_pairs = []
    rejected_pairs = []
    for first_index in range(len(eligible)):
        first = eligible[first_index]
        for second_index in range(first_index + 1, len(eligible)):
            second = eligible[second_index]
            if first["view_id"] == second["view_id"]:
                continue
            first_xy = first["surface_coordinates"]["centroid_mm"]
            second_xy = second["surface_coordinates"]["centroid_mm"]
            distance = math.sqrt(
                (first_xy[0] - second_xy[0]) ** 2
                + (first_xy[1] - second_xy[1]) ** 2
            )
            area_difference = abs(int(first["area_px"]) - int(second["area_px"]))
            relative_area_difference = area_difference / float(
                max(int(first["area_px"]), int(second["area_px"]), 1)
            )
            pair = {
                "part_id": part_id,
                "instance_ids": [first["instance_id"], second["instance_id"]],
                "view_ids": [first["view_id"], second["view_id"]],
                "surface_coordinate_difference_mm": _safe_float(distance),
                "area_difference_px": int(area_difference),
                "area_relative_difference": _safe_float(relative_area_difference),
                "first_surface_centroid_mm": first_xy,
                "second_surface_centroid_mm": second_xy,
                "thresholds": {
                    "max_surface_distance_mm": float(
                        config["cross_view"]["max_surface_distance_mm"]
                    ),
                    "max_relative_area_difference": float(
                        config["cross_view"]["max_relative_area_difference"]
                    ),
                },
            }
            is_match = (
                distance
                <= float(config["cross_view"]["max_surface_distance_mm"])
                and relative_area_difference
                <= float(
                    config["cross_view"]["max_relative_area_difference"]
                )
                and min(int(first["area_px"]), int(second["area_px"]))
                >= int(config["cross_view"]["min_match_area_px"])
            )
            if is_match:
                pair["merge_reason"] = "surface_distance_and_area_consistency"
                accepted_pairs.append(pair)
                union(first["instance_id"], second["instance_id"])
            else:
                pair["merge_reason"] = "below_match_threshold"
                rejected_pairs.append(pair)

    accepted_pairs.sort(key=lambda item: tuple(item["instance_ids"]))
    group_map = {}
    for instance in eligible:
        group_map.setdefault(find(instance["instance_id"]), []).append(instance)
    groups = []
    for members in group_map.values():
        members.sort(
            key=lambda item: (
                -int(item["area_px"]),
                item["view_id"],
                item["instance_id"],
            )
        )
        representative = members[0]
        member_ids = sorted(item["instance_id"] for item in members)
        group = {
            "group_id": None,
            "part_id": part_id,
            "member_instance_ids": member_ids,
            "member_view_ids": sorted({item["view_id"] for item in members}),
            "representative_instance_id": representative["instance_id"],
            "representative_type": representative["type"],
            "representative_grade": representative["severity"]["grade"],
            "unique_area_px": int(representative["area_px"]),
            "surface_centroid_mm": representative["surface_coordinates"][
                "centroid_mm"
            ],
            "duplicate_count_removed": len(members) - 1,
            "member_evidence": [
                {
                    "instance_id": item["instance_id"],
                    "view_id": item["view_id"],
                    "area_px": int(item["area_px"]),
                    "type": item["type"],
                    "surface_centroid_mm": item["surface_coordinates"][
                        "centroid_mm"
                    ],
                }
                for item in sorted(members, key=lambda entry: entry["instance_id"])
            ],
        }
        groups.append(group)
    groups.sort(
        key=lambda item: (
            item["surface_centroid_mm"][1],
            item["surface_centroid_mm"][0],
            item["representative_instance_id"],
        )
    )
    merge_groups = []
    merge_counter = 0
    for group in groups:
        if group["duplicate_count_removed"] <= 0:
            continue
        merge_counter += 1
        group["group_id"] = "M%04d" % merge_counter
        group_pairs = [
            pair
            for pair in accepted_pairs
            if set(pair["instance_ids"]).issubset(set(group["member_instance_ids"]))
        ]
        group["pair_evidence"] = group_pairs
        merge_groups.append(group)
    return {
        "part_id": part_id,
        "raw_cavitation_instance_count": len(eligible),
        "unique_after_merge_count": len(groups),
        "duplicate_removed_count": len(eligible) - len(groups),
        "surface_mapping": {
            "formula": (
                "surface_xy_mm = camera_offset_mm + "
                "(pixel_xy - principal_point_px) * distance_mm / focal_px"
            ),
            "distance_source": "calibration.distance_mm",
        },
        "accepted_pair_count": len(accepted_pairs),
        "accepted_pairs": accepted_pairs,
        "rejected_pair_count": len(rejected_pairs),
        "rejected_pairs": rejected_pairs,
        "merge_groups": merge_groups,
        "all_unique_groups": groups,
    }


def _part_summary(part_id, part_name, view_results, groups_result, image_area_px, config):
    groups = groups_result["all_unique_groups"]
    total_area_px = sum(group["unique_area_px"] for group in groups)
    base_ratio = total_area_px / float(max(image_area_px, 1))
    cluster_count = sum(
        1 for group in groups if group["representative_type"] == "cluster"
    )
    effective_ratio = base_ratio + cluster_count * float(
        config["severity"]["cluster_count_boost_per_cluster"]
    )
    severity_grade = _grade_by_ratio(effective_ratio, config)
    grade_distribution = {
        "normal": 0,
        "minor": 0,
        "major": 0,
        "critical": 0,
    }
    for group in groups:
        grade_distribution[group["representative_grade"]] += 1
    all_view_instance_ids = sorted(
        instance["instance_id"]
        for view_result in view_results
        for instance in view_result["instances"]
    )
    participating_instance_ids = sorted(
        instance_id
        for group in groups
        for instance_id in group["member_instance_ids"]
    )
    alignment = {
        "truth_cavitation_instance_count": sum(
            view["alignment"]["truth_cavitation_instance_count"]
            for view in view_results
        ),
        "segmentation_instance_count": sum(
            view["alignment"]["segmentation_instance_count"]
            for view in view_results
        ),
        "matched_cavitation_instance_count": sum(
            view["alignment"]["matched_cavitation_instance_count"]
            for view in view_results
        ),
        "matched_cavitation_truth_count": sum(
            view["alignment"]["matched_cavitation_truth_count"]
            for view in view_results
        ),
        "mean_matched_iou": _safe_float(
            np.mean(
                [
                    view["alignment"]["mean_matched_iou"]
                    for view in view_results
                ]
            )
        ),
    }
    return {
        "schema_version": "1.0",
        "part_id": part_id,
        "part_name": part_name,
        "view_count": len(view_results),
        "view_ids": [view["view_id"] for view in view_results],
        "raw_segmentation_instance_count": len(all_view_instance_ids),
        "cavitation_instance_count": len(groups),
        "instance_count": len(groups),
        "duplicate_instances_merged": groups_result["duplicate_removed_count"],
        "cavitation_area_px": int(total_area_px),
        "area_ratio_denominator_px": int(image_area_px),
        "area_ratio": _safe_float(base_ratio),
        "cluster_count": int(cluster_count),
        "severity_effective_area_ratio": _safe_float(effective_ratio),
        "severity": severity_grade,
        "severity_rule": (
            "base cavitation area ratio plus cluster-count boost, "
            "then configured ratio thresholds"
        ),
        "grade_distribution": grade_distribution,
        "participating_instance_ids": participating_instance_ids,
        "unique_defect_groups": [
            {
                "representative_instance_id": group["representative_instance_id"],
                "member_instance_ids": group["member_instance_ids"],
                "type": group["representative_type"],
                "grade": group["representative_grade"],
                "area_px": group["unique_area_px"],
                "surface_centroid_mm": group["surface_centroid_mm"],
            }
            for group in groups
        ],
        "truth_alignment_summary": alignment,
    }


def _review_aggregate(part_reviews):
    entries = []
    for part_id, review_entries in part_reviews:
        entries.extend(review_entries)
    entries.sort(key=lambda item: item["instance_id"])
    for index, entry in enumerate(entries, start=1):
        entry["global_review_id"] = "GR%04d" % index
    return {
        "entry_count": len(entries),
        "reason_counts": {
            code: sum(
                1
                for entry in entries
                if code in entry["trigger_reason_codes"]
            )
            for code in sorted(
                {
                    code
                    for entry in entries
                    for code in entry["trigger_reason_codes"]
                }
            )
        },
        "entries": entries,
    }


def _reference_aggregate(part_references):
    views = {}
    suspicious = []
    comparison_count = 0
    for part_id, view_id, result in part_references:
        views["%s__%s" % (part_id, view_id)] = result
        comparison_count += result["comparison_count"]
        for item in result["suspicious_list"]:
            suspicious.append(
                {
                    **item,
                    "part_id": part_id,
                    "view_id": view_id,
                }
            )
    suspicious.sort(key=lambda item: item["instance_id"])
    return {
        "reference_implementation": "truth_mask_first_principles.v1",
        "does_not_use_segmentation_process": True,
        "comparison_count": comparison_count,
        "suspicious_count": len(suspicious),
        "suspicious_list": suspicious,
        "views": views,
    }


def _canonical_fingerprint(payload):
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def inspect_dataset(config, dataset_root, output_root=None, workers=1):
    """Inspect all views, merge duplicate views, rank parts, and persist results."""

    output_root = output_root or dataset_root
    dataset_manifest_path = os.path.join(dataset_root, "dataset.json")
    dataset_manifest = read_json(dataset_manifest_path)
    results_root = ensure_dir(os.path.join(output_root, "results"))
    tasks = []
    for view_entry in dataset_manifest["views"]:
        part_lookup = next(
            part
            for part in config["parts"]
            if part["part_id"] == view_entry["part_id"]
        )
        tasks.append(
            {
                "config": config,
                "dataset_root": dataset_root,
                "results_root": results_root,
                "view_entry": {
                    **view_entry,
                    "part_name": part_lookup["part_name"],
                },
            }
        )
    concurrency = max(1, int(workers))
    if concurrency == 1:
        view_results = [_process_view(task) for task in tasks]
    else:
        with ThreadPoolExecutor(max_workers=concurrency) as executor:
            futures = [executor.submit(_process_view, task) for task in tasks]
            view_results = [future.result() for future in futures]
    view_results.sort(
        key=lambda item: (
            next(
                index
                for index, view in enumerate(dataset_manifest["views"])
                if view["dataset_view_id"] == item["dataset_view_id"]
            ),
            item["dataset_view_id"],
        )
    )

    by_part = {}
    for view_result in view_results:
        by_part.setdefault(view_result["part_id"], []).append(view_result)
    part_payloads = []
    cross_view_payloads = []
    part_reviews = []
    all_part_references = []
    image_area_px = int(config["image_width"]) * int(config["image_height"])
    for part in config["parts"]:
        part_id = part["part_id"]
        part_views = by_part.get(part_id, [])
        groups_result = _cross_view_groups(part_id, part_views, config)
        summary = _part_summary(
            part_id,
            part["part_name"],
            part_views,
            groups_result,
            image_area_px,
            config,
        )
        part_summary_path = os.path.join(results_root, part_id, "part_summary.json")
        cross_view_path = os.path.join(results_root, part_id, "cross_view_merges.json")
        review_path = os.path.join(results_root, part_id, "review_list.json")
        reference_path = os.path.join(results_root, part_id, "reference_check.json")
        ensure_dir(os.path.join(results_root, part_id))
        atomic_write_json(part_summary_path, summary)
        atomic_write_json(cross_view_path, groups_result)
        part_review_entries = [
            entry
            for view_result in part_views
            for entry in view_result["review_entries"]
        ]
        part_review_payload = {
            "part_id": part_id,
            "part_name": part["part_name"],
            "entry_count": len(part_review_entries),
            "entries": part_review_entries,
        }
        atomic_write_json(review_path, part_review_payload)
        current_part_references = [
            (part_id, view["view_id"], view["reference_result"])
            for view in part_views
        ]
        part_reference_payload = {
            **part_references_payload(
                part_references_input=current_part_references
            ),
            "part_id": part_id,
            "part_name": part["part_name"],
        }
        atomic_write_json(reference_path, part_reference_payload)

        summary["paths"] = {
            "part_summary": os.path.relpath(part_summary_path, results_root),
            "cross_view_merges": os.path.relpath(cross_view_path, results_root),
            "review_list": os.path.relpath(review_path, results_root),
            "reference_check": os.path.relpath(reference_path, results_root),
            "view_results": {
                view["dataset_view_id"]: view["paths"] for view in part_views
            },
        }
        part_payloads.append(summary)
        cross_view_payloads.append(groups_result)
        part_reviews.append((part_id, part_review_entries))
        all_part_references.extend(current_part_references)

    priority = sorted(
        part_payloads,
        key=lambda summary: (
            -SEVERITY_ORDER[summary["severity"]],
            -float(summary["area_ratio"]),
            -int(summary["cluster_count"]),
            summary["part_id"],
        ),
    )
    priority_rows = []
    for rank, summary in enumerate(priority, start=1):
        summary["priority_rank"] = rank
        summary["priority_tier"] = "P%d" % rank
        priority_rows.append(
            {
                "rank": rank,
                "priority_tier": summary["priority_tier"],
                "part_id": summary["part_id"],
                "part_name": summary["part_name"],
                "severity": summary["severity"],
                "area_ratio": summary["area_ratio"],
                "cluster_count": summary["cluster_count"],
                "instance_count": summary["instance_count"],
                "grade_distribution": summary["grade_distribution"],
                "sort_key": [
                    0 - SEVERITY_ORDER[summary["severity"]],
                    0 - summary["area_ratio"],
                    0 - summary["cluster_count"],
                    summary["part_id"],
                ],
                "participating_instance_ids": summary[
                    "participating_instance_ids"
                ],
            }
        )
    # Re-persist summaries now that ranks are assigned.
    for summary in part_payloads:
        atomic_write_json(
            os.path.join(results_root, summary["part_id"], "part_summary.json"),
            summary,
        )

    review_payload = _review_aggregate(part_reviews)
    reference_payload = _reference_aggregate(
        [
            (part_id, view_id, result)
            for part_id, view_id, result in all_part_references
        ]
    )
    atomic_write_json(
        os.path.join(results_root, "part_summaries.json"),
        {
            "part_count": len(part_payloads),
            "parts": part_payloads,
        },
    )
    atomic_write_json(
        os.path.join(results_root, "priority_ranking.json"),
        {
            "sort_rule": (
                "severity desc, area_ratio desc, cluster_count desc, part_id asc"
            ),
            "ranking": priority_rows,
        },
    )
    atomic_write_json(
        os.path.join(results_root, "cross_view_merges.json"),
        {
            "part_count": len(cross_view_payloads),
            "parts": cross_view_payloads,
        },
    )
    atomic_write_json(
        os.path.join(results_root, "review_list.json"), review_payload
    )
    atomic_write_json(
        os.path.join(results_root, "reference_check.json"), reference_payload
    )
    index_payload = {
        "schema_version": "1.0",
        "dataset_root": dataset_root,
        "output_root": output_root,
        "seed": int(config["seed"]),
        "part_count": len(part_payloads),
        "view_count": len(view_results),
        "views": {
            view["dataset_view_id"]: {
                "part_id": view["part_id"],
                "view_id": view["view_id"],
                "id_namespace": view["namespace"],
                **view["paths"],
            }
            for view in view_results
        },
        "part_summaries": "part_summaries.json",
        "priority_ranking": "priority_ranking.json",
        "cross_view_merges": "cross_view_merges.json",
        "review_list": "review_list.json",
        "reference_check": "reference_check.json",
    }
    atomic_write_json(
        os.path.join(results_root, "results_index.json"), index_payload
    )
    fingerprint_payload = {
        "seed": int(config["seed"]),
        "instances": [
            {
                "instance_id": instance["instance_id"],
                "type": instance["type"],
                "grade": instance["severity"]["grade"],
                "area_px": instance["area_px"],
                "mask_sha256": instance["mask_sha256"],
                "truth_iou": (
                    instance["truth_match"]["iou"]
                    if instance["truth_match"]
                    else None
                ),
            }
            for view in view_results
            for instance in view["instances"]
        ],
        "priority": [
            {
                "rank": row["rank"],
                "part_id": row["part_id"],
                "severity": row["severity"],
                "area_ratio": row["area_ratio"],
                "cluster_count": row["cluster_count"],
                "instance_ids": row["participating_instance_ids"],
            }
            for row in priority_rows
        ],
        "cross_view_groups": [
            {
                "part_id": part_payload["part_id"],
                "group_id": group["group_id"],
                "members": group["member_instance_ids"],
            }
            for part_payload in cross_view_payloads
            for group in part_payload["merge_groups"]
        ],
        "review": [
            {
                "instance_id": entry["instance_id"],
                "reasons": entry["trigger_reason_codes"],
            }
            for entry in review_payload["entries"]
        ],
        "reference_suspicious": [
            {
                "instance_id": item["instance_id"],
                "reason": item["reason"],
            }
            for item in reference_payload["suspicious_list"]
        ],
    }
    content_fingerprint = _canonical_fingerprint(fingerprint_payload)
    run_manifest = {
        "schema_version": "1.0",
        "seed": int(config["seed"]),
        "effective_config": config,
        "dataset_manifest": os.path.relpath(dataset_manifest_path, output_root),
        "view_count": len(view_results),
        "part_count": len(part_payloads),
        "workers": concurrency,
        "determinism": {
            "fixed_seed": True,
            "instance_id_namespaces": sorted(
                view["namespace"] for view in view_results
            ),
            "content_fingerprint": content_fingerprint,
        },
        "output_files": [
            "results_index.json",
            "part_summaries.json",
            "priority_ranking.json",
            "cross_view_merges.json",
            "review_list.json",
            "reference_check.json",
        ],
    }
    atomic_write_json(os.path.join(results_root, "effective_config.json"), config)
    atomic_write_json(
        os.path.join(results_root, "run_manifest.json"), run_manifest
    )
    return {
        "manifest": run_manifest,
        "index": index_payload,
        "part_summaries": part_payloads,
        "priority_ranking": priority_rows,
        "cross_view_merges": cross_view_payloads,
        "review_list": review_payload,
        "reference_check": reference_payload,
        "views": view_results,
    }


def part_references_payload(part_references_input):
    """Build a part-level reference summary without duplicating full view maps."""

    suspicious = []
    comparison_count = 0
    view_summaries = []
    for part_id, view_id, result in part_references_input:
        comparison_count += result["comparison_count"]
        view_summaries.append(
            {
                "view_id": view_id,
                "comparison_count": result["comparison_count"],
                "suspicious_count": result["suspicious_count"],
            }
        )
        for item in result["suspicious_list"]:
            suspicious.append({**item, "view_id": view_id})
    return {
        "reference_implementation": "truth_mask_first_principles.v1",
        "comparison_count": comparison_count,
        "suspicious_count": len(suspicious),
        "suspicious_list": suspicious,
        "view_summaries": view_summaries,
    }


def load_inspection_result(output_root):
    """Read persisted JSON metadata and all instance masks back into memory."""

    results_root = os.path.join(output_root, "results")
    index = read_json(os.path.join(results_root, "results_index.json"))
    loaded_views = {}
    for dataset_view_id, view_info in index["views"].items():
        instances_payload = read_json(
            os.path.join(results_root, view_info["instances_json"])
        )
        masks = {}
        with np.load(os.path.join(results_root, view_info["mask_npz"])) as archive:
            for instance in instances_payload["instances"]:
                masks[instance["instance_id"]] = np.asarray(
                    archive[instance["mask_npz_key"]], dtype=bool
                )
            label_map = np.asarray(archive["label_map"], dtype=np.uint16)
        loaded_views[dataset_view_id] = {
            "instances": instances_payload,
            "masks": masks,
            "label_map": label_map,
        }
    return {
        "index": index,
        "run_manifest": read_json(os.path.join(results_root, "run_manifest.json")),
        "part_summaries": read_json(
            os.path.join(results_root, "part_summaries.json")
        ),
        "priority_ranking": read_json(
            os.path.join(results_root, "priority_ranking.json")
        ),
        "cross_view_merges": read_json(
            os.path.join(results_root, "cross_view_merges.json")
        ),
        "review_list": read_json(os.path.join(results_root, "review_list.json")),
        "reference_check": read_json(
            os.path.join(results_root, "reference_check.json")
        ),
        "views": loaded_views,
    }
