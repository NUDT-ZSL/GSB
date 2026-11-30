import json
import os
import tempfile
import unittest

from smt.corpus import read_alignments, read_parallel
from smt.errors import (
    E_ALIGNMENT_BAD_FORMAT,
    E_ALIGNMENT_ID_MISMATCH,
    E_ALIGNMENT_OUT_OF_RANGE,
    E_PARALLEL_BAD_FORMAT,
    E_SNAPSHOT_CORRUPT,
    E_SNAPSHOT_STALE,
    ErrorCollector,
)
from smt.langmodel import LanguageModel
from smt.phrasetable import ExtractionConfig, PhraseTable
from smt.snapshot import (
    build_snapshot_dict,
    check_freshness,
    compute_fingerprints,
    Fingerprints,
    load_snapshot,
    model_from_snapshot,
    save_snapshot,
    table_from_snapshot,
)


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.parallel = os.path.join(self.dir, "p.txt")
        self.align = os.path.join(self.dir, "a.txt")
        self.mono = os.path.join(self.dir, "m.txt")
        self.snap = os.path.join(self.dir, "s.json")
        with open(self.parallel, "w", encoding="utf-8") as f:
            f.write("我 爱 猫 ||| i love cats\n")
        with open(self.align, "w", encoding="utf-8") as f:
            f.write("1 ||| 0-0 1-1 2-2\n")
        with open(self.mono, "w", encoding="utf-8") as f:
            f.write("i love cats\n")

    def tearDown(self):
        self.tmp.cleanup()

    def _build(self):
        errors = ErrorCollector()
        pairs = read_parallel(self.parallel, errors)
        alignments = read_alignments(self.align, pairs, errors)
        table = PhraseTable(ExtractionConfig())
        table.build(pairs, alignments, errors)
        model = LanguageModel(order=2)
        model.train([("i", "love", "cats")])
        fps = compute_fingerprints(self.parallel, self.align, self.mono)
        payload = build_snapshot_dict(table, model, fps, table_version=1, lm_version=1)
        save_snapshot(self.snap, payload)
        return payload

    def test_round_trip_preserves_table_and_lm(self):
        self._build()
        errors = ErrorCollector()
        payload = load_snapshot(self.snap, errors)
        table = table_from_snapshot(payload)
        model = model_from_snapshot(payload, errors)
        self.assertGreater(table.size(), 0)
        self.assertEqual(model.order, 2)
        self.assertTrue(table.lookup(("猫",)))

    def test_stale_snapshot_rejected_after_corpus_change(self):
        payload = self._build()
        with open(self.parallel, "a", encoding="utf-8") as f:
            f.write("我 爱 狗 ||| i love dogs\n")
        errors = ErrorCollector()
        current = compute_fingerprints(self.parallel, self.align, self.mono)
        fresh = check_freshness(payload, current, errors)
        self.assertFalse(fresh)
        self.assertIn(E_SNAPSHOT_STALE, errors.codes())

    def test_corrupt_snapshot_reported(self):
        with open(self.snap, "w", encoding="utf-8") as f:
            f.write("{not-json")
        errors = ErrorCollector()
        self.assertIsNone(load_snapshot(self.snap, errors))
        self.assertIn(E_SNAPSHOT_CORRUPT, errors.codes())

    def test_fingerprints_stable_for_same_bytes(self):
        fp1 = compute_fingerprints(self.parallel, self.align, self.mono)
        fp2 = compute_fingerprints(self.parallel, self.align, self.mono)
        self.assertEqual(fp1.to_dict(), fp2.to_dict())

    def test_version_bumps_on_update(self):
        payload = self._build()
        new_payload = dict(payload)
        new_payload["table_version"] = payload["table_version"] + 1
        new_payload["lm_version"] = payload["lm_version"] + 1
        save_snapshot(self.snap, new_payload)
        reloaded = load_snapshot(self.snap, ErrorCollector())
        self.assertEqual(reloaded["table_version"], 2)
        self.assertEqual(reloaded["lm_version"], 2)


class InputErrorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_bad_parallel_format_skipped(self):
        path = os.path.join(self.dir, "p.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write("我 爱 猫\n")
            f.write("我 爱 狗 ||| i love dogs\n")
        errors = ErrorCollector()
        pairs = read_parallel(path, errors)
        self.assertEqual(len(pairs), 1)
        self.assertIn(E_PARALLEL_BAD_FORMAT, errors.codes())

    def test_alignment_out_of_range_and_bad_token(self):
        p_path = os.path.join(self.dir, "p.txt")
        a_path = os.path.join(self.dir, "a.txt")
        with open(p_path, "w", encoding="utf-8") as f:
            f.write("我 爱 猫 ||| i love cats\n")
        with open(a_path, "w", encoding="utf-8") as f:
            f.write("1 ||| 0-0 9-9 xx 2-2\n")
        errors = ErrorCollector()
        pairs = read_parallel(p_path, errors)
        alignments = read_alignments(a_path, pairs, errors)
        self.assertIn(E_ALIGNMENT_OUT_OF_RANGE, errors.codes())
        self.assertIn(E_ALIGNMENT_BAD_FORMAT, errors.codes())
        self.assertEqual(alignments[1].pairs, ((0, 0), (2, 2)))

    def test_missing_alignment_id_reported(self):
        p_path = os.path.join(self.dir, "p.txt")
        a_path = os.path.join(self.dir, "a.txt")
        with open(p_path, "w", encoding="utf-8") as f:
            f.write("我 爱 猫 ||| i love cats\n我 爱 狗 ||| i love dogs\n")
        with open(a_path, "w", encoding="utf-8") as f:
            f.write("1 ||| 0-0 1-1 2-2\n")
        errors = ErrorCollector()
        pairs = read_parallel(p_path, errors)
        read_alignments(a_path, pairs, errors)
        self.assertIn(E_ALIGNMENT_ID_MISMATCH, errors.codes())

    def test_unknown_alignment_sid_rejected(self):
        p_path = os.path.join(self.dir, "p.txt")
        a_path = os.path.join(self.dir, "a.txt")
        with open(p_path, "w", encoding="utf-8") as f:
            f.write("我 爱 猫 ||| i love cats\n")
        with open(a_path, "w", encoding="utf-8") as f:
            f.write("2 ||| 0-0\n")
        errors = ErrorCollector()
        pairs = read_parallel(p_path, errors)
        alignments = read_alignments(a_path, pairs, errors)
        self.assertNotIn(2, alignments)
        self.assertIn(E_ALIGNMENT_ID_MISMATCH, errors.codes())


if __name__ == "__main__":
    unittest.main()
