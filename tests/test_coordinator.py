from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from content_distribution.engine import (
    Coordinator,
    PairState,
    compare_state_maps,
)
from content_distribution.generator import generate_sample
from content_distribution.models import load_dataset
from content_distribution.pipeline import OUTPUT_FILES, run_pipeline
from content_distribution.snapshots import SnapshotError, SnapshotStore


class DistributionPipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory(prefix="distribution-tests-")
        cls.root = Path(cls.temp.name)
        cls.data_dir = cls.root / "data"
        cls.output_dir = cls.root / "out"
        cls.snapshot_dir = cls.root / "snapshots"
        generate_sample(cls.data_dir)
        cls.dataset = load_dataset(cls.data_dir)
        cls.result = run_pipeline(
            cls.dataset,
            output_dir=cls.output_dir,
            snapshot_dir=cls.snapshot_dir,
            source_description="data",
        )
        cls.incremental = Coordinator(cls.dataset, mode="incremental").run()
        cls.full = Coordinator(cls.dataset, mode="full").run()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp.cleanup()

    def test_normalized_input_has_aliases_and_no_errors(self) -> None:
        self.assertEqual(self.dataset.errors, [])
        self.assertGreater(len(self.dataset.normalization_differences), 0)
        fields = {
            row["canonical_field"]
            for row in self.dataset.normalization_differences
        }
        self.assertIn("publication_id", fields)
        self.assertIn("chapter_no", fields)
        self.assertIn("channel_id", fields)
        self.assertEqual(self.dataset.seed, 20261130)

    def test_initial_targets_and_capability_constraints_are_emitted(self) -> None:
        targets = json.loads(
            (self.output_dir / "initial_target_channels.json").read_text(
                encoding="utf-8"
            )
        )
        capabilities = json.loads(
            (self.output_dir / "channel_capability_constraints.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertGreater(targets["pair_count"], 0)
        self.assertGreater(capabilities["blocked_count"], 0)
        blocked = [
            row for row in capabilities["constraints"] if not row["allowed"]
        ]
        self.assertTrue(
            any("FORMAT_UNSUPPORTED" in row["blocked_reasons"] for row in blocked)
        )

    def test_state_machine_covers_all_states(self) -> None:
        states = {"pending", "requested", "accepted", "published", "rejected", "timed_out", "withdrawn"}
        seen: set[str] = set()
        for transition in self.incremental.transitions:
            seen.add(transition["from_state"])
            seen.add(transition["to_state"])
        self.assertEqual(states - seen, set())
        final_states = {pair.state for pair in self.incremental.pairs.values()}
        self.assertIn("published", final_states)
        self.assertIn("withdrawn", final_states)
        self.assertIn("timed_out", final_states)
        self.assertIn("rejected", final_states)
        self.assertIn("accepted", final_states)

    def test_transition_audit_has_basis_event(self) -> None:
        self.assertTrue(self.incremental.transitions)
        for transition in self.incremental.transitions:
            self.assertTrue(transition["event_id"])
            self.assertTrue(transition["reason"])
            self.assertIn("from_state", transition)
            self.assertIn("to_state", transition)

    def test_duplicate_receipts_are_idempotent(self) -> None:
        report = json.loads(
            (self.output_dir / "idempotency_report.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertGreater(report["duplicate_receipt_count"], 0)
        self.assertEqual(
            report["total_receipts_before_dedupe"],
            report["total_receipts_after_dedupe"]
            + report["duplicate_receipt_count"],
        )
        self.assertTrue(report["published_state_preserved"])
        for pair_key in report["published_pairs_with_duplicate_receipts"]:
            self.assertEqual(self.incremental.pairs[pair_key].state, "published")

    def test_compensation_retry_and_alternate_follow_policy(self) -> None:
        report = json.loads(
            (self.output_dir / "retry_limit_compliance.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertTrue(report["all_compliant"])
        self.assertGreater(report["compensation_actions_by_strategy"].get("retry", 0), 0)
        self.assertGreater(
            report["compensation_actions_by_strategy"].get("alternate", 0), 0
        )
        self.assertGreater(
            report["compensation_actions_by_strategy"].get("exhausted", 0), 0
        )
        for pair in self.incremental.pairs.values():
            channel = self.dataset.channels[pair.channel_id]
            self.assertLessEqual(pair.retry_count, channel.max_retries)
        compensated_keys = {
            row["pair_key"] for row in report["compensated_final_states"]
        }
        self.assertTrue(
            any(
                action.get("alternate_pair_key") in compensated_keys
                for action in self.incremental.compensation_actions
                if action.get("alternate_pair_key")
            )
        )

    def test_adjustment_dependency_closure_and_incremental_scope(self) -> None:
        report = json.loads(
            (self.output_dir / "adjustment_incremental_report.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertGreater(report["adjustment_count"], 0)
        self.assertTrue(report["all_unaffected_pairs_unchanged"])
        serial_adjustment = next(
            row
            for row in report["adjustments"]
            if row["adjustment_id"] == "ADJ-0004"
        )
        self.assertEqual(serial_adjustment["dependency_chapter_nos"], [2, 3, 4])
        self.assertTrue(serial_adjustment["pair_differences"])
        for row in report["adjustments"]:
            self.assertIn("affected_pairs", row)
            self.assertIn("recomputed_pairs", row)
            self.assertLessEqual(
                row["recomputed_pair_count"], row["affected_pair_count"]
            )

    def test_incremental_matches_independent_full_replay(self) -> None:
        report = json.loads(
            (self.output_dir / "full_replay_comparison.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertTrue(report["consistent"])
        self.assertEqual(report["difference_count"], 0)
        self.assertIsNone(report["first_inconsistency"])
        differences, first = compare_state_maps(
            self.incremental.state_map(), self.full.state_map()
        )
        self.assertEqual(differences, [])
        self.assertIsNone(first)

    def test_snapshot_versions_and_recovery(self) -> None:
        report = json.loads(
            (self.output_dir / "snapshot_recovery_report.json").read_text(
                encoding="utf-8"
            )
        )
        store = SnapshotStore(self.snapshot_dir)
        self.assertEqual(store.list_versions(), [1, 2, 3])
        self.assertTrue(report["recovery_check"]["consistent"])
        self.assertTrue(report["resume_check"]["consistent"])
        self.assertTrue(report["latest_snapshot_reload"]["consistent"])
        self.assertIsNone(report["first_inconsistency"])
        latest_body, _ = store.load_latest()
        restored = Coordinator.from_snapshot(self.dataset, latest_body)
        differences, first = compare_state_maps(
            restored.state_map(), self.incremental.state_map()
        )
        self.assertEqual(differences, [])
        self.assertIsNone(first)

    def test_snapshot_digest_detects_corruption(self) -> None:
        with tempfile.TemporaryDirectory(prefix="snapshot-digest-") as temp:
            store = SnapshotStore(temp)
            store.save(1, {"pairs": {"a": {"state": "pending"}}})
            path = Path(temp) / "snapshot-v000001.json"
            document = json.loads(path.read_text(encoding="utf-8"))
            document["body"]["pairs"]["a"]["state"] = "published"
            path.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaises(SnapshotError):
                store.load_version(1)

    def test_channel_accounting_and_coverage(self) -> None:
        reconciliation = json.loads(
            (self.output_dir / "channel_reconciliation.json").read_text(
                encoding="utf-8"
            )
        )
        coverage = json.loads(
            (self.output_dir / "coverage_check.json").read_text(encoding="utf-8")
        )
        hung = json.loads(
            (self.output_dir / "hung_tasks.json").read_text(encoding="utf-8")
        )
        self.assertTrue(reconciliation["checks"]["valid"])
        self.assertEqual(
            reconciliation["checks"]["channel_pair_counts_sum"],
            reconciliation["checks"]["all_pair_count"],
        )
        self.assertTrue(
            reconciliation["checks"]["state_counts_conserved"]
        )
        self.assertTrue(coverage["all_published_contained_in_target"])
        self.assertGreater(hung["hung_task_count"], 0)
        for row in coverage["chapters"]:
            self.assertTrue(
                set(row["published_channels"]) <= set(row["target_channels"])
            )

    def test_acceptance_manifest_and_repeatable_bytes(self) -> None:
        acceptance = json.loads(
            (self.output_dir / "acceptance.json").read_text(encoding="utf-8")
        )
        self.assertTrue(acceptance["overall_passed"])
        self.assertEqual(self.result["exit_code"], 0)
        before = {
            name: (self.output_dir / name).read_bytes() for name in OUTPUT_FILES
        }
        run_pipeline(
            self.dataset,
            output_dir=self.output_dir,
            snapshot_dir=self.snapshot_dir,
            source_description="data",
        )
        for name in OUTPUT_FILES:
            self.assertEqual(
                before[name],
                (self.output_dir / name).read_bytes(),
                msg=f"non-deterministic output: {name}",
            )

    def test_compare_state_maps_reports_first_mismatch(self) -> None:
        left = {
            "pair": {
                **PairState(
                    pair_key="pair",
                    publication_id="P",
                    chapter_no=1,
                    channel_id="C",
                    initial_target=True,
                    target=True,
                    origin="initial",
                ).signature()
            }
        }
        right = json.loads(json.dumps(left))
        right["pair"]["state"] = "published"
        differences, first = compare_state_maps(left, right)
        self.assertEqual(len(differences), 1)
        self.assertEqual(differences[0]["difference_type"], "FIELD_MISMATCH")
        self.assertEqual(first["pair_key"], "pair")
        self.assertIn("state", first["fields"])


if __name__ == "__main__":
    unittest.main()
