from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from archery_operator.common import json_read, json_write
from archery_operator.core import analyze_dataset, load_dataset
from archery_operator.generate import generate_dataset
from archery_operator.reference import compare_with_reference, run_reference
from archery_operator.verify import lookup, run_one, verify


class OperatorTests(unittest.TestCase):
    def test_reference_exact_and_rejections(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            generated = generate_dataset(root / "input", frame_count=6)
            analysis, _reference, comparison = run_one(
                generated["manifest_path"],
                5,
                root / "run5",
            )
            self.assertEqual(comparison["status"], "PASS")
            self.assertEqual(comparison["max_abs_error"], 0.0)
            codes = {
                rejection["code"]
                for rejection in analysis.parsed.rejections
            }
            self.assertEqual(
                codes, {"EMPTY_FRAME", "INDEX_OUT_OF_RANGE"}
            )
            gather = json_read(root / "run5" / "gather_ledger.json")
            self.assertGreater(
                sum(
                    block["invalid_index_skips"]
                    for block in gather["blocks"]
                ),
                0,
            )

    def test_shuffled_arrival_order_keeps_aggregate(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            generated = generate_dataset(root / "input", frame_count=5)
            manifest = copy.deepcopy(generated["manifest"])
            manifest["embedding_table"]["path"] = str(
                (root / "input" / "embedding_table.npy").resolve()
            )
            shuffled = copy.deepcopy(manifest)
            for frame in shuffled["frames"]:
                frame["entries"] = list(reversed(frame["entries"]))
            shuffled_path = root / "shuffled_manifest.json"
            json_write(shuffled_path, shuffled)

            original_result = analyze_dataset(
                load_dataset(generated["manifest_path"]), 4
            )
            shuffled_result = analyze_dataset(load_dataset(shuffled_path), 4)
            original_frames = {
                frame["frame_id"]: (
                    frame["vector"],
                    frame["index_counts"],
                )
                for frame in original_result.frame_aggregates["frames"]
            }
            shuffled_frames = {
                frame["frame_id"]: (
                    frame["vector"],
                    frame["index_counts"],
                )
                for frame in shuffled_result.frame_aggregates["frames"]
            }
            self.assertEqual(original_frames, shuffled_frames)

    def test_shuffled_entries_in_same_block_keep_block_result(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            generated = generate_dataset(root / "input", frame_count=1)
            base = copy.deepcopy(generated["manifest"])
            base["embedding_table"]["path"] = str(
                (root / "input" / "embedding_table.npy").resolve()
            )
            base_path = root / "base_manifest.json"
            json_write(base_path, base)

            reversed_manifest = copy.deepcopy(base)
            reversed_manifest["frames"][0]["entries"] = list(
                reversed(reversed_manifest["frames"][0]["entries"])
            )
            reversed_path = root / "reversed_manifest.json"
            json_write(reversed_path, reversed_manifest)

            base_result = analyze_dataset(load_dataset(base_path), 12)
            reversed_result = analyze_dataset(
                load_dataset(reversed_path), 12
            )
            self.assertEqual(len(base_result.processed_blocks), 1)
            self.assertEqual(len(reversed_result.processed_blocks), 1)
            base_keys = {
                (key.frame_id, key.index): (
                    [float(value) for value in key.compensated_vector],
                    key.count,
                )
                for key in base_result.processed_blocks[0].keys.values()
            }
            reversed_keys = {
                (key.frame_id, key.index): (
                    [float(value) for value in key.compensated_vector],
                    key.count,
                )
                for key in reversed_result.processed_blocks[0].keys.values()
            }
            self.assertEqual(base_keys, reversed_keys)

    def test_full_acceptance_and_lookup(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            generated = generate_dataset(root / "input")
            result = verify(
                generated["manifest_path"],
                root,
                capacities=[3, 7],
            )
            self.assertEqual(result["status"], "PASS")
            for artifact in (
                "acceptance.json",
                "samples.json",
                "reproducibility.json",
            ):
                self.assertTrue(
                    (root / "verification" / artifact).exists()
                )
            sample_report = json_read(
                root / "verification" / "samples.json"
            )
            statuses = {
                sample["name"]: sample["status"]
                for sample in sample_report["samples"]
            }
            self.assertEqual(statuses["all_same_keypoint"], "PASS")
            self.assertEqual(statuses["all_unique_keypoints"], "PASS")
            self.assertEqual(statuses["same_key_across_blocks"], "PASS")
            self.assertEqual(statuses["saturation_probe"], "PASS")
            query = lookup(root, frame_id=0, index=3)
            self.assertEqual(len(query["matches"]), 2)
            self.assertGreater(
                len(query["matches"][0]["record"]["blocks"]), 0
            )


if __name__ == "__main__":
    unittest.main()
