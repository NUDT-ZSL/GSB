import unittest

from smt.corpus import Alignment, ParallelPair
from smt.errors import (
    E_DUPLICATE_PAIR,
    E_LENGTH_MISMATCH,
    E_SPARSE_ALIGNMENT,
    ErrorCollector,
)
from smt.phrasetable import ExtractionConfig, PhraseTable, extract_from_sentence


def pair(sid, source, target):
    return ParallelPair(sid=sid, source=tuple(source), target=tuple(target), line_no=sid)


class PhraseExtractionTests(unittest.TestCase):
    def test_consistent_extraction_basic(self):
        p = pair(1, "我 爱 猫".split(), "i love cats".split())
        alignment = Alignment(1, ((0, 0), (1, 1), (2, 2)), 1)
        raw = extract_from_sentence(p, alignment, ExtractionConfig())
        pairs = {(r.source, r.target) for r in raw}
        self.assertIn((("我",), ("i",)), pairs)
        self.assertIn((("我", "爱"), ("i", "love")), pairs)
        self.assertIn((("我", "爱", "猫"), ("i", "love", "cats")), pairs)
        self.assertIn((("猫",), ("cats",)), pairs)

    def test_cross_alignment_fragment_excluded(self):
        # 源 [0,1) 的对齐目标词 1 同时对齐到源词 2 -> 跨边碎片必须被排除
        p = pair(1, ["a", "b", "c"], ["x", "y"])
        alignment = Alignment(1, ((0, 1), (1, 0), (2, 1)), 1)
        raw = extract_from_sentence(p, alignment, ExtractionConfig())
        for r in raw:
            self.assertFalse(r.src_span == (0, 0))

    def test_unaligned_target_word_expansion(self):
        # 目标词 0 (the) 无对齐，应可被相邻一致短语吸收
        p = pair(1, "猫 在".split(), "the cat is".split())
        alignment = Alignment(1, ((0, 1), (1, 2)), 1)
        raw = extract_from_sentence(p, alignment, ExtractionConfig())
        targets = {r.target for r in raw}
        self.assertIn(("the", "cat", "is"), targets)
        self.assertIn(("cat", "is"), targets)

    def test_length_mismatch_skip(self):
        errors = ErrorCollector()
        table = PhraseTable(ExtractionConfig())
        p = pair(1, ["猫"], ["the"] * 5)
        alignment = Alignment(1, ((0, 0),), 1)
        table.build([p], {1: alignment}, errors)
        self.assertIn(E_LENGTH_MISMATCH, errors.codes())
        self.assertEqual(table.size(), 0)

    def test_sparse_alignment_skip(self):
        errors = ErrorCollector()
        table = PhraseTable(ExtractionConfig(min_alignment_coverage=0.5))
        p = pair(1, ["a", "b", "c", "d"], ["w", "x", "y", "z"])
        alignment = Alignment(1, ((0, 0),), 1)
        table.build([p], {1: alignment}, errors)
        self.assertIn(E_SPARSE_ALIGNMENT, errors.codes())

    def test_probability_normalization_and_multi_target(self):
        errors = ErrorCollector()
        table = PhraseTable(ExtractionConfig())
        pairs = [
            pair(1, ["大"], ["big"]),
            pair(2, ["大"], ["large"]),
            pair(3, ["大"], ["big"]),
        ]
        alignments = {
            1: Alignment(1, ((0, 0),), 1),
            2: Alignment(2, ((0, 0),), 2),
            3: Alignment(3, ((0, 0),), 3),
        }
        table.build(pairs, alignments, errors)
        entries = table.lookup(("大",))
        self.assertEqual([e.target for e in entries], [("big",), ("large",)])
        self.assertAlmostEqual(entries[0].probability, 2 / 3)
        self.assertAlmostEqual(entries[1].probability, 1 / 3)
        self.assertAlmostEqual(sum(e.probability for e in entries), 1.0)
        self.assertEqual(entries[0].sids, [1, 3])
        self.assertTrue(entries[0].edges)

    def test_duplicate_pair_reported_and_counted(self):
        errors = ErrorCollector()
        table = PhraseTable(ExtractionConfig())
        pairs = [pair(1, ["猫"], ["cat"]), pair(2, ["猫"], ["cat"])]
        alignments = {
            1: Alignment(1, ((0, 0),), 1),
            2: Alignment(2, ((0, 0),), 2),
        }
        table.build(pairs, alignments, errors)
        self.assertIn(E_DUPLICATE_PAIR, errors.codes())
        entry = table.lookup(("猫",))[0]
        self.assertEqual(entry.count, 2)
        self.assertEqual(entry.probability, 1.0)

    def test_incremental_update_recomputes_affected(self):
        errors = ErrorCollector()
        table = PhraseTable(ExtractionConfig())
        pairs = [pair(1, ["猫"], ["cat"])]
        table.build(pairs, {1: Alignment(1, ((0, 0),), 1)}, errors)
        updated = [pair(1, ["猫"], ["feline"])]
        affected = table.update_sentences(
            updated, {1: Alignment(1, ((0, 0),), 1)}, errors
        )
        self.assertIn(("猫",), affected)
        self.assertEqual(table.lookup(("猫",))[0].target, ("feline",))


if __name__ == "__main__":
    unittest.main()
