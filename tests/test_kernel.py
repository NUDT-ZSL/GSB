"""Standard-library tests for the storage kernel."""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from geokv.core import (
    DocumentStore,
    StoreConfig,
    recover_store,
    restart_store,
)
from geokv.generator import generate_scenario
from geokv.model import (
    compute_content_digest,
    parse_stream,
)
from geokv.verification import (
    compare_recovered_with_reference,
    independent_reference_replay,
    verify_segment_digests,
)


class GeneratorAndParserTests(unittest.TestCase):
    def test_fixed_seed_is_deterministic_and_contains_edge_cases(self) -> None:
        first = generate_scenario(11, 24)
        second = generate_scenario(11, 24)
        self.assertEqual(first["records"], second["records"])
        self.assertNotEqual(
            first["records"], generate_scenario(12, 24)["records"]
        )
        parsed = parse_stream(first["records"])
        codes = {
            error["error_code"]
            for error in parsed["errors"]
        }
        self.assertIn("version_regression", codes)
        self.assertIn("write_sequence_not_strictly_increasing", codes)
        self.assertIn("missing_field", codes)
        self.assertIn("invalid_timestamp", codes)
        self.assertTrue(
            any("地热井" in write.doc_key for write in parsed["valid_writes"])
        )

    def test_invalid_records_never_enter_write_path(self) -> None:
        stream = generate_scenario(13, 18)["records"]
        parsed = parse_stream(stream)
        invalid_sequences = {
            error["write_seq"]
            for error in parsed["errors"]
            if error["write_seq"] is not None
        }
        accepted_sequences = {write.write_seq for write in parsed["valid_writes"]}
        self.assertFalse(invalid_sequences & accepted_sequences)
        self.assertEqual(
            len(parsed["valid_writes"]) + len(parsed["errors"]),
            len(stream),
        )

    def test_same_version_different_content_is_conflict_not_parse_error(self) -> None:
        scenario = generate_scenario(5, 24)
        parsed = parse_stream(scenario["records"])
        conflict_records = [
            raw
            for raw in scenario["records"]
            if raw.get("scenario") == "same_version_different_content"
        ]
        self.assertTrue(conflict_records)
        self.assertIn(conflict_records[0]["write_seq"], {
            write.write_seq for write in parsed["valid_writes"]
        })
        resolution = independent_reference_replay(
            write.clone() for write in parsed["valid_writes"]
        )
        self.assertGreaterEqual(resolution["digest_conflicts"], 1)


class FlushAndSegmentTests(unittest.TestCase):
    def test_flush_progress_segment_split_and_unique_visibility(self) -> None:
        scenario = generate_scenario(21, 18)
        parsed = parse_stream(scenario["records"])
        with tempfile.TemporaryDirectory() as temporary:
            data_dir = Path(temporary)
            config = StoreConfig(
                flush_threshold=3,
                segment_size_limit=760,
            )
            store = DocumentStore.create(data_dir, config, reset=True)
            for write in parsed["valid_writes"]:
                store.write(write.clone())
            if store.pending:
                store.flush(reason="test_final")
            self.assertTrue(store.flush_events)
            for event in store.flush_events:
                self.assertEqual(event["after"]["pending_records"], 0)
                self.assertEqual(event["unflushed_keys_after"], [])
                self.assertEqual(
                    event["unflushed_keys_difference"]["remaining"], []
                )
            segment_ids = [segment.segment_id for segment in store.segments]
            self.assertEqual(segment_ids, sorted(segment_ids))
            self.assertGreater(len(segment_ids), 2)
            for segment in store.segments:
                path = data_dir / segment.filename
                self.assertTrue(path.exists())
                if len(segment.records) > 1:
                    self.assertLessEqual(
                        segment.size_bytes, config.segment_size_limit
                    )
                for record in segment.records:
                    self.assertEqual(
                        compute_content_digest(
                            record.doc_key,
                            record.document_version,
                            record.content,
                        ),
                        record.content_digest,
                    )
            check = verify_segment_digests(store, data_dir=data_dir)
            self.assertTrue(check["all_record_content_digests_match"])
            self.assertTrue(check["all_segment_file_digests_match"])
            self.assertTrue(check["unique_visible_version_per_key"])
            visible = store.visible_documents()
            self.assertEqual(len(visible), len(set(visible)))


class RecoveryTests(unittest.TestCase):
    def test_crash_recovery_rebuild_plus_replay_matches_reference(self) -> None:
        scenario = generate_scenario(42, 36)
        parsed = parse_stream(scenario["records"])
        writes = parsed["valid_writes"]
        reference = independent_reference_replay(write.clone() for write in writes)
        config = StoreConfig(flush_threshold=4, segment_size_limit=900)
        crash_seq = writes[15].write_seq

        with tempfile.TemporaryDirectory() as temporary:
            crash_dir = Path(temporary) / "crash"
            crash_store = DocumentStore.create(crash_dir, config, reset=True)
            for write in writes:
                if write.write_seq <= crash_seq:
                    crash_store.write(write.clone())
            if crash_store.pending:
                crash_store.flush(reason="pre_crash")
            crash_store.save_state()

            recovered, report = recover_store(
                crash_dir,
                config,
                crash_write_seq=crash_seq,
                replay_writes=[
                    write.clone()
                    for write in writes
                    if write.write_seq > crash_seq
                ],
            )
            comparison = compare_recovered_with_reference(
                recovered.visible_documents(), reference["baseline"]
            )
            self.assertTrue(comparison["matches"])
            self.assertIsNone(comparison["first_difference"])
            self.assertGreater(
                report["recovered_action_summary"]["segment_rebuild_actions"], 0
            )
            self.assertGreater(
                report["recovered_action_summary"]["replay_actions"], 0
            )
            sources = {
                action["source"] for action in report["recovery_actions"]
            }
            self.assertEqual(sources, {"segment_rebuild", "replay"})
            check = verify_segment_digests(recovered, data_dir=crash_dir)
            self.assertTrue(check["all_record_content_digests_match"])
            self.assertTrue(check["all_segment_file_digests_match"])
            self.assertTrue(check["unique_visible_version_per_key"])

    def test_restart_digest_mismatch_rescans_whole_segment(self) -> None:
        scenario = generate_scenario(9, 24)
        parsed = parse_stream(scenario["records"])
        config = StoreConfig(flush_threshold=4, segment_size_limit=1200)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source_dir = root / "source"
            copy_dir = root / "copy"
            store = DocumentStore.create(source_dir, config, reset=True)
            for write in parsed["valid_writes"]:
                store.write(write.clone())
            if store.pending:
                store.flush(reason="final")
            store.save_state()

            shutil.copytree(source_dir, copy_dir)
            state_path = copy_dir / config.state_filename
            state = json.loads(state_path.read_text(encoding="utf-8"))
            target = state["segments"][0]
            target["digest"] = "sha256:" + "0" * 64
            state_path.write_text(
                json.dumps(state, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

            restarted, report = restart_store(copy_dir, config)
            self.assertEqual(report["state_version_before_repair"], 1)
            self.assertEqual(report["state_version_after_repair"], 1)
            self.assertIn(target["segment_id"], report["recomputed_segment_ids"])
            self.assertNotIn(target["segment_id"], report["reused_segment_ids"])
            self.assertTrue(
                all(
                    mismatch["recomputation"] == "full_segment_rescan"
                    for mismatch in report["digest_mismatches"]
                )
            )
            self.assertGreater(
                report["rebuilt_index_visible_document_count"], 0
            )
            check = verify_segment_digests(restarted, data_dir=copy_dir)
            self.assertTrue(check["all_record_content_digests_match"])
            self.assertTrue(check["all_segment_file_digests_match"])

    def test_actual_segment_file_mismatch_triggers_full_rescan(self) -> None:
        scenario = generate_scenario(8, 18)
        parsed = parse_stream(scenario["records"])
        config = StoreConfig(flush_threshold=3, segment_size_limit=900)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source_dir = root / "source"
            copy_dir = root / "copy"
            store = DocumentStore.create(source_dir, config, reset=True)
            for write in parsed["valid_writes"]:
                store.write(write.clone())
            if store.pending:
                store.flush(reason="final")
            shutil.copytree(source_dir, copy_dir)

            first_segment = store.segments[0]
            segment_path = copy_dir / first_segment.filename
            with segment_path.open("ab") as handle:
                handle.write(b"\n")

            restarted, report = restart_store(copy_dir, config)
            self.assertIn(
                first_segment.segment_id, report["recomputed_segment_ids"]
            )
            file_mismatches = [
                item
                for item in report["digest_mismatches"]
                if item["segment_id"] == first_segment.segment_id
            ]
            self.assertTrue(file_mismatches)
            self.assertEqual(
                file_mismatches[0]["recomputation"], "full_segment_rescan"
            )
            self.assertTrue(report["rescan_errors"])
            check = verify_segment_digests(restarted, data_dir=copy_dir)
            self.assertTrue(check["all_record_content_digests_match"])
            self.assertTrue(check["all_segment_file_digests_match"])


if __name__ == "__main__":
    unittest.main()
