from __future__ import annotations

import hashlib
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from ice_core_adjudicator.adjudicator import build_analysis, load_dataset
from ice_core_adjudicator.hash_index import ExtensibleHashIndex
from ice_core_adjudicator.models import IndexRecord
from ice_core_adjudicator.persistence import database_dump_hash, fetch_barcode_dossier, write_sqlite
from ice_core_adjudicator.sample_generator import DEFAULT_SEED, generate_sample_dataset
from ice_core_adjudicator.cli import main as cli_main


def record(barcode: str, key: int, location: str = "LOC", seq: int = 1) -> IndexRecord:
    return IndexRecord(
        barcode=barcode,
        barcode_key=key,
        container_location=location,
        batch_id="TEST",
        arrival_seq=seq,
    )


class LowBitExtensibleHashTests(unittest.TestCase):
    def test_split_uses_low_bit_and_triggers_directory_double(self) -> None:
        index = ExtensibleHashIndex(capacity=2, initial_directory_depth=1)

        index.insert(record("BC-0", 0, "L0", 1))
        index.insert(record("BC-2", 2, "L2", 2))
        self.assertEqual(len(index.buckets["B0001"].records), 2)

        event = index.insert(record("BC-4", 4, "L4", 3))
        self.assertIsNotNone(event)
        self.assertEqual(event["split_event_id"], "SPLIT-0001")
        self.assertEqual(event["directory_event_id"], "DOUBLE-0001")
        self.assertEqual((event["before_directory_depth"], event["after_directory_depth"]), (1, 2))
        self.assertEqual((event["old_local_depth"], event["new_local_depth"]), (1, 2))
        self.assertEqual(event["source_bucket_id"], "B0001")
        self.assertEqual(event["migrated_bucket_id"], "B0003")
        self.assertEqual([item["barcode"] for item in event["migrated_records"]], ["BC-2"])
        self.assertEqual([item["barcode"] for item in event["retained_records"]], ["BC-0", "BC-4"])

        self.assertEqual(index.directory_depth, 2)
        self.assertEqual(index.directory, ["B0001", "B0002", "B0003", "B0002"])
        self.assertEqual(index.lookup("BC-2", 2).bucket_id, "B0003")
        self.assertEqual(index.lookup("BC-4", 4).bucket_id, "B0001")
        self.assertEqual(index.lookup("BC-1", 1).bucket_id, "B0002")
        self.assertEqual(index.verify_invariants(), [])

        second = index.insert(record("BC-8", 8, "L8", 4))
        assert second is not None
        self.assertEqual(second["directory_event_id"], "DOUBLE-0002")
        self.assertEqual(second["old_local_depth"], 2)
        self.assertEqual(index.directory_depth, 3)
        self.assertEqual(index.verify_invariants(), [])

    def test_split_within_existing_directory_does_not_double(self) -> None:
        index = ExtensibleHashIndex(capacity=4, initial_directory_depth=4)
        source = index.buckets["B0002"]
        source.local_depth = 2
        source.prefix = 1
        source.records.clear()
        for slot in (1, 5, 9, 13):
            index.directory[slot] = "B0002"

        for seq, key in enumerate((1, 5, 9, 13), start=1):
            index.insert(record(f"BC-{key}", key, f"L{key}", seq))
        event = index.insert(record("BC-17", 17, "L17", 5))
        self.assertIsNotNone(event)
        self.assertIsNone(event["directory_event_id"])
        self.assertEqual(index.directory_depth, 4)
        self.assertEqual(event["old_local_depth"], 2)
        self.assertEqual(event["new_local_depth"], 3)
        self.assertEqual(event["source_bucket_id"], "B0002")
        self.assertEqual([item["barcode"] for item in event["migrated_records"]], ["BC-5", "BC-13"])
        self.assertEqual(
            {(change["slot_index"], change["new_bucket_id"]) for change in event["pointer_changes"]},
            {(1, "B0002"), (5, event["migrated_bucket_id"]), (9, "B0002"), (13, event["migrated_bucket_id"])},
        )
        self.assertEqual(index.verify_invariants(), [])


class GeneratedScenarioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp_dir = tempfile.TemporaryDirectory(prefix="ice-core-test-")
        cls.root = Path(cls.temp_dir.name)
        cls.data_dir = cls.root / "data"
        cls.output_dir = cls.root / "output"
        generate_sample_dataset(cls.data_dir, seed=DEFAULT_SEED)
        cls.report = build_analysis(cls.data_dir, capacity=4, initial_directory_depth=2, seed=DEFAULT_SEED)
        cls.dataset = load_dataset(cls.data_dir)
        cls.db_path = cls.root / "state.sqlite3"
        write_sqlite(cls.report, cls.db_path, dataset=cls.dataset)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp_dir.cleanup()

    def test_generator_is_deterministic(self) -> None:
        other = self.root / "data-second"
        generate_sample_dataset(other, seed=DEFAULT_SEED)
        for name in ("ice_core_samples.csv", "container_locations.csv", "handover_sequence.jsonl"):
            self.assertEqual(
                hashlib.sha256((self.data_dir / name).read_bytes()).hexdigest(),
                hashlib.sha256((other / name).read_bytes()).hexdigest(),
            )

    def test_final_truth_and_invariants(self) -> None:
        report = self.report
        self.assertEqual(report["counts"]["samples"], 47)
        self.assertEqual(report["counts"]["final_missing"], 0)
        self.assertEqual(report["counts"]["final_wrong_location"], 0)
        self.assertEqual(report["invariant_issues"], [])
        self.assertTrue(all(row["status"] == "OK" for row in report["final_reconciliation"]))
        self.assertEqual(report["resolution_warnings"]["ledger_location_mismatches"], [])

    def test_engineered_expansion_timeline_and_low_bit_mappings(self) -> None:
        report = self.report
        first = next(e for e in report["split_events"] if e["trigger_barcode"] == "IC-9000000016")
        self.assertEqual(first["split_event_id"], "SPLIT-0001")
        self.assertEqual(first["directory_event_id"], "DOUBLE-0001")
        self.assertEqual(first["before_directory_depth"], 2)
        self.assertEqual(first["old_local_depth"], 2)
        self.assertEqual(first["new_local_depth"], 3)
        self.assertEqual(first["source_bucket_id"], "B0001")
        self.assertEqual(first["migrated_bucket_id"], "B0005")
        self.assertEqual(
            {item["barcode"] for item in first["migrated_records"]},
            {"IC-9000000004", "IC-9000000012"},
        )
        double_one = next(d for d in report["directory_doublings"] if d["directory_event_id"] == "DOUBLE-0001")
        mapping_b0001 = next(m for m in double_one["bucket_slot_mappings"] if m["bucket_id"] == "B0001")
        self.assertEqual(mapping_b0001["old_slots"], [0])
        self.assertEqual(mapping_b0001["new_slots"], [0, 4])

        third = next(e for e in report["split_events"] if e["trigger_barcode"] == "IC-9000000128")
        self.assertEqual(third["directory_event_id"], "DOUBLE-0003")
        self.assertEqual((third["old_local_depth"], third["new_local_depth"]), (4, 5))

        group_b = next(e for e in report["split_events"] if e["trigger_barcode"] == "IC-9000000017")
        self.assertIsNone(group_b["directory_event_id"])
        self.assertEqual((group_b["old_local_depth"], group_b["new_local_depth"]), (2, 3))

        recent = next(e for e in report["split_events"] if e["trigger_barcode"] == "IC-9000000096")
        self.assertEqual(recent["directory_event_id"], "DOUBLE-0004")
        self.assertEqual((recent["old_local_depth"], recent["new_local_depth"]), (5, 6))
        self.assertEqual(
            {item["barcode"] for item in recent["migrated_records"]},
            {"IC-9000000032", "IC-9000000096"},
        )
        double_four = next(d for d in report["directory_doublings"] if d["directory_event_id"] == "DOUBLE-0004")
        mapping_recent_source = next(m for m in double_four["bucket_slot_mappings"] if m["bucket_id"] == "B0001")
        self.assertEqual(mapping_recent_source["old_slots"], [0])
        self.assertEqual(mapping_recent_source["new_slots"], [0, 32])

        final_record = next(row for row in report["bucket_records"] if row["barcode"] == "IC-9000000004")
        self.assertEqual(final_record["bucket_id"], "B0005")

    def test_dual_read_branches_and_attributed_discrepancies(self) -> None:
        rows = self.report["query_visibility"]
        branches = Counter(row["branch_visibility"] for row in rows)
        self.assertEqual(branches["BOTH_MISS"], 0)
        self.assertGreaterEqual(branches["ONLY_NEW_HIT"], 20)
        self.assertGreaterEqual(branches["ONLY_OLD_HIT"], 20)

        mid_migration = next(
            row for row in rows
            if row["query_id"] == "MID-MIG-SPLIT-0001-IC-9000000004"
        )
        self.assertEqual(mid_migration["branch_visibility"], "ONLY_NEW_HIT")
        self.assertEqual(mid_migration["old_verdict"], "MISS")
        self.assertEqual(mid_migration["new_verdict"], "HIT_CORRECT")

        stale_pointer = next(
            row for row in rows
            if row["query_id"] == "MID-PTR-SPLIT-0001-IC-9000000004"
        )
        self.assertEqual(stale_pointer["branch_visibility"], "ONLY_OLD_HIT")
        self.assertEqual(stale_pointer["old_verdict"], "HIT_CORRECT")
        self.assertEqual(stale_pointer["new_verdict"], "MISS")

        discrepancies = self.report["discrepancies"]
        self.assertTrue(all(item["event_id"] for item in discrepancies))
        missing_first = next(
            item for item in discrepancies
            if item["barcode"] == "IC-9000000004" and item["event_id"] == "SPLIT-0001"
        )
        self.assertEqual(missing_first["discrepancy_type"], "missing_query")
        wrong_conflict = next(
            item for item in discrepancies
            if item["barcode"] == "IC-9000000032" and item["discrepancy_type"] == "wrong_location"
        )
        self.assertTrue(wrong_conflict["event_id"].startswith("SPLIT-"))

    def test_conflict_adjudication_and_stability(self) -> None:
        report = self.report
        self.assertEqual(report["counts"]["conflicts"], 12)
        duplicate = next(c for c in report["conflicts"] if c["conflict_type"] == "barcode_duplicate" and c["barcode"] == "IC-9000000032")
        self.assertEqual(duplicate["resolution"], "latest_arrival_wins")
        truth = next(row for row in report["final_reconciliation"] if row["barcode"] == "IC-9000000032")
        self.assertEqual(duplicate["winner_location"], truth["expected_container_location"])

        stability = report["stability"]
        self.assertTrue(stability["current_replay_settled"])
        self.assertFalse(stability["long_term_growth_converged"])
        self.assertIn("B0001", stability["directory_depth_boundary_bucket_ids"])
        self.assertTrue(stability["full_bucket_ids"])

    def test_sqlite_history_and_repeatable_dump(self) -> None:
        dossier = fetch_barcode_dossier(self.db_path, "IC-9000000032")
        stages = [(row["stage_type"], row["event_id"], row["bucket_id"]) for row in dossier["barcode_history"]]
        self.assertIn(("INITIAL_INSERT", "", "B0001"), stages)
        self.assertIn(("SPLIT_RETAINED", "SPLIT-0002", "B0001"), stages)
        self.assertIn(("SPLIT_MIGRATED", "SPLIT-0011", "B0015"), stages)
        self.assertIsNotNone(dossier["final_reconciliation"])
        self.assertGreater(len(dossier["query_visibility"]), 0)

        second_db = self.root / "state-second.sqlite3"
        write_sqlite(self.report, second_db, dataset=self.dataset)
        self.assertEqual(database_dump_hash(self.db_path), database_dump_hash(second_db))

    def test_cli_rebuild_and_repeat_check(self) -> None:
        output_dir = self.root / "cli-output"
        db_path = self.root / "cli-state.sqlite3"
        exit_code = cli_main([
            "rebuild",
            "--data-dir", str(self.data_dir),
            "--output-dir", str(output_dir),
            "--db", str(db_path),
        ])
        self.assertEqual(exit_code, 0)
        self.assertTrue((output_dir / "adjudication_report.json").exists())
        self.assertTrue((output_dir / "11_discrepancies.csv").exists())
        self.assertTrue(db_path.exists())

        repeat_exit = cli_main(["check-repeat", "--data-dir", str(self.data_dir)])
        self.assertEqual(repeat_exit, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
