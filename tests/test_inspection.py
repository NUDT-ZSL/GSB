"""Acceptance-oriented tests for the offline cavitation inspection component."""

import hashlib
import json
import os
import tempfile
import unittest

from cavitation_inspector.config import get_default_config
from cavitation_inspector.overrides import apply_review_overrides
from cavitation_inspector.pipeline import (
    generate_sample_dataset,
    inspect_dataset,
    load_inspection_result,
)
from cavitation_inspector.verification import verify_persisted_run


PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLE_ROOT = os.path.join(PROJECT_ROOT, "sample_output")


def _single_part_config(seed=20260308):
    config = get_default_config()
    config["seed"] = int(seed)
    config["parts"] = [config["parts"][0]]
    return config


def _result_snapshot(result):
    instances = []
    for view in result["views"]:
        for instance in view["instances"]:
            instances.append(
                {
                    "instance_id": instance["instance_id"],
                    "mask_sha256": instance["mask_sha256"],
                    "type": instance["type"],
                    "grade": instance["severity"]["grade"],
                    "area_px": instance["area_px"],
                }
            )
    merges = []
    for part in result["cross_view_merges"]:
        for group in part["merge_groups"]:
            merges.append(
                {
                    "group_id": group["group_id"],
                    "members": group["member_instance_ids"],
                    "representative": group["representative_instance_id"],
                }
            )
    return {
        "instances": instances,
        "priority": [
            {
                "part_id": row["part_id"],
                "rank": row["rank"],
                "severity": row["severity"],
                "area_ratio": row["area_ratio"],
                "cluster_count": row["cluster_count"],
                "ids": row["participating_instance_ids"],
            }
            for row in result["priority_ranking"]
        ],
        "merges": merges,
        "review": [
            {
                "instance_id": entry["instance_id"],
                "reasons": entry["trigger_reason_codes"],
            }
            for entry in result["review_list"]["entries"]
        ],
    }


class SampleResultTests(unittest.TestCase):
    def test_persisted_sample_result_passes_readback_checks(self):
        report = verify_persisted_run(SAMPLE_ROOT)
        self.assertTrue(report["passed"], report["errors"])
        self.assertEqual(report["checks"][1]["unique_count"], 36)

    def test_truth_count_iou_types_and_review_coverage(self):
        loaded = load_inspection_result(SAMPLE_ROOT)
        for view_id, view in loaded["views"].items():
            payload = view["instances"]
            alignment = payload["truth_alignment"]
            self.assertEqual(
                alignment["segmentation_instance_count"],
                alignment["truth_cavitation_instance_count"],
                view_id,
            )
            self.assertGreaterEqual(alignment["mean_matched_iou"], 0.70, view_id)
            for instance in payload["instances"]:
                self.assertIsNotNone(instance["truth_match"], instance["instance_id"])
                if instance["truth_match"]["truth_kind"] == "cavitation":
                    self.assertEqual(
                        instance["type"],
                        instance["truth_match"]["truth_cavitation_type"],
                        instance["instance_id"],
                    )
        reason_counts = loaded["review_list"]["reason_counts"]
        self.assertGreaterEqual(reason_counts.get("suspected_oil_coverage", 0), 1)
        self.assertGreaterEqual(
            reason_counts.get("suspected_adjacent_coating_spall", 0), 1
        )
        self.assertGreaterEqual(
            reason_counts.get("near_decision_boundary", 0), 1
        )

    def test_cross_view_merge_evidence_and_priority_trace(self):
        loaded = load_inspection_result(SAMPLE_ROOT)
        merge_count = 0
        for part in loaded["cross_view_merges"]["parts"]:
            for group in part["merge_groups"]:
                self.assertGreaterEqual(len(group["member_instance_ids"]), 2)
                for pair in group["pair_evidence"]:
                    self.assertEqual(len(pair["instance_ids"]), 2)
                    self.assertIn("surface_coordinate_difference_mm", pair)
                    self.assertIn("area_difference_px", pair)
                merge_count += 1
        self.assertGreaterEqual(merge_count, 10)
        for row in loaded["priority_ranking"]["ranking"]:
            self.assertTrue(row["participating_instance_ids"])
            self.assertTrue(
                all(
                    "__I" in instance_id
                    for instance_id in row["participating_instance_ids"]
                )
            )

    def test_review_override_is_persisted(self):
        loaded = load_inspection_result(SAMPLE_ROOT)
        target = loaded["review_list"]["entries"][0]["instance_id"]
        with tempfile.TemporaryDirectory(prefix="cav-override-") as temp_root:
            source_results = os.path.join(SAMPLE_ROOT, "results")
            target_results = os.path.join(temp_root, "results")
            os.makedirs(target_results, exist_ok=True)
            for name in (
                "review_list.json",
                "results_index.json",
                "run_manifest.json",
            ):
                with open(os.path.join(source_results, name), "r", encoding="utf-8") as handle:
                    payload = json.load(handle)
                with open(os.path.join(target_results, name), "w", encoding="utf-8") as handle:
                    json.dump(payload, handle, ensure_ascii=False)
            report = apply_review_overrides(
                temp_root,
                {target: {"grade": "critical", "note": "现场确认扩大补焊范围"}},
            )
            self.assertTrue(report["passed"], report["errors"])
            with open(
                os.path.join(target_results, "review_list.json"), encoding="utf-8"
            ) as handle:
                updated = json.load(handle)
            entry = next(
                item for item in updated["entries"] if item["instance_id"] == target
            )
            self.assertEqual(entry["final_grade"], "critical")
            self.assertEqual(entry["review_status"], "reviewed")


class DeterminismTests(unittest.TestCase):
    def test_fixed_seed_rerun_is_itemwise_stable(self):
        config = _single_part_config()
        with tempfile.TemporaryDirectory(prefix="cav-det-") as root:
            generate_sample_dataset(config, root)
            first = inspect_dataset(config, root, root, workers=2)
            second = inspect_dataset(config, root, root, workers=2)
            first_snapshot = _result_snapshot(first)
            second_snapshot = _result_snapshot(second)
            self.assertEqual(first_snapshot, second_snapshot)
            self.assertEqual(
                first["manifest"]["determinism"]["content_fingerprint"],
                second["manifest"]["determinism"]["content_fingerprint"],
            )

    def test_instance_namespaces_do_not_collide(self):
        loaded = load_inspection_result(SAMPLE_ROOT)
        ids = [
            instance["instance_id"]
            for view in loaded["views"].values()
            for instance in view["instances"]["instances"]
        ]
        self.assertEqual(len(ids), len(set(ids)))
        for view_id, view in loaded["views"].items():
            for instance in view["instances"]["instances"]:
                self.assertTrue(instance["instance_id"].startswith(
                    instance["part_id"] + "__" + instance["view_id"]
                ))
                self.assertEqual(
                    instance["mask_npz_key"],
                    instance["instance_id"],
                )
                mask = view["masks"][instance["instance_id"]]
                digest = hashlib.sha256(
                    mask.astype("uint8").tobytes(order="C")
                ).hexdigest()
                self.assertEqual(digest, instance["mask_sha256"])


if __name__ == "__main__":
    unittest.main()
