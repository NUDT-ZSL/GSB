from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from manuscript_room.engine import evaluate_dataset, run_session
from manuscript_room.generator import generate_dataset
from manuscript_room.incremental import incremental_append
from manuscript_room.loader import load_dataset
from manuscript_room.storage import SnapshotStore


class IncrementalAndStorageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.payload = generate_dataset(seed=20261207)
        self.dataset = load_dataset(self.payload)
        self.runs = evaluate_dataset(self.dataset)
        self.session_id = "batch-1-history-to-translation"
        self.events = self.dataset.events_by_session[self.session_id]
        self.base_run = run_session(
            self.dataset, self.session_id, events=self.events[:14]
        )

    def test_incremental_matches_full_and_preserves_outside_interval(self) -> None:
        result = incremental_append(
            self.dataset,
            self.base_run,
            self.events[14:],
            full_run=self.runs[self.session_id],
        )
        comparison = result["full_recompute_comparison"]
        self.assertTrue(comparison["consistent"])
        self.assertEqual(comparison["dimensions_compared"], 118)
        self.assertEqual(comparison["max_abs_difference"], 0.0)
        self.assertIsNone(comparison["first_difference"])

        dependency = result["dependency"]
        verification = dependency["unaffected_verification"]
        self.assertTrue(verification["passed"])
        self.assertTrue(verification["score_and_rank_preserved"])
        self.assertGreater(verification["checked_count"], 0)
        self.assertEqual(
            len(dependency["interval_versions"]),
            dependency["rank_interval"][1]
            - dependency["rank_interval"][0]
            + 1,
        )
        self.assertEqual(
            result["run"].recommendations[0]["version_id"], "V005"
        )

    def test_sqlite_replaces_current_and_preserves_old_versions(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "snapshots.sqlite3"
            with SnapshotStore(path) as store:
                base_save = store.save_snapshot(self.base_run)
                self.assertEqual(base_save["trajectory_version"], 1)
                self.assertEqual(base_save["status"], "inserted_first")
                self.assertEqual(
                    store.load_current(self.session_id)[
                        "payload"
                    ]["event_count"],
                    14,
                )

                result = incremental_append(
                    self.dataset,
                    self.base_run,
                    self.events[14:],
                    full_run=self.runs[self.session_id],
                )
                appended_save = store.save_snapshot(result["run"])
                self.assertEqual(appended_save["trajectory_version"], 2)
                self.assertTrue(appended_save["replaced"])
                self.assertTrue(appended_save["old_snapshot_preserved"])

                old = store.load_snapshot(self.session_id, 1)
                current = store.load_current(self.session_id)
                self.assertIsNotNone(old)
                self.assertEqual(old["payload"]["event_count"], 14)
                self.assertEqual(current["trajectory_version"], 2)
                self.assertEqual(
                    current["payload"]["event_count"], 18
                )
                self.assertNotEqual(
                    old["content_hash"], current["content_hash"]
                )
                versions = store.list_versions(self.session_id)
                self.assertEqual([item["trajectory_version"] for item in versions], [1, 2])

                reused = store.save_snapshot(result["run"])
                self.assertEqual(reused["status"], "reused_current")
                self.assertEqual(
                    store.stats()["snapshot_count"], 2
                )


if __name__ == "__main__":
    unittest.main()
