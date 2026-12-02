import tempfile
import unittest
from pathlib import Path

from skill_rank.baseline import compare_with_full_rebuild
from skill_rank.domain import load_settings, load_vocabulary, parse_batch_file
from skill_rank.generator import generate_batches
from skill_rank.storage import SkillRankStore


ROOT = Path(__file__).resolve().parent.parent


class IncrementalWorkflowTests(unittest.TestCase):
    def _build_store(self, root: Path) -> tuple[SkillRankStore, list]:
        batch_dir = root / "batches"
        generate_batches(
            config_path=ROOT / "config" / "default.json",
            vocabulary_path=ROOT / "config" / "skill_vocabulary.json",
            out_dir=batch_dir,
            overwrite=True,
        )
        settings = load_settings(ROOT / "config" / "default.json")
        vocabulary = load_vocabulary(ROOT / "config" / "skill_vocabulary.json")
        payloads = [
            parse_batch_file(path, vocabulary=vocabulary)
            for path in sorted(batch_dir.glob("batch_*.jsonl"))
        ]
        store = SkillRankStore(root / "state.db", settings)
        store.initialize()
        return store, payloads

    def test_eight_batches_match_full_rebuild_and_audit(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store, payloads = self._build_store(Path(temp))
            results = [store.process_batch(payload) for payload in payloads]
            self.assertEqual([item["status"] for item in results], ["completed"] * 8)
            self.assertEqual(store.watermark_seq(), 8)
            self.assertEqual(store.watermark_time(), "2026-11-08T15:00:00Z")

            comparison = compare_with_full_rebuild(store)
            self.assertTrue(comparison["consistent"])
            self.assertEqual(comparison["mismatch_count"], 0)
            self.assertEqual(comparison["checked_partition_count"], 3)
            self.assertGreaterEqual(comparison["checked_skill_count"], 28)

            self.assertEqual(results[1]["affected_partitions"], ["backend"])
            self.assertEqual(results[2]["affected_partitions"], ["frontend"])
            self.assertEqual(results[3]["affected_partitions"], ["data_ml"])
            self.assertEqual(
                sorted(results[4]["affected_partitions"]),
                ["backend", "data_ml", "frontend"],
            )

            resorted = {
                item["category"]: item for item in results[4]["partition_updates"]
            }
            for item in resorted.values():
                self.assertEqual(item["new_size"] - item["old_size"], item["sequence_offset"])
                self.assertLessEqual(item["reorder_new_start"], item["new_size"])
                self.assertGreaterEqual(item["resorted_element_count"], 1)

            audit = store.audit("batch_004")
            self.assertEqual(audit["touched_partition_count"], 1)
            self.assertEqual(audit["partitions"][0]["category"], "data_ml")
            untouched = store.audit("batch_004", category="backend")
            self.assertFalse(untouched["partitions"][0]["touched"])

            rows = store.snapshot_partition("data_ml")
            tied = [row for row in rows if row.heat == 19]
            self.assertEqual([row.skill_name for row in tied], ["AutoML", "LLMOps", "向量数据库"])
            self.assertEqual(len({row.rank for row in tied}), 1)
            self.assertEqual(tied[0].rank, tied[0].row_number)
            self.assertEqual(tied[0].tie_size, 3)
            store.close()

    def test_full_rebuild_classifies_rank_and_quantile_drift(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store, payloads = self._build_store(Path(temp))
            for payload in payloads:
                store.process_batch(payload)
            baseline = compare_with_full_rebuild(store)
            self.assertTrue(baseline["consistent"])
            victim = next(
                row
                for row in store.snapshot_partition("backend")
                if row.tie_size == 1 and row.row_number > 1
            )
            with store.transaction() as conn:
                conn.execute(
                    """
                    UPDATE skill_state
                    SET rank = rank + 2, window_quantile = window_quantile + 0.25
                    WHERE category = ? AND skill_name = ?
                    """,
                    (victim.category, victim.skill_name),
                )
            comparison = compare_with_full_rebuild(store)
            self.assertFalse(comparison["consistent"])
            mismatch = next(
                item
                for item in comparison["mismatches"]
                if item["category"] == victim.category
                and item["skill_name"] == victim.skill_name
            )
            self.assertIn("rank_offset", mismatch["reasons"])
            self.assertIn("quantile_value", mismatch["reasons"])
            self.assertIn("名次偏移", mismatch["reason_labels"])
            store.close()

    def test_unaffected_partition_state_is_reused(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store, payloads = self._build_store(Path(temp))
            store.process_batch(payloads[0])
            before = tuple(
                store.conn.execute(
                    """
                    SELECT skill_name, heat, row_number, rank, window_quantile
                    FROM skill_state
                    WHERE category = 'frontend'
                    ORDER BY row_number
                    """
                ).fetchall()
            )
            before_meta = dict(
                store.conn.execute(
                    "SELECT * FROM partition_state WHERE category = 'frontend'"
                ).fetchone()
            )
            result = store.process_batch(payloads[1])
            self.assertEqual(result["affected_partitions"], ["backend"])
            after = tuple(
                store.conn.execute(
                    """
                    SELECT skill_name, heat, row_number, rank, window_quantile
                    FROM skill_state
                    WHERE category = 'frontend'
                    ORDER BY row_number
                    """
                ).fetchall()
            )
            after_meta = dict(
                store.conn.execute(
                    "SELECT * FROM partition_state WHERE category = 'frontend'"
                ).fetchone()
            )
            self.assertEqual(before, after)
            self.assertEqual(before_meta, after_meta)
            store.close()

    def test_version_mismatch_rebuilds_whole_partition(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store, payloads = self._build_store(Path(temp))
            for payload in payloads:
                store.process_batch(payload)
            with store.transaction() as conn:
                conn.execute(
                    """
                    UPDATE partition_state
                    SET state_version = 'obsolete', watermark_seq = 0
                    WHERE category = 'backend'
                    """
                )
                conn.execute(
                    """
                    UPDATE skill_state
                    SET heat = 999, row_number = 999, rank = 999
                    WHERE category = 'backend'
                    """
                )
            result = store.reconcile()
            self.assertEqual(result["rebuilt_count"], 1)
            self.assertEqual(result["rebuilt_partitions"][0]["category"], "backend")
            self.assertEqual(result["rebuilt_partitions"][0]["reason"], "state_version_mismatch")
            recovery = store.status()["recovery_events"]
            self.assertTrue(any(item["reason"] == "state_version_mismatch" for item in recovery))
            self.assertTrue(compare_with_full_rebuild(store)["consistent"])
            store.close()

    def test_watermark_mismatch_rebuilds_only_stale_partition(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store, payloads = self._build_store(Path(temp))
            for payload in payloads:
                store.process_batch(payload)
            with store.transaction() as conn:
                conn.execute(
                    """
                    UPDATE partition_state
                    SET watermark_seq = 0, watermark_time = ''
                    WHERE category = 'frontend'
                    """
                )
            result = store.reconcile()
            self.assertEqual(result["rebuilt_count"], 1)
            self.assertEqual(
                result["rebuilt_partitions"][0]["reason"], "watermark_seq_mismatch"
            )
            self.assertEqual(
                result["rebuilt_partitions"][0]["category"], "frontend"
            )
            self.assertEqual(
                store.conn.execute(
                    "SELECT watermark_seq FROM partition_state WHERE category = 'backend'"
                ).fetchone()["watermark_seq"],
                6,
            )
            self.assertTrue(compare_with_full_rebuild(store)["consistent"])
            store.close()

    def test_interrupted_batch_commits_last_partition_and_resumes(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store, payloads = self._build_store(Path(temp))
            calls = {"count": 0}

            def stop_after_first_partition() -> bool:
                calls["count"] += 1
                return calls["count"] >= 2

            result = store.process_batch(
                payloads[0], stop_requested=stop_after_first_partition
            )
            self.assertEqual(result["status"], "interrupted")
            self.assertEqual(result["completed_partition_count"], 1)
            self.assertEqual(store.watermark_seq(), 0)
            self.assertEqual(store.status()["pending_batch"]["batch_seq"], 1)
            self.assertEqual(store.snapshot_partition("backend")[0].heat, 11)
            self.assertEqual(store.snapshot_partition("frontend"), [])
            store.close()

            resumed = SkillRankStore(Path(temp) / "state.db", load_settings(ROOT / "config" / "default.json"))
            reconcile = resumed.reconcile()
            self.assertEqual(reconcile["rebuilt_count"], 0)
            result = resumed.process_batch(payloads[0])
            self.assertEqual(result["status"], "completed")
            self.assertEqual(resumed.watermark_seq(), 1)
            self.assertTrue(compare_with_full_rebuild(resumed)["consistent"])
            resumed.close()


if __name__ == "__main__":
    unittest.main()
