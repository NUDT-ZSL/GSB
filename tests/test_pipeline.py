"""End-to-end reproducibility, split, freeze, and persistence checks."""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from astroprefix.comparison import run_comparison_matrix
from astroprefix.config import (
    dataset_manifest_path,
    dataset_path,
    read_json,
    split_path,
)
from astroprefix.generator import generate_dataset, load_records
from astroprefix.persistence import ConfigStore
from astroprefix.split import make_splits
from astroprefix.tokenizer import build_tokenizer
from astroprefix.training import train_configuration


def _prepare(workspace: Path, seed: int) -> None:
    generate_dataset(seed=seed, workspace=workspace)
    records = load_records(seed, workspace)
    build_tokenizer(records, seed, workspace)
    make_splits(seed=seed, workspace=workspace, val_fraction=0.3)


class PipelineTests(unittest.TestCase):
    def test_generation_and_split_are_reproducible(self) -> None:
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            first_path = Path(first)
            second_path = Path(second)
            _prepare(first_path, 314159)
            _prepare(second_path, 314159)
            first_hash = hashlib.sha256(
                dataset_path(314159, first_path).read_bytes()
            ).hexdigest()
            second_hash = hashlib.sha256(
                dataset_path(314159, second_path).read_bytes()
            ).hexdigest()
            self.assertEqual(first_hash, second_hash)
            first_manifest = read_json(dataset_manifest_path(314159, first_path))
            second_manifest = read_json(dataset_manifest_path(314159, second_path))
            self.assertEqual(
                first_manifest["dataset_sha256"],
                second_manifest["dataset_sha256"],
            )
            first_split = read_json(split_path(314159, first_path))
            second_split = read_json(split_path(314159, second_path))
            self.assertEqual(first_split["split_id"], second_split["split_id"])

    def test_confusion_pairs_and_validation_coverage(self) -> None:
        with tempfile.TemporaryDirectory() as workspace:
            workspace_path = Path(workspace)
            _prepare(workspace_path, 271828)
            records = load_records(271828, workspace_path)
            split = read_json(split_path(271828, workspace_path))
            validation_ids = set(split["validation"]["photo_ids"])
            for pair in (
                "galaxy__globular_cluster",
                "galaxy__planetary_nebula",
                "globular_cluster__planetary_nebula",
            ):
                group_members: dict[str, list[dict]] = {}
                for record in records:
                    if record["confusion_pair"] != pair:
                        continue
                    self.assertIsNotNone(record["pair_group_id"])
                    group_members.setdefault(record["pair_group_id"], []).append(record)
                self.assertTrue(
                    any(len(group) == 2 for group in group_members.values())
                )
                pair_validation_disagreements = [
                    record
                    for record in records
                    if record["photo_id"] in validation_ids
                    and record["confusion_pair"] == pair
                    and record["disagreement_label"]
                ]
                self.assertGreater(len(pair_validation_disagreements), 0)

    def test_training_freezes_base_and_updates_prefix(self) -> None:
        with tempfile.TemporaryDirectory() as workspace:
            workspace_path = Path(workspace)
            _prepare(workspace_path, 161803)
            record, reused = train_configuration(
                seed=161803,
                prefix_length=4,
                training_steps=3,
                workspace=workspace_path,
            )
            self.assertFalse(reused)
            self.assertTrue(record["base_model"]["unchanged"])
            self.assertEqual(record["base_model"]["max_abs_delta_after_training"], 0.0)
            self.assertEqual(
                record["base_model"]["changed_element_count_after_training"], 0
            )
            self.assertEqual(record["training_audit"]["prefix_update_steps"], 3)
            self.assertEqual(record["training_audit"]["anomaly_count"], 0)
            self.assertTrue(
                ConfigStore(record["config_id"], workspace_path)
                .artifact_path("rounds.pt")
                .exists()
            )

            reused_record, was_reused = train_configuration(
                seed=161803,
                prefix_length=4,
                training_steps=3,
                workspace=workspace_path,
            )
            self.assertTrue(was_reused)
            self.assertEqual(
                record["comparison_row"],
                reused_record["comparison_row"],
            )

    def test_force_rerun_records_a_version_change(self) -> None:
        with tempfile.TemporaryDirectory() as workspace:
            workspace_path = Path(workspace)
            _prepare(workspace_path, 141421)
            first, _ = train_configuration(
                seed=141421,
                prefix_length=4,
                training_steps=2,
                workspace=workspace_path,
            )
            second, reused = train_configuration(
                seed=141421,
                prefix_length=4,
                training_steps=2,
                workspace=workspace_path,
                force=True,
            )
            self.assertFalse(reused)
            self.assertGreater(second["record_version"], first["record_version"])
            history_path = (
                workspace_path
                / "results"
                / "configs"
                / second["config_id"]
                / "version_history.jsonl"
            )
            events = [
                json.loads(line)
                for line in history_path.read_text(encoding="utf-8").splitlines()
            ]
            self.assertTrue(
                any(event["event"] == "version_change" for event in events)
            )

    def test_comparison_outputs_are_exactly_reproducible(self) -> None:
        with tempfile.TemporaryDirectory() as workspace:
            workspace_path = Path(workspace)
            _prepare(workspace_path, 223606)
            run_comparison_matrix(
                seed=223606,
                prefix_lengths=[4, 8],
                training_steps=[2, 4],
                workspace=workspace_path,
            )
            comparison_one = read_json(workspace_path / "results" / "comparison.json")
            recommendation_file = workspace_path / "results" / "recommendation.json"
            recommendation_one = read_json(recommendation_file)
            first_table_hash = hashlib.sha256(
                json.dumps(comparison_one, sort_keys=True).encode("utf-8")
            ).hexdigest()
            first_recommendation_hash = hashlib.sha256(
                json.dumps(recommendation_one, sort_keys=True).encode("utf-8")
            ).hexdigest()

            _, _, reused = run_comparison_matrix(
                seed=223606,
                prefix_lengths=[4, 8],
                training_steps=[2, 4],
                workspace=workspace_path,
            )
            comparison_two = read_json(workspace_path / "results" / "comparison.json")
            recommendation_two = read_json(recommendation_file)
            second_table_hash = hashlib.sha256(
                json.dumps(comparison_two, sort_keys=True).encode("utf-8")
            ).hexdigest()
            second_recommendation_hash = hashlib.sha256(
                json.dumps(recommendation_two, sort_keys=True).encode("utf-8")
            ).hexdigest()
            self.assertTrue(all(item["reused_existing_record"] for item in reused))
            self.assertEqual(first_table_hash, second_table_hash)
            self.assertEqual(first_recommendation_hash, second_recommendation_hash)


if __name__ == "__main__":
    unittest.main()

