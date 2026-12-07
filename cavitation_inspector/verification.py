"""Read-back checks for persisted masks, truth alignment, and ranking traces."""

import hashlib
import os

import numpy as np

from .pipeline import load_inspection_result


def verify_persisted_run(output_root, min_mean_iou=0.70):
    loaded = load_inspection_result(output_root)
    checks = []
    errors = []

    all_ids = []
    for dataset_view_id, view in loaded["views"].items():
        payload = view["instances"]
        all_ids.extend(
            instance["instance_id"] for instance in payload["instances"]
        )
        for instance in payload["instances"]:
            mask = view["masks"][instance["instance_id"]]
            digest = hashlib.sha256(
                np.asarray(mask, dtype=np.uint8).tobytes(order="C")
            ).hexdigest()
            if digest != instance["mask_sha256"]:
                errors.append("%s 掩码回读哈希不一致" % instance["instance_id"])
        alignment = payload["truth_alignment"]
        if (
            alignment["segmentation_instance_count"]
            != alignment["truth_cavitation_instance_count"]
        ):
            errors.append(
                "%s 实例数与真值空蚀实例数不一致 (%d != %d)"
                % (
                    dataset_view_id,
                    alignment["segmentation_instance_count"],
                    alignment["truth_cavitation_instance_count"],
                )
            )
        if alignment["mean_matched_iou"] < float(min_mean_iou):
            errors.append(
                "%s 平均匹配 IoU %.4f 低于 %.4f"
                % (
                    dataset_view_id,
                    alignment["mean_matched_iou"],
                    float(min_mean_iou),
                )
            )
    checks.append(
        {
            "name": "mask_readback_and_truth_iou",
            "passed": not any("掩码回读" in error or "IoU" in error or "实例数" in error for error in errors),
        }
    )

    duplicate_ids = sorted(
        instance_id
        for instance_id in set(all_ids)
        if all_ids.count(instance_id) > 1
    )
    if duplicate_ids:
        errors.append("发现跨部件/视角重复实例编号: %s" % duplicate_ids)
    checks.append(
        {
            "name": "globally_unique_instance_ids",
            "passed": not duplicate_ids,
            "instance_count": len(all_ids),
            "unique_count": len(set(all_ids)),
        }
    )

    type_mismatches = []
    for view_id, result in loaded["reference_check"]["views"].items():
        for comparison in result["comparisons"]:
            if (
                comparison.get("status") == "compared"
                and not comparison.get("type_labels_agree", False)
            ):
                type_mismatches.append(
                    {
                        "view_id": view_id,
                        "instance_id": comparison["instance_id"],
                        "segmentation_type": comparison["segmentation_type"],
                        "reference_type": comparison["reference_type"],
                    }
                )
    if type_mismatches:
        errors.append("独立参考判定不一致: %s" % type_mismatches)
    checks.append(
        {
            "name": "independent_reference_type_agreement",
            "passed": not type_mismatches,
            "comparison_count": loaded["reference_check"]["comparison_count"],
            "type_mismatch_count": len(type_mismatches),
        }
    )

    ranking = loaded["priority_ranking"]["ranking"]
    expected_order = sorted(
        ranking,
        key=lambda row: (
            -{"critical": 4, "major": 3, "minor": 2, "normal": 1}[row["severity"]],
            -float(row["area_ratio"]),
            -int(row["cluster_count"]),
            row["part_id"],
        ),
    )
    ranking_stable = [row["part_id"] for row in ranking] == [
        row["part_id"] for row in expected_order
    ]
    if not ranking_stable:
        errors.append("检修优先级排序不稳定或与声明规则不一致")
    checks.append(
        {
            "name": "priority_sort_rule",
            "passed": ranking_stable,
            "ranking": [row["part_id"] for row in ranking],
        }
    )

    merge_evidence_ok = True
    for part in loaded["cross_view_merges"]["parts"]:
        for group in part["merge_groups"]:
            for pair in group["pair_evidence"]:
                required = {
                    "instance_ids",
                    "surface_coordinate_difference_mm",
                    "area_difference_px",
                }
                if not required.issubset(pair):
                    merge_evidence_ok = False
    if not merge_evidence_ok:
        errors.append("跨视角合并依据缺少实例编号、表面坐标差或面积差")
    checks.append(
        {
            "name": "cross_view_merge_evidence",
            "passed": merge_evidence_ok,
            "merge_group_count": sum(
                len(part["merge_groups"])
                for part in loaded["cross_view_merges"]["parts"]
            ),
        }
    )

    for check in checks:
        if not check["passed"]:
            errors.append("检查项失败: %s" % check["name"])
    return {
        "passed": not errors,
        "errors": errors,
        "checks": checks,
        "content_fingerprint": loaded["run_manifest"]["determinism"][
            "content_fingerprint"
        ],
        "result_root": os.path.join(output_root, "results"),
    }
